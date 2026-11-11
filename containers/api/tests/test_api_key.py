"""The API key (TM_API_KEY): every request needs X-API-Key, except health, the docs and CORS preflights."""

import logging
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from conftest import cell_id
from trustmerge_api.config import Settings, load_settings
from trustmerge_api.main import create_app
from trustmerge_api.observability import JsonFormatter

KEY = "k3y-for-tests-0123456789abcdef"
REQUEST_LOGGER = "trustmerge.api.request"
DENIED = {"detail": "Missing or wrong API key (X-API-Key)."}
# Answered without the key: the health check Cloud Run and the deploy script use, and FastAPI's documentation.
OPEN_PATHS = ["/api/health", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"]


@pytest.fixture
def keyed_settings(settings: Settings) -> Settings:
    return replace(settings, api_key=KEY)


@pytest.fixture
def keyed(keyed_settings: Settings) -> TestClient:
    return TestClient(create_app(keyed_settings))


def operations(client: TestClient) -> list[tuple[str, str]]:
    """(METHOD, path with the placeholders filled) of every documented operation but health's."""
    paths = client.app.openapi()["paths"]
    return [
        (method.upper(), path.replace("{run_id}", "tiny").replace("{cell_id}", "c1"))
        for path, item in paths.items()
        for method in item
        if path != "/api/health"
    ]


def cell_id_with_key(client: TestClient, entity: str, attribute: str) -> str:
    page = client.get(
        "/api/runs/tiny/cells",
        params={"status": "all", "q": entity, "attribute": attribute},
        headers={"X-API-Key": KEY},
    ).json()
    return page["items"][0]["cell_id"]


class TestWithoutAKey:
    def test_the_setting_is_off_by_default(self, settings):
        assert settings.api_key is None

    def test_requests_need_no_header(self, client):
        assert client.get("/api/runs").status_code == 200

    def test_a_header_that_nobody_checks_does_no_harm(self, client):
        r = client.get("/api/runs", headers={"X-API-Key": "some-random-value"})
        assert r.status_code == 200

    def test_an_empty_key_means_no_key(self, settings):
        # load_settings turns an empty TM_API_KEY into None, but a Settings built by hand may hold "".
        client = TestClient(create_app(replace(settings, api_key="")))
        assert client.get("/api/runs").status_code == 200

    def test_the_decision_flow_still_works(self, client):
        cid = cell_id(client, "tiny", "Acme", "name")
        body = {"cell_id": cid, "action": "accept", "reviewer": "t"}
        assert client.post("/api/runs/tiny/decisions", json=body).status_code == 201


class TestWithAKey:
    def test_a_request_without_the_header_is_refused(self, keyed):
        r = keyed.get("/api/runs")
        assert r.status_code == 401
        assert r.json() == DENIED
        assert r.headers["WWW-Authenticate"] == "APIKey"

    def test_a_wrong_key_is_refused_the_same_way(self, keyed):
        r = keyed.get("/api/runs", headers={"X-API-Key": "not-the-key"})
        assert r.status_code == 401
        assert r.json() == DENIED
        assert r.headers["WWW-Authenticate"] == "APIKey"

    @pytest.mark.parametrize("wrong", ["", KEY[:-1], KEY + "x", KEY.upper(), "é" * len(KEY)])
    def test_near_misses_are_refused(self, keyed, wrong):
        r = keyed.get("/api/runs", headers={"X-API-Key": wrong.encode("latin-1")})
        assert r.status_code == 401

    def test_the_right_key_is_accepted(self, keyed):
        r = keyed.get("/api/runs", headers={"X-API-Key": KEY})
        assert r.status_code == 200
        assert [run["run_id"] for run in r.json()] == ["tiny"]

    def test_the_header_name_is_case_insensitive_like_any_header(self, keyed):
        assert keyed.get("/api/runs", headers={"x-api-key": KEY}).status_code == 200

    def test_a_key_with_non_ascii_characters_works_too(self, keyed_settings):
        key = "clé-ünï"
        client = TestClient(create_app(replace(keyed_settings, api_key=key)))
        assert client.get("/api/runs", headers={"X-API-Key": key.encode("utf-8")}).status_code == 200
        assert client.get("/api/runs", headers={"X-API-Key": "cle-uni"}).status_code == 401

    def test_every_route_but_health_is_protected(self, keyed):
        listed = operations(keyed)
        assert len(listed) >= 10, "the operation list looks too short"
        # The HEAD route of the CSV export is hidden from the OpenAPI document.
        for method, url in [*listed, ("HEAD", "/api/runs/tiny/export.csv")]:
            r = keyed.request(method, url)
            assert r.status_code == 401, f"{method} {url} answered {r.status_code}"

    def test_a_path_that_matches_no_route_is_protected_too(self, keyed):
        assert keyed.get("/api/nothing-here").status_code == 401
        assert keyed.get("/api/nothing-here", headers={"X-API-Key": KEY}).status_code == 404

    def test_the_metrics_are_protected(self, keyed):
        assert keyed.get("/api/metrics").status_code == 401
        assert keyed.get("/api/metrics", headers={"X-API-Key": KEY}).status_code == 200

    @pytest.mark.parametrize("path", OPEN_PATHS)
    def test_health_and_the_docs_need_no_key(self, keyed, path):
        assert keyed.get(path).status_code == 200

    def test_health_reports_the_service_without_the_key(self, keyed):
        assert keyed.get("/api/health").json()["status"] == "ok"

    def test_a_cors_preflight_is_not_blocked(self, keyed):
        r = keyed.options(
            "/api/runs",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "x-api-key",
            },
        )
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == "http://localhost:5173"
        assert "x-api-key" in r.headers["access-control-allow-headers"].lower()

    def test_any_options_request_is_exempt(self, keyed):
        # No route answers OPTIONS, so this is a 405 from the router, not a 401 from the key check.
        assert keyed.options("/api/runs").status_code != 401

    def test_a_refusal_carries_cors_headers_so_a_browser_can_read_it(self, keyed):
        r = keyed.get("/api/runs", headers={"Origin": "http://localhost:5173"})
        assert r.status_code == 401
        assert r.headers["access-control-allow-origin"] == "http://localhost:5173"

    def test_a_decision_without_the_key_records_nothing(self, keyed, keyed_settings):
        body = {"cell_id": "c1", "action": "accept", "reviewer": "t"}
        r = keyed.post("/api/runs/tiny/decisions", json=body)
        assert r.status_code == 401
        assert not keyed_settings.reviews_dir.exists() or not list(keyed_settings.reviews_dir.iterdir())
        assert keyed.get("/api/runs/tiny/decisions", headers={"X-API-Key": KEY}).json() == []

    def test_a_decision_with_the_key_is_recorded(self, keyed, keyed_settings):
        headers = {"X-API-Key": KEY}
        cid = cell_id_with_key(keyed, "Acme", "name")
        r = keyed.post(
            "/api/runs/tiny/decisions",
            json={"cell_id": cid, "action": "accept", "reviewer": "t"},
            headers=headers,
        )
        assert r.status_code == 201
        assert (keyed_settings.reviews_dir / "tiny.jsonl").is_file()

    def test_an_upload_is_refused_before_its_body_is_read(self, keyed):
        # A body that is not even valid multipart would be a 4xx from the parser if it were read first.
        r = keyed.post(
            "/api/sources/preview",
            content=b"not a multipart body",
            headers={"Content-Type": "multipart/form-data; boundary=x"},
        )
        assert r.status_code == 401

    def test_an_invalid_json_body_is_refused_before_it_is_parsed(self, keyed):
        r = keyed.post(
            "/api/runs/tiny/decisions", content=b"{not json", headers={"Content-Type": "application/json"}
        )
        assert r.status_code == 401


