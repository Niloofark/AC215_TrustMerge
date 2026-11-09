"""Request logs and GET /api/metrics, against the tiny run defined in conftest."""

import json
import logging
import logging.config
import warnings
from contextlib import contextmanager
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from uvicorn.config import LOGGING_CONFIG

from conftest import cell_id
from trustmerge_api.config import load_settings
from trustmerge_api.main import create_app
from trustmerge_api.observability import (
    JsonFormatter,
    RequestMetrics,
    _percentile,
    configure_json_logging,
    request_logger,
)

REQUEST_LOGGER = "trustmerge.api.request"


def route_metrics(client: TestClient) -> dict[tuple[str, str], dict]:
    return {(r["method"], r["route"]): r for r in client.get("/api/metrics").json()["routes"]}


class TestMetrics:
    def test_counts_requests_per_route_template_and_status(self, client):
        client.get("/api/health")
        client.get("/api/health")
        client.get("/api/runs/tiny/cells")
        client.get("/api/runs/missing/cells")
        body = client.get("/api/metrics").json()
        routes = {(r["method"], r["route"]): r for r in body["routes"]}
        assert routes[("GET", "/api/health")]["requests"] == 2
        # Both run ids count under one template, so the series stay one per endpoint.
        cells = routes[("GET", "/api/runs/{run_id}/cells")]
        assert cells["requests"] == 2
        assert cells["server_errors"] == 0
        assert body["by_status"] == {"200": 3, "404": 1}
        # The metrics request itself is counted once it has been answered.
        assert body["requests"] == 4
        assert route_metrics(client)[("GET", "/api/metrics")]["requests"] == 1

    def test_latency_percentiles_are_ordered(self, client):
        for _ in range(5):
            client.get("/api/runs/tiny/cells")
        cells = route_metrics(client)[("GET", "/api/runs/{run_id}/cells")]
        assert 0 < cells["latency_ms_p50"] <= cells["latency_ms_p95"] <= cells["latency_ms_max"]

    def test_counts_recorded_decisions_per_action(self, client):
        cid = cell_id(client, "tiny", "Acme", "name")
        for action in ("accept", "accept", "unresolved"):
            r = client.post(
                "/api/runs/tiny/decisions", json={"cell_id": cid, "action": action, "reviewer": "t"}
            )
            assert r.status_code == 201
        assert client.get("/api/metrics").json()["decisions_recorded"] == {"accept": 2, "unresolved": 1}

    def test_a_failing_route_answers_500_with_its_request_id_and_logs_the_trace(self, settings, caplog):
        client = app_with_failing_route(settings)
        caplog.set_level(logging.INFO, logger=REQUEST_LOGGER)
        r = client.get("/api/boom", headers={"X-Request-ID": "rid-500"})
        assert r.status_code == 500
        assert r.json() == {"detail": "Internal Server Error"}
        assert r.headers["X-Request-ID"] == "rid-500"
        (record,) = [rec for rec in caplog.records if rec.name == REQUEST_LOGGER]
        assert record.levelno == logging.ERROR
        assert record.fields["request_id"] == "rid-500"
        assert "RuntimeError: boom" in JsonFormatter().format(record)
        boom_metrics = route_metrics(client)[("GET", "/api/boom")]
        assert boom_metrics["requests"] == 1
        assert boom_metrics["server_errors"] == 1

    def test_unusual_methods_count_as_other(self, client):
        for method in ("PROPFIND", "PURGE"):
            assert client.request(method, "/api/health").status_code == 405
        routes = route_metrics(client)
        assert routes[("OTHER", "/api/health")]["requests"] == 2
        assert not any(method in ("PROPFIND", "PURGE") for method, _ in routes)

    def test_docs_routes_are_labelled_by_their_path(self, client):
        client.get("/openapi.json")
        assert route_metrics(client)[("GET", "/openapi.json")]["requests"] == 1

    def test_max_latency_covers_every_request_since_start(self):
        metrics = RequestMetrics(window=2)
        for latency in (50.0, 1.0, 2.0):
            metrics.observe("GET", "/x", 200, latency)
        (route,) = metrics.snapshot()["routes"]
        assert route["latency_ms_max"] == 50.0  # older than the window
        assert route["latency_ms_p95"] == 2.0

    def test_is_documented_in_the_openapi_spec(self, client):
        assert "/api/metrics" in client.get("/openapi.json").json()["paths"]


