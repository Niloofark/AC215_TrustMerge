"""The Jev client against fakes only: a fake transport, or a stub server on 127.0.0.1. No live calls."""

import ast
import hashlib
import json
import logging
import multiprocessing
import os
import socket
import sys
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from fusion_engine import jev_client
from fusion_engine.jev_client import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_RESPONSE_MODEL,
    JevBudgetExceeded,
    JevClient,
    JevError,
    JevKeyMissing,
    estimate_usd,
    request_key,
)

REPO = Path(__file__).resolve().parents[4]
KEY = "fake-key-not-secret-0123456789"
MODEL = DEFAULT_RESPONSE_MODEL
REQUEST = {
    "model": DEFAULT_MODEL,
    "state": {"records": [{"source": "forbes", "name": "Acme"}]},
    "questions": {
        "founded": {"type": "choice", "instructions": "Which year?", "criteria": {"a": "1921", "b": "1925"}},
        "name": {"type": "noul", "instructions": "Is it Acme?", "criteria": {"true": "Yes", "false": "No"}},
    },
}


def request_n(n) -> dict:
    return {**REQUEST, "state": {"records": [{"source": "forbes", "name": f"Acme {n}"}]}}


def reply_for(request: dict, model: str = MODEL, cost: float = 0.001, drop=(), pad: int = 0) -> bytes:
    answers = {}
    for name, q in request["questions"].items():
        if name in drop:
            continue
        if q["type"] == "choice":
            keys = list(q["criteria"])
            rest = 0.1 / max(len(keys) - 1, 1)
            answers[name] = {
                "choice": keys[0],
                "probabilities": {k: (0.9 if k == keys[0] else rest) for k in keys},
            }
        else:
            answers[name] = {"noul": 0.8}
    body = {
        "model": model,
        "answers": answers,
        "usage": {"input_tokens": 100, "output_tokens": 5, "cost": cost},
    }
    if pad:
        body["note"] = "x" * pad
    return json.dumps(body).encode()


class FakeTransport:
    """Answers each request from its own questions. `script` steps (a reply tuple or an exception) go first."""

    def __init__(self, script=None, **reply_options):
        self.script = list(script or [])
        self.options = reply_options
        self.calls = []
        self._lock = threading.Lock()

    def __call__(self, url, body, headers, timeout):
        request = json.loads(body)
        with self._lock:
            self.calls.append((url, request, dict(headers)))
            step = self.script.pop(0) if self.script else None
        if isinstance(step, Exception):
            raise step
        return step or (200, {}, reply_for(request, **self.options))

    @property
    def n(self) -> int:
        return len(self.calls)