class TestTheKeyStaysOutOfLogsAndBodies:
    def test_a_refusal_is_one_warning_with_status_401_and_the_path(self, keyed, caplog):
        caplog.set_level(logging.INFO, logger=REQUEST_LOGGER)
        r = keyed.get("/api/runs", headers={"X-Request-ID": "rid-401"})
        assert r.status_code == 401
        assert r.headers["X-Request-ID"] == "rid-401"
        (record,) = [rec for rec in caplog.records if rec.name == REQUEST_LOGGER]
        assert record.levelno == logging.WARNING
        assert record.fields["status"] == 401
        assert record.fields["method"] == "GET"
        assert record.fields["path"] == "/api/runs"
        assert record.fields["request_id"] == "rid-401"
        # No route template yet, and "unmatched" would wrongly say the path is unknown.
        assert record.fields["route"] == "unauthorized"

    def test_a_refusal_is_counted_in_the_metrics(self, keyed):
        keyed.get("/api/runs")
        metrics = keyed.get("/api/metrics", headers={"X-API-Key": KEY}).json()
        # The metrics request itself is counted once it has been answered.
        assert metrics["by_status"] == {"401": 1}
        (refused,) = [r for r in metrics["routes"] if r["route"] == "unauthorized"]
        assert (refused["method"], refused["requests"], refused["server_errors"]) == ("GET", 1, 0)

    @pytest.mark.parametrize("sent", [None, "wrong-key-value-123", KEY])
    def test_neither_the_key_nor_what_was_sent_reaches_a_log_line_or_a_body(self, keyed, caplog, sent):
        caplog.set_level(logging.DEBUG)
        headers = {"X-API-Key": sent} if sent else {}
        replies = [
            keyed.get("/api/runs", headers=headers),
            keyed.get("/api/runs/missing/cells", headers=headers),
            keyed.post("/api/runs/tiny/decisions", json={"cell_id": "c1"}, headers=headers),
            keyed.get("/api/health", headers=headers),
        ]
        secrets = {KEY, sent} - {None}
        for secret in secrets:
            assert secret not in caplog.text
            for record in caplog.records:
                assert secret not in JsonFormatter().format(record)
                assert secret not in repr(record.__dict__)
            for reply in replies:
                assert secret not in reply.text
                assert secret not in "".join(f"{k}: {v}" for k, v in reply.headers.items())
        assert caplog.records, "expected request log lines"

    def test_settings_do_not_show_the_key(self, keyed_settings):
        assert keyed_settings.api_key == KEY
        assert KEY not in repr(keyed_settings)
        assert KEY not in str(keyed_settings)
        assert "api_key" not in repr(keyed_settings)