class TestRequestId:
    def test_every_response_carries_one(self, client):
        assert len(client.get("/api/health").headers["X-Request-ID"]) == 32

    def test_a_client_supplied_id_is_kept(self, client):
        r = client.get("/api/health", headers={"X-Request-ID": "abc123"})
        assert r.headers["X-Request-ID"] == "abc123"

    @pytest.mark.parametrize("supplied", ["x" * 129, "has space", 'quote"d', ""])
    def test_an_unlikely_client_id_is_replaced(self, client, supplied):
        r = client.get("/api/health", headers={"X-Request-ID": supplied})
        assert r.headers["X-Request-ID"] != supplied
        assert len(r.headers["X-Request-ID"]) == 32


class TestRequestLog:
    def test_one_line_per_request_with_route_run_and_latency(self, client, caplog):
        caplog.set_level(logging.INFO, logger=REQUEST_LOGGER)
        r = client.get("/api/runs/tiny/cells", headers={"X-Request-ID": "req-1"})
        (record,) = [rec for rec in caplog.records if rec.name == REQUEST_LOGGER]
        assert record.levelno == logging.INFO
        assert record.getMessage().startswith("GET /api/runs/tiny/cells 200 ")
        fields = record.fields
        assert fields["request_id"] == "req-1" == r.headers["X-Request-ID"]
        assert fields["route"] == "/api/runs/{run_id}/cells"
        assert fields["run_id"] == "tiny"
        assert fields["status"] == 200
        assert fields["latency_ms"] > 0

    def test_client_errors_log_as_warnings(self, client, caplog):
        caplog.set_level(logging.INFO, logger=REQUEST_LOGGER)
        client.get("/api/runs/missing")
        (record,) = [rec for rec in caplog.records if rec.name == REQUEST_LOGGER]
        assert record.levelno == logging.WARNING
        assert record.fields["run_id"] == "missing"

    def test_unmatched_paths_log_without_a_route(self, client, caplog):
        caplog.set_level(logging.INFO, logger=REQUEST_LOGGER)
        client.get("/nowhere")
        (record,) = [rec for rec in caplog.records if rec.name == REQUEST_LOGGER]
        assert record.fields["route"] == "unmatched"
        assert record.fields["run_id"] is None


class TestJsonFormatter:
    def test_writes_the_fields_cloud_logging_reads(self):
        record = logging.LogRecord(REQUEST_LOGGER, logging.WARNING, __file__, 1, "GET %s", ("/x",), None)
        record.fields = {"route": "/x", "status": 404}
        line = JsonFormatter().format(record)
        assert "\n" not in line
        entry = json.loads(line)
        assert entry["severity"] == "WARNING"
        assert entry["message"] == "GET /x"
        assert entry["logger"] == REQUEST_LOGGER
        assert entry["route"] == "/x" and entry["status"] == 404
        assert entry["time"].endswith("+00:00")

    def test_extra_fields_never_replace_the_keys_cloud_logging_reads(self):
        record = logging.LogRecord(REQUEST_LOGGER, logging.ERROR, __file__, 1, "boom", (), None)
        record.fields = {"severity": "DEBUG", "message": "other", "status": 500}
        entry = json.loads(JsonFormatter().format(record))
        assert (entry["severity"], entry["message"], entry["status"]) == ("ERROR", "boom", 500)

    def test_puts_the_stack_trace_in_the_message(self):
        try:
            raise ValueError("bad")
        except ValueError:
            import sys

            record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
        entry = json.loads(JsonFormatter().format(record))
        assert entry["message"].startswith("failed\nTraceback")
        assert "ValueError: bad" in entry["message"]


class TestSettings:
    def test_log_format_defaults_to_text(self, monkeypatch):
        monkeypatch.delenv("TM_LOG_FORMAT", raising=False)
        assert load_settings().log_format == "text"

    def test_log_format_rejects_unknown_values(self, monkeypatch):
        monkeypatch.setenv("TM_LOG_FORMAT", "xml")
        with pytest.raises(ValueError, match="TM_LOG_FORMAT"):
            load_settings()