@pytest.fixture(autouse=True)
def fake_world(monkeypatch):
    """No outside network (loopback only) and no Jev settings from the real environment."""
    real_connect, real_getaddrinfo = socket.socket.connect, socket.getaddrinfo

    def connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else address
        if self.family != socket.AF_UNIX and host not in ("127.0.0.1", "::1"):
            raise AssertionError(f"a test tried to reach {address!r}")
        return real_connect(self, address, *args, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"a test tried to look up {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    for name in ("OPENROUTER_API_KEY", "TM_JEV_BASE_URL", "TM_JEV_MODEL", "TM_JEV_RESPONSE_MODEL"):
        monkeypatch.delenv(name, raising=False)


def make(tmp_path, transport=None, **kwargs) -> JevClient:
    kwargs.setdefault("api_key", KEY)
    kwargs.setdefault("sleep", lambda s: None)
    return JevClient(tmp_path / "cache.jsonl", transport=transport or FakeTransport(), **kwargs)


def cache_lines(tmp_path) -> list[str]:
    path = tmp_path / "cache.jsonl"
    return path.read_text().splitlines() if path.exists() else []


# ---- cache


def test_request_key_ignores_dict_order():
    assert request_key({"a": 1, "b": {"c": 2, "d": 3}}) == request_key({"b": {"d": 3, "c": 2}, "a": 1})


def test_cached_request_makes_no_call_and_needs_no_key(tmp_path):
    fake = FakeTransport()
    first = make(tmp_path, fake).decide(REQUEST)
    again = make(tmp_path, fake, api_key="").decide(REQUEST)
    assert fake.n == 1 and not first.cached and again.cached
    assert again.answers == first.answers and again.cost_usd == first.cost_usd


def test_half_written_last_line_keeps_earlier_answers_and_later_ones(tmp_path):
    fake = FakeTransport()
    make(tmp_path, fake).decide(REQUEST)
    path = tmp_path / "cache.jsonl"
    path.write_text(path.read_text() + '{"key": "abc", "resp')
    client = make(tmp_path, fake)
    assert client.decide(REQUEST).cached
    client.decide(request_n(2))
    reloaded = make(tmp_path, fake, api_key="")
    assert reloaded.is_cached(REQUEST) and reloaded.is_cached(request_n(2))
    assert fake.n == 2


def test_an_answer_another_process_added_is_found_without_a_call(tmp_path):
    fake = FakeTransport()
    one, two = make(tmp_path, fake), make(tmp_path, fake)
    one.decide(REQUEST)
    assert two.decide(REQUEST).cached and fake.n == 1


def test_an_answer_from_another_response_model_is_not_reused(tmp_path):
    fake = FakeTransport()
    make(tmp_path, fake).decide(REQUEST)
    newer = FakeTransport(model="typesafe/jev-1.14-20261020")
    make(tmp_path, newer, expected_model="typesafe/jev-1.14-20261020").decide(REQUEST)
    assert newer.n == 1


def _hammer(cache, prefix, n, barrier):
    client = JevClient(cache, api_key=KEY, transport=FakeTransport(pad=200_000), max_usd=1000)
    barrier.wait()  # both processes write at the same time
    for i in range(n):
        client.decide(request_n(f"{prefix}{i}"))


def test_two_processes_appending_to_one_cache_keep_every_line_whole(tmp_path):
    cache, n = tmp_path / "cache.jsonl", 25
    ctx = multiprocessing.get_context("fork")
    barrier = ctx.Barrier(2)
    procs = [ctx.Process(target=_hammer, args=(cache, p, n, barrier)) for p in "ab"]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=120)
    assert [p.exitcode for p in procs] == [0, 0]
    lines = cache.read_text().splitlines()
    assert len(lines) == 2 * n and all(json.loads(line)["key"] for line in lines)


def _decide_counted(cache, barrier, transport_calls):
    def transport(url, body, headers, timeout):
        with transport_calls.get_lock():
            transport_calls.value += 1
        return 200, {}, reply_for(json.loads(body))

    client = JevClient(cache, api_key=KEY, transport=transport)
    barrier.wait()
    client.decide(REQUEST)


def test_two_processes_requesting_the_same_answer_pay_once(tmp_path):
    cache = tmp_path / "cache.jsonl"
    ctx = multiprocessing.get_context("fork")
    barrier = ctx.Barrier(2)
    transport_calls = ctx.Value("i", 0)
    procs = [ctx.Process(target=_decide_counted, args=(cache, barrier, transport_calls)) for _ in range(2)]
    for proc in procs:
        proc.start()
    for proc in procs:
        proc.join(timeout=10)
    assert [proc.exitcode for proc in procs] == [0, 0]
    assert transport_calls.value == 1
    assert len(cache.read_text().splitlines()) == 1


# ---- retries and refusals


def test_429_waits_for_retry_after_then_succeeds(tmp_path):
    slept = []
    fake = FakeTransport([(429, {"Retry-After": "2"}, b"{}")])
    make(tmp_path, fake, sleep=slept.append).decide(REQUEST)
    assert slept == [2.0] and fake.n == 2


def test_5xx_and_timeouts_back_off_and_are_retried(tmp_path):
    slept = []
    fake = FakeTransport([(503, {}, b""), TimeoutError("slow"), (500, {}, b"")])
    make(tmp_path, fake, sleep=slept.append).decide(REQUEST)
    assert slept == [1.0, 2.0, 4.0] and fake.n == 4


def test_gives_up_after_six_retries_with_exit_code_5(tmp_path):
    fake = FakeTransport([(503, {}, b"")] * 7)
    with pytest.raises(JevError) as err:
        make(tmp_path, fake).decide(REQUEST)
    assert fake.n == 7 and err.value.exit_code == 5 and not cache_lines(tmp_path)