class TestOpenApi:
    def test_the_header_is_declared_as_a_security_scheme(self, keyed):
        schemes = keyed.get("/openapi.json").json()["components"]["securitySchemes"]
        assert len(schemes) == 1
        (scheme,) = schemes.values()
        assert (scheme["type"], scheme["in"], scheme["name"]) == ("apiKey", "header", "X-API-Key")

    def test_every_route_but_health_names_it(self, keyed):
        spec = keyed.get("/openapi.json").json()
        (scheme,) = spec["components"]["securitySchemes"]
        operations = {
            (path, method): op
            for path, item in spec["paths"].items()
            for method, op in item.items()
            if method in {"get", "post", "put", "patch", "delete"}
        }
        assert len(operations) >= 10
        for (path, method), op in operations.items():
            if path == "/api/health":
                assert "security" not in op, "health is open"
            else:
                assert op.get("security") == [{scheme: []}], f"{method} {path} does not name the API key"

    def test_the_document_is_the_same_with_or_without_a_key(self, client, keyed):
        # The frontend's openapi.json snapshot must not depend on the environment the generator runs in.
        assert client.app.openapi() == keyed.app.openapi()


class TestSetting:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [(None, None), ("", None), ("   ", None), ("abc", "abc"), (" abc\n", "abc")],
    )
    def test_is_read_from_tm_api_key_and_stripped(self, monkeypatch, raw, expected):
        monkeypatch.delenv("TM_API_KEY", raising=False)
        if raw is not None:
            monkeypatch.setenv("TM_API_KEY", raw)
        assert load_settings().api_key == expected