def test_percentile_is_nearest_rank():
    values = [float(v) for v in range(1, 101)]
    assert _percentile(values, 0.50) == 50
    assert _percentile(values, 0.95) == 95
    assert _percentile([7.0], 0.95) == 7
    assert _percentile([1.0, 2.0, 3.0, 4.0, 5.0], 0.50) == 3
    assert _percentile([float(v) for v in range(1, 31)], 0.95) == 29


@contextmanager
def logging_state_restored():
    """configure_json_logging changes global logging state; put it back for the other tests."""
    root = logging.getLogger()
    root_handlers, root_level = root.handlers[:], root.level
    names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    saved = {
        n: (lg.handlers[:], lg.propagate, lg.disabled, lg.level)
        for n in names
        for lg in [logging.getLogger(n)]
    }
    try:
        yield
    finally:
        logging.captureWarnings(False)
        root.handlers[:] = root_handlers
        root.setLevel(root_level)
        for n, (handlers, propagate, disabled, level) in saved.items():
            logger = logging.getLogger(n)
            logger.handlers[:] = handlers
            logger.propagate = propagate
            logger.disabled = disabled
            logger.setLevel(level)


def configure_uvicorn_logging():
    """The logging setup uvicorn applies when it starts the server, writing to the current sys.stderr."""
    logging.config.dictConfig(LOGGING_CONFIG)


def app_with_failing_route(settings):
    app = create_app(settings)

    @app.get("/api/boom")
    def boom():
        raise RuntimeError("boom")

    return TestClient(app)


def test_json_logging_writes_uvicorn_request_and_warning_lines_as_json_and_drops_the_access_log(capsys):
    with logging_state_restored():
        configure_uvicorn_logging()
        configure_json_logging()
        logging.getLogger("uvicorn.error").info("Started server process")
        logging.getLogger("uvicorn.access").info("127.0.0.1 - GET /api/health 200")
        request_logger.warning("GET /x 404 1.0 ms", extra={"fields": {"status": 404}})
        warnings.warn("odd CSV row", UserWarning, stacklevel=1)
    captured = capsys.readouterr()
    entries = [json.loads(line) for line in captured.out.splitlines()]
    assert [(e["logger"], e["severity"]) for e in entries] == [
        ("uvicorn.error", "INFO"),
        (REQUEST_LOGGER, "WARNING"),
        ("py.warnings", "WARNING"),
    ]
    assert entries[1]["status"] == 404
    assert "odd CSV row" in entries[2]["message"]
    assert captured.err == ""


def test_json_settings_make_the_app_log_each_request_and_error_once_as_json(settings, capsys):
    with logging_state_restored():
        configure_uvicorn_logging()
        client = app_with_failing_route(replace(settings, log_format="json"))
        client.get("/api/health")
        client.get("/api/boom", headers={"X-Request-ID": "rid-json"})
    captured = capsys.readouterr()
    entries = [json.loads(line) for line in captured.out.splitlines()]
    requests = [e for e in entries if e["logger"] == REQUEST_LOGGER]
    assert [(e["route"], e["status"]) for e in requests] == [("/api/health", 200), ("/api/boom", 500)]
    # The trace is written once, in the request's own entry, not again by uvicorn's error logger.
    (error,) = [e for e in entries if e["severity"] == "ERROR"]
    assert error["request_id"] == "rid-json"
    assert "RuntimeError: boom" in error["message"]
    assert captured.err == ""


def test_text_mode_prints_no_request_lines(client, capsys):
    """uvicorn's access log covers requests locally; Python's last-resort handler must not add lines."""
    client.get("/api/runs/missing")
    captured = capsys.readouterr()
    assert "404" not in captured.err + captured.out


def test_text_mode_prints_an_unhandled_error_trace_to_stderr(settings, capsys):
    """Locally, a 500's stack trace still reaches uvicorn's error log, as it did without the middleware."""
    with logging_state_restored():
        configure_uvicorn_logging()
        assert app_with_failing_route(settings).get("/api/boom").status_code == 500
    err = capsys.readouterr().err
    assert "Exception in ASGI application" in err
    assert "Traceback" in err and "RuntimeError: boom" in err