def test_other_4xx_is_not_retried(tmp_path):
    fake = FakeTransport([(400, {}, b'{"error": {"message": "bad request"}}')])
    with pytest.raises(JevError, match="HTTP 400: bad request"):
        make(tmp_path, fake).decide(REQUEST)
    assert fake.n == 1


def test_wrong_response_model_is_refused_not_cached_but_counted(tmp_path):
    client = make(tmp_path, FakeTransport(model="typesafe/jev-1.14-20261020"))
    with pytest.raises(JevError, match="expected"):
        client.decide(REQUEST)
    assert not cache_lines(tmp_path) and client.spent_usd == pytest.approx(0.001)


def test_unanswered_question_is_refused_and_not_cached(tmp_path):
    with pytest.raises(JevError, match="unanswered"):
        make(tmp_path, FakeTransport(drop=("name",))).decide(REQUEST)
    assert not cache_lines(tmp_path)


def test_partial_mode_returns_what_came_and_asks_again_next_time(tmp_path):
    fake = FakeTransport(drop=("name",))
    answer = make(tmp_path, fake).decide(REQUEST, allow_partial=True)
    assert answer.missing == ("name",) and "founded" in answer.answers and not cache_lines(tmp_path)
    make(tmp_path, fake).decide(REQUEST, allow_partial=True)
    assert fake.n == 2


@pytest.mark.parametrize("usage", [None, {"input_tokens": 3}, {"cost": "free"}, {"cost": -1}, {"cost": True}])
def test_a_reply_without_a_usable_cost_is_refused(tmp_path, usage):
    body = json.loads(reply_for(REQUEST))
    body.pop("usage")
    if usage is not None:
        body["usage"] = usage
    fake = FakeTransport([(200, {}, json.dumps(body).encode())])
    with pytest.raises(JevError, match=r"usage\.cost"):
        make(tmp_path, fake).decide(REQUEST)
    assert not cache_lines(tmp_path)


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b'{"model": "%s"}' % MODEL.encode()])
def test_a_reply_that_is_not_a_decision_is_refused(tmp_path, body):
    with pytest.raises(JevError):
        make(tmp_path, FakeTransport([(200, {}, body)])).decide(REQUEST)
    assert not cache_lines(tmp_path)


# ---- spend cap


def test_spend_cap_stops_new_calls_but_keeps_answers(tmp_path):
    fake = FakeTransport(cost=0.001)
    client = make(tmp_path, fake, max_usd=0.0015)
    with pytest.raises(JevBudgetExceeded) as err:
        client.decide_many([request_n(i) for i in range(5)], workers=1)
    assert err.value.exit_code == 3 and fake.n == 2 and len(cache_lines(tmp_path)) == 2


def test_a_spend_that_ends_over_the_cap_exits_3_though_no_calls_are_left(tmp_path):
    fake = FakeTransport(cost=2.0)
    client = make(tmp_path, fake, max_usd=0.5)
    with pytest.raises(JevBudgetExceeded) as err:
        client.decide_many([REQUEST], workers=1)
    assert err.value.exit_code == 3 and fake.n == 1
    assert make(tmp_path, fake, max_usd=0.5).decide_many([REQUEST])[0].cached  # the answer was kept


def test_cache_hits_never_count_toward_the_cap(tmp_path):
    fake = FakeTransport(cost=2.0)
    make(tmp_path, fake, max_usd=100).decide(REQUEST)
    rerun = make(tmp_path, fake, max_usd=0.5)
    assert rerun.decide_many([REQUEST])[0].cached and rerun.spent_usd == 0.0


def test_a_zero_cap_refuses_the_first_new_call(tmp_path):
    fake = FakeTransport()
    with pytest.raises(JevBudgetExceeded):
        make(tmp_path, fake, max_usd=0.0).decide(REQUEST)
    assert fake.n == 0


def test_estimate_over_the_cap_stops_before_any_call(tmp_path):
    fake = FakeTransport()
    big = {**REQUEST, "state": {"text": "word " * 200_000}}
    assert estimate_usd([big]) > 0.01
    with pytest.raises(JevBudgetExceeded, match="nothing was sent"):
        make(tmp_path, fake, max_usd=0.01).decide_many([big])
    assert fake.n == 0


# ---- a cache that cannot be written: stop, because every call costs money


def readonly_dir(tmp_path):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    if os.access(folder, os.W_OK):  # running as root: a read-only folder is not read-only
        folder.chmod(0o700)
        pytest.skip("this user can write to a read-only folder")
    return folder


def test_a_cache_that_cannot_be_written_stops_before_the_first_call(tmp_path):
    folder = readonly_dir(tmp_path)
    fake = FakeTransport()
    try:
        client = JevClient(folder / "sub" / "cache.jsonl", api_key=KEY, transport=fake)
        with pytest.raises(JevError, match="cannot write the Jev cache") as err:
            client.decide_many([request_n(i) for i in range(40)], workers=4)
    finally:
        folder.chmod(0o700)
    assert err.value.exit_code == 5 and fake.n == 0 and client.spent_usd == 0.0


def test_a_cache_that_fails_to_save_stops_the_run_after_at_most_one_call_per_worker(tmp_path, monkeypatch):
    def full_disk(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(jev_client.os, "fsync", full_disk)
    fake = FakeTransport()
    with pytest.raises(JevError, match="No space left on device") as err:
        make(tmp_path, fake).decide_many([request_n(i) for i in range(40)], workers=3)
    assert err.value.exit_code == 5 and 1 <= fake.n <= 3


def test_any_error_in_a_worker_stops_the_other_calls(tmp_path, monkeypatch):
    def broken(self, entry):
        raise RuntimeError("something else broke")

    monkeypatch.setattr(JevClient, "_append", broken)
    fake = FakeTransport()
    with pytest.raises(RuntimeError, match="something else broke"):
        make(tmp_path, fake).decide_many([request_n(i) for i in range(40)], workers=3)
    assert 1 <= fake.n <= 3


def test_a_cache_file_that_cannot_be_read_is_a_jev_error(tmp_path):
    path = tmp_path / "cache.jsonl"
    path.write_text("")
    path.chmod(0)
    try:
        if os.access(path, os.R_OK):
            pytest.skip("this user can read any file")
        with pytest.raises(JevError, match="cannot read the Jev cache"):
            make(tmp_path)
    finally:
        path.chmod(0o600)


# ---- an http:// base URL sends the key in the clear


@pytest.mark.parametrize(
    ("base", "warns"),
    [
        ("http://fake-jev:8080/api/alpha", True),
        ("http://203.0.113.5/api", True),
        ("https://openrouter.ai/api/alpha", False),
        ("http://127.0.0.1:9/api", False),
        ("http://localhost:9/api", False),
        ("http://[::1]:9/api", False),
    ],
)
def test_an_http_base_url_for_another_machine_warns_on_stderr_and_in_the_log(
    tmp_path, capsys, caplog, base, warns
):
    caplog.set_level(logging.WARNING)
    JevClient(tmp_path / "c.jsonl", api_key=KEY, base_url=base)
    err = capsys.readouterr().err
    assert ("unencrypted" in err) is warns and ("unencrypted" in caplog.text) is warns
    assert KEY not in err + caplog.text


# ---- the key


def test_missing_key_fails_before_any_call_with_exit_code_4(tmp_path):
    fake = FakeTransport()
    for call in (lambda c: c.decide(REQUEST), lambda c: c.decide_many([REQUEST, request_n(2)])):
        with pytest.raises(JevKeyMissing, match="OPENROUTER_API_KEY") as err:
            call(make(tmp_path, fake, api_key=""))
        assert err.value.exit_code == 4
    assert fake.n == 0


def test_the_key_is_read_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    fake = FakeTransport()
    JevClient(tmp_path / "c.jsonl", transport=fake).decide(REQUEST)
    assert fake.calls[0][2]["Authorization"] == f"Bearer {KEY}"


def test_the_key_appears_in_no_cache_line_error_message_or_log_line(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    seen = []

    def echoing(code):
        def transport(url, body, headers, timeout):
            text = f"rejected {headers['Authorization']} (key {KEY}) sk-or-v1-abcdefghijklmnop"
            return code, {}, json.dumps({"error": {"message": text}}).encode()

        return transport

    def raising(url, body, headers, timeout):
        raise OSError(f"proxy refused {headers['Authorization']}")

    for transport in (echoing(500), echoing(401), raising):
        with pytest.raises(JevError) as err:
            make(tmp_path, transport, max_retries=1).decide(REQUEST)
        seen.append(str(err.value))
    make(tmp_path, FakeTransport()).decide(REQUEST)
    text = "\n".join([*seen, *(r.getMessage() for r in caplog.records), *cache_lines(tmp_path)])
    assert seen and "rejected" in seen[0] and KEY not in text and "sk-or-v1-abcdefghijklmnop" not in text
    assert len(cache_lines(tmp_path)) == 1


def test_a_reply_that_echoes_the_key_is_not_cached(tmp_path):
    body = json.loads(reply_for(REQUEST))
    body["note"] = f"hello {KEY}"
    with pytest.raises(JevError, match="API key"):
        make(tmp_path, FakeTransport([(200, {}, json.dumps(body).encode())])).decide(REQUEST)
    assert not cache_lines(tmp_path)


@pytest.mark.parametrize(
    "bad", ["fake\nkey", "fake\r\nX-Injected: 1", "fake key", "fake\tkey", "fake\x00key", "caf\u00e9-key"]
)
def test_a_key_that_would_break_the_header_exits_4_before_any_call_and_is_never_printed(
    tmp_path, caplog, bad
):
    caplog.set_level(logging.DEBUG)
    fake = FakeTransport()
    for call in (lambda c: c.decide(REQUEST), lambda c: c.decide_many([REQUEST, request_n(2)])):
        with pytest.raises(JevKeyMissing, match="has spaces or control characters") as err:
            call(make(tmp_path, fake, api_key=bad))
        assert err.value.exit_code == 4 and bad.strip() not in str(err.value)
    assert fake.n == 0 and "fake" not in caplog.text and not cache_lines(tmp_path)


def test_a_bad_key_is_not_needed_when_every_answer_is_cached(tmp_path):
    fake = FakeTransport()
    make(tmp_path, fake).decide(REQUEST)
    assert make(tmp_path, fake, api_key="bad key").decide(REQUEST).cached and fake.n == 1


def test_an_unexpected_error_from_the_transport_is_scrubbed_and_hides_its_chain(tmp_path):
    def broken(url, body, headers, timeout):
        raise ValueError(f"Invalid header value {headers['Authorization']!r}")

    with pytest.raises(JevError, match="the transport failed") as err:
        make(tmp_path, broken).decide(REQUEST)
    shown = "".join(traceback.format_exception(err.value))
    assert err.value.exit_code == 5 and KEY not in shown and "***" in str(err.value)


def test_a_folder_as_the_cache_path_is_refused_up_front(tmp_path):
    folder = tmp_path / "cache"
    folder.mkdir()
    with pytest.raises(JevError, match="is a folder"):
        JevClient(folder, api_key=KEY, transport=FakeTransport())


# ---- many requests


def test_decide_many_keeps_input_order_and_sends_a_repeated_request_once(tmp_path):
    fake = FakeTransport()
    requests = [request_n(2), request_n(1), request_n(2), request_n(3)]
    answers = make(tmp_path, fake).decide_many(requests, workers=4)
    assert [a.key for a in answers] == [request_key(r) for r in requests]
    assert fake.n == 3 and [a.cached for a in answers] == [False, False, True, False]


def test_summary_adds_cost_tokens_and_latency_of_all_answers(tmp_path):
    fake = FakeTransport(cost=0.002)
    client = make(tmp_path, fake)
    client.decide(REQUEST)
    answers = make(tmp_path, fake).decide_many([REQUEST, request_n(2)])
    summary = make(tmp_path, fake).summary(answers)
    assert (summary["requests"], summary["cached"], summary["model"]) == (2, 1, MODEL)
    assert summary["cost_usd"] == pytest.approx(0.004) and summary["input_tokens"] == 200
    assert summary["latency_p95_s"] is not None and summary["spent_usd"] == 0.0


def test_settings_come_from_arguments_then_the_environment_then_defaults(tmp_path, monkeypatch):
    assert JevClient(tmp_path / "a", api_key="").url == DEFAULT_BASE_URL + "/decisions"
    assert JevClient(tmp_path / "a", api_key="").model == DEFAULT_MODEL
    monkeypatch.setenv("TM_JEV_BASE_URL", "http://127.0.0.1:1/x/")
    monkeypatch.setenv("TM_JEV_MODEL", "m-env")
    monkeypatch.setenv("TM_JEV_RESPONSE_MODEL", "m-env-dated")
    client = JevClient(tmp_path / "a", api_key="")
    assert (client.url, client.model, client.expected_model) == (
        "http://127.0.0.1:1/x/decisions",
        "m-env",
        "m-env-dated",
    )
    assert JevClient(tmp_path / "a", api_key="", model="m-arg").model == "m-arg"


def test_the_example_files_match_what_the_client_accepts(tmp_path):
    folder = REPO / "docs/shared_formats/jev"
    reply = (folder / "decision_response.example.json").read_bytes()
    fake = FakeTransport([(200, {}, reply)])
    answer = make(tmp_path, fake).decide(REQUEST)
    assert (
        answer.model == MODEL and answer.input_tokens == 412 and answer.cost_usd == pytest.approx(0.0000173)
    )
    assert 0 <= answer.answers["name"]["noul"] <= 1


# ---- the real transport, against a stub server on this machine


class Stub(ThreadingHTTPServer):
    def __init__(self, script):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                self.server.seen.append((self.path, dict(self.headers), self.rfile.read(length)))
                status, headers, body = self.server.script.pop(0)
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        super().__init__(("127.0.0.1", 0), Handler)
        self.script, self.seen = list(script), []
        self.url = f"http://127.0.0.1:{self.server_address[1]}/api/alpha"


@pytest.fixture
def stub():
    servers = []

    def start(script):
        server = Stub(script)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_the_real_transport_posts_json_with_the_key_and_retries_a_429(tmp_path, stub):
    server = stub([(429, {"Retry-After": "0"}, b"{}"), (200, {}, reply_for(REQUEST))])
    client = JevClient(tmp_path / "c.jsonl", api_key=KEY, base_url=server.url, sleep=lambda s: None)
    answer = client.decide(REQUEST)
    assert answer.answers["name"] == {"noul": 0.8} and len(server.seen) == 2
    path, headers, body = server.seen[-1]
    assert path == "/api/alpha/decisions" and headers["Authorization"] == f"Bearer {KEY}"
    assert headers["Content-Type"] == "application/json" and json.loads(body) == REQUEST


def test_the_real_transport_does_not_follow_a_redirect(tmp_path, stub):
    server = stub([(302, {"Location": "http://127.0.0.1:9/elsewhere"}, b"")])
    client = JevClient(tmp_path / "c.jsonl", api_key=KEY, base_url=server.url, sleep=lambda s: None)
    with pytest.raises(JevError, match="HTTP 302"):
        client.decide(REQUEST)
    assert len(server.seen) == 1


def test_the_real_transport_retries_a_refused_connection(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = JevClient(
        tmp_path / "c.jsonl",
        api_key=KEY,
        base_url=f"http://127.0.0.1:{port}/api",
        sleep=lambda s: None,
        max_retries=2,
    )
    with pytest.raises(JevError, match="after 3 tries") as err:
        client.decide(REQUEST)
    assert err.value.exit_code == 5


# ---- the file itself


def test_the_client_imports_only_the_standard_library():
    tree = ast.parse(Path(jev_client.__file__).read_text())
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import ties the client to its package"
            modules.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            modules.update(a.name.split(".")[0] for a in node.names)
    assert modules <= set(sys.stdlib_module_names)


def test_fusions_and_matchings_copies_are_byte_identical():
    fusion = REPO / "containers/fusion/src/fusion_engine/jev_client.py"
    matching = REPO / "containers/matching/jev_client.py"
    assert (
        hashlib.sha256(fusion.read_bytes()).hexdigest() == hashlib.sha256(matching.read_bytes()).hexdigest()
    )
