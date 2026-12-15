import asyncio
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import crypt, jwt
from starlette.responses import PlainTextResponse

from trustmerge_mcp import auth
from trustmerge_mcp.auth import GoogleIdTokenAuth
from trustmerge_mcp.settings import Settings, check_http, is_loopback_host, load_settings

AUDIENCE = "https://mcp.example.com"
CLAIMS = {
    "iss": "https://accounts.google.com",
    "aud": AUDIENCE,
    "email": "ada@example.com",
    "email_verified": True,
}


async def _inner(scope, receive, send):
    await PlainTextResponse("reached")(scope, receive, send)


def _fake_verify(token):
    override = {
        "wrong.audience.sig": {"aud": "https://other.example.com"},
        "unverified.email.sig": {"email_verified": False},
        "wrong.email.sig": {"email": "eve@example.com"},
        "wrong.issuer.sig": {"iss": "https://other.example.com"},
        "uppercase.email.sig": {"email": "ADA@example.COM"},
    }.get(token, {})
    return CLAIMS | override


def _request(header=None, *, verify=_fake_verify, method="POST", path="/mcp"):
    app = GoogleIdTokenAuth(_inner, verify, (AUDIENCE,), ("Ada@Example.com",))

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://mcp") as client:
            return await client.request(method, path, headers={"Authorization": header} if header else {})

    return asyncio.run(run())


@pytest.mark.parametrize(
    "header",
    [
        None,
        "Basic YWRhOnNlY3JldA==",
        "Bearer",
        "Bearer malformed",
        "Bearer wrong.audience.sig",
        "Bearer unverified.email.sig",
        "Bearer wrong.email.sig",
        "Bearer wrong.issuer.sig",
    ],
    ids=["missing", "wrong-scheme", "empty", "malformed", "audience", "unverified", "principal", "issuer"],
)
def test_rejects_callers_without_an_allowed_token(header, caplog):
    caplog.set_level(logging.WARNING, logger="trustmerge.mcp.auth")
    response = _request(header)
    assert response.status_code == 401
    assert response.json() == {"error": "unauthorized"}
    assert response.headers["www-authenticate"] == "Bearer"
    assert "Rejected MCP request" in caplog.text
    if header and " " in header:
        assert header.split(" ", 1)[1] not in caplog.text


def test_valid_token_reaches_the_app_with_any_email_case():
    assert _request("Bearer valid.token.sig").text == "reached"
    assert _request("bearer uppercase.email.sig").text == "reached"


def test_healthz_needs_no_token():
    assert _request(method="GET", path="/healthz").text == "reached"


@pytest.mark.parametrize("method", ["HEAD", "POST", "PUT", "DELETE"])
def test_only_get_healthz_skips_the_token(method):
    assert _request(method=method, path="/healthz").status_code == 401


@pytest.fixture(scope="module")
def signed_tokens():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    def sign(exp, key=key, key_id="test-key"):
        signer = crypt.RSASigner(key, key_id)
        return jwt.encode(signer, CLAIMS | {"iat": 0, "exp": exp}).decode()

    future = int(time.time()) + 3600
    return (
        json.dumps({"test-key": pem.decode()}).encode(),
        {
            "valid": sign(future),
            "expired": sign(1),
            "bad signature": sign(future, other_key),
            "rotated": sign(future, key_id="rotated-key"),
            "next": sign(future, key_id="next-key"),
        },
    )


def _now(fetch):
    fetch()


def _mock_certs(monkeypatch, data, headers, outcomes=()):
    calls = []
    responses = iter(outcomes)

    def fetch(url, *, method, timeout):
        calls.append((url, method, timeout))
        response = next(responses, SimpleNamespace(data=data, status=200, headers=headers))
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr("google.auth.transport.requests.Request", lambda: fetch)
    return calls


@pytest.mark.parametrize(
    ("headers", "lifetime"),
    [({"Cache-Control": "public, max-age=120"}, 120), ({"Cache-Control": "max-age=0"}, 60), ({}, 300)],
)
def test_google_verifier_reuses_certs_until_expiry(monkeypatch, signed_tokens, headers, lifetime):
    certs, tokens = signed_tokens
    calls = _mock_certs(monkeypatch, certs, headers)
    now = 1000
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    verify = auth.google_verifier(("other-audience", AUDIENCE), start=_now)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(verify, [tokens["valid"]] * 2))
    assert [claims["aud"] for claims in results] == [AUDIENCE, AUDIENCE]
    now += lifetime - 1
    verify(tokens["valid"])
    assert calls == [(auth.GOOGLE_CERTS_URL, "GET", 10)]
    now += 1
    verify(tokens["valid"])
    assert calls == [(auth.GOOGLE_CERTS_URL, "GET", 10)] * 2


@pytest.mark.parametrize("warm", [False, True], ids=["cold", "warm"])
@pytest.mark.parametrize("failure", ["status", "timeout", "empty", "bad-json"])
def test_google_verifier_backs_off_after_cert_fetch_failure(
    monkeypatch, signed_tokens, caplog, warm, failure
):
    certs, tokens = signed_tokens
    good = SimpleNamespace(data=certs, status=200, headers={"Cache-Control": "max-age=60"})
    bad = {
        "status": SimpleNamespace(status=500),
        "timeout": TimeoutError(),
        "empty": SimpleNamespace(data=b"{}", status=200),
        "bad-json": SimpleNamespace(data=b"invalid", status=200),
    }[failure]
    calls = _mock_certs(monkeypatch, certs, {}, [good, bad] if warm else [bad])
    now = 1000
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    verify = auth.google_verifier((AUDIENCE,), start=_now)
    header = f"Bearer {tokens['valid']}"
    if warm:
        assert _request(header, verify=verify).status_code == 200
        now += 60

    expected = 200 if warm else 401
    assert _request(header, verify=verify).status_code == expected
    now += 29
    assert _request(header, verify=verify).status_code == expected
    assert _request(f"Bearer {tokens['rotated']}", verify=verify).status_code == 401
    assert len(calls) == (2 if warm else 1)
    assert caplog.text.count("Google certificate refresh failed") == 1

    now += 1
    assert _request(header, verify=verify).status_code == 200
    assert len(calls) == (3 if warm else 2)


def test_google_verifier_refreshes_for_unknown_key_once_per_minute(monkeypatch, signed_tokens):
    certs, tokens = signed_tokens
    keys = json.loads(certs)
    responses = []
    for key_id in ("test-key", "rotated-key", "next-key"):
        data = json.dumps({key_id: keys["test-key"]}).encode()
        responses.append(SimpleNamespace(data=data, status=200, headers={}))
    calls = _mock_certs(monkeypatch, certs, {}, responses)
    now = 1000
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    verify = auth.google_verifier((AUDIENCE,))
    assert _request(f"Bearer {tokens['valid']}", verify=verify).status_code == 200
    assert len(calls) == 1
    assert _request(f"Bearer {tokens['rotated']}", verify=verify).status_code == 200
    now += 59
    assert _request(f"Bearer {tokens['next']}", verify=verify).status_code == 401
    assert len(calls) == 2
    now += 1
    assert _request(f"Bearer {tokens['next']}", verify=verify).status_code == 200
    assert len(calls) == 3


def test_google_verifier_stops_using_stale_certs_after_the_grace(monkeypatch, signed_tokens):
    certs, tokens = signed_tokens
    good = SimpleNamespace(data=certs, status=200, headers={"Cache-Control": "max-age=60"})
    calls = _mock_certs(monkeypatch, certs, {}, [good, *[TimeoutError()] * 3])
    now = 1000
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    verify = auth.google_verifier((AUDIENCE,), start=_now)
    header = f"Bearer {tokens['valid']}"
    assert _request(header, verify=verify).status_code == 200
    now += 60 + auth.STALE_GRACE - 1
    assert _request(header, verify=verify).status_code == 200
    assert len(calls) == 2
    now += 1
    assert _request(header, verify=verify).status_code == 401
    now += auth.RETRY_AFTER
    assert _request(header, verify=verify).status_code == 401
    assert len(calls) == 3


def test_google_verifier_refreshes_without_blocking_a_warm_cache(monkeypatch, signed_tokens):
    certs, tokens = signed_tokens
    release, started = threading.Event(), threading.Event()
    good = SimpleNamespace(data=certs, status=200, headers={"Cache-Control": "max-age=60"})

    def slow():
        started.set()
        release.wait(5)
        return good

    calls = []

    def fetch(url, *, method, timeout):
        calls.append(url)
        return good if len(calls) == 1 else slow()

    monkeypatch.setattr("google.auth.transport.requests.Request", lambda: fetch)
    now = 1000
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    verify = auth.google_verifier((AUDIENCE,))
    try:
        verify(tokens["valid"])
        now += 60
        assert verify(tokens["valid"])["aud"] == AUDIENCE
        assert started.wait(5)
        assert verify(tokens["valid"])["aud"] == AUDIENCE
        assert len(calls) == 2
    finally:
        release.set()


def test_google_verifier_recovers_when_the_refresh_thread_cannot_start(monkeypatch, signed_tokens, caplog):
    certs, tokens = signed_tokens
    good = SimpleNamespace(data=certs, status=200, headers={"Cache-Control": "max-age=60"})
    calls = _mock_certs(monkeypatch, certs, {}, [good])
    starts = []
    broken = True

    def start(fetch):
        starts.append(fetch)
        if broken:
            raise RuntimeError("can't start new thread")
        fetch()

    now = 1000
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now))
    verify = auth.google_verifier((AUDIENCE,), start=start)
    header = f"Bearer {tokens['valid']}"
    assert _request(header, verify=verify).status_code == 200
    now += 60
    assert _request(header, verify=verify).status_code == 200
    assert "refresh could not start" in caplog.text
    now += auth.RETRY_AFTER - 1
    assert _request(header, verify=verify).status_code == 200
    assert len(starts) == 1
    now += 1
    assert _request(header, verify=verify).status_code == 200
    assert len(starts) == 2
    now = 1000 + 60 + auth.STALE_GRACE - 1
    assert _request(header, verify=verify).status_code == 200
    now += 1
    assert _request(header, verify=verify).status_code == 401
    assert (len(starts), len(calls)) == (3, 1)
    broken = False
    now += auth.RETRY_AFTER
    assert _request(header, verify=verify).status_code == 200
    assert len(calls) == 2
    now += 300
    assert _request(header, verify=verify).status_code == 200
    assert (len(starts), len(calls)) == (4, 3)


def test_google_verifier_wakes_waiters_when_the_refresh_thread_cannot_start(monkeypatch, signed_tokens):
    certs, tokens = signed_tokens
    good = SimpleNamespace(data=certs, status=200, headers={"Cache-Control": "max-age=60"})
    _mock_certs(monkeypatch, certs, {}, [good])
    entered, result = threading.Event(), []
    now = 1000

    def monotonic():
        if threading.current_thread().name == "waiter":
            entered.set()
        return now

    def wait():
        try:
            verify(tokens["valid"])
        except ValueError as exc:
            result.append(str(exc))

    def start(fetch):
        nonlocal now
        now = 1000 + 60 + auth.STALE_GRACE
        waiter.start()
        assert entered.wait(5)
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=monotonic))
    verify = auth.google_verifier((AUDIENCE,), start=start)
    waiter = threading.Thread(target=wait, name="waiter", daemon=True)
    verify(tokens["valid"])
    now += 60
    with pytest.raises(ValueError, match="certificates unavailable"):
        verify(tokens["valid"])
    waiter.join(5)
    assert not waiter.is_alive()
    assert result == ["Google certificates unavailable"]


def test_malformed_token_does_not_fetch_certs(monkeypatch, signed_tokens):
    certs, _ = signed_tokens
    calls = _mock_certs(monkeypatch, certs, {})
    verify = auth.google_verifier((AUDIENCE,))
    assert _request("Bearer x", verify=verify).status_code == 401
    assert not calls


@pytest.mark.parametrize("failure", ["expired", "bad signature"])
def test_google_verifier_rejects_invalid_signed_tokens(monkeypatch, signed_tokens, failure):
    certs, tokens = signed_tokens
    _mock_certs(monkeypatch, certs, {})
    verify = auth.google_verifier((AUDIENCE,))
    rejected = _request(f"Bearer {tokens[failure]}", verify=verify)
    accepted = _request(f"Bearer {tokens['valid']}", verify=verify)
    assert rejected.status_code == 401
    assert accepted.status_code == 200


@pytest.mark.parametrize(
    "hosts",
    ["", "localhost:*,127.0.0.1:*", "[::1]:*", "::1", "LOCALHOST", "127.0.0.1:8765", "127.0.0.2:*"],
)
def test_local_hosts_run_without_auth(monkeypatch, hosts):
    monkeypatch.setenv("TM_MCP_ALLOWED_HOSTS", hosts)
    monkeypatch.setenv("TM_MCP_AUTH", "none")
    settings = load_settings()
    check_http(settings, "127.0.0.1")
    assert settings.mcp_auth is None


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("localhost", True),
        (" LOCALHOST ", True),
        ("127.0.0.1", True),
        ("127.8.9.10", True),
        ("::1", True),
        ("[::1]", True),
        ("0.0.0.0", False),
        ("::", False),
        ("10.78.0.5", False),
        ("", False),
        ("localhost.example.com", False),
        ("127.0.0.1.example.com", False),
        ("127.0.0.1:8765", False),
        ("[::1", False),
    ],
)
def test_loopback_hosts(host, loopback):
    assert is_loopback_host(host) is loopback


@pytest.mark.parametrize(
    "entry", ["127.0.0.1.example.com:*", "localhost.example.com", "[::2]:*", "0.0.0.0:*"]
)
def test_lookalike_hosts_need_google_auth(entry):
    with pytest.raises(ValueError, match="TM_MCP_AUTH must be google"):
        check_http(Settings(http_allowed_hosts=(entry,)))


@pytest.mark.parametrize("value", [None, "", "none"])
def test_non_local_host_needs_google_auth(monkeypatch, value):
    monkeypatch.setenv("TM_MCP_ALLOWED_HOSTS", "localhost:*,mcp.example.com")
    if value is None:
        monkeypatch.delenv("TM_MCP_AUTH", raising=False)
    else:
        monkeypatch.setenv("TM_MCP_AUTH", value)
    with pytest.raises(ValueError, match="TM_MCP_AUTH must be google"):
        check_http(load_settings())


@pytest.mark.parametrize(
    ("audiences", "principals"),
    [("", "ada@example.com"), (AUDIENCE, ""), (" , ", " ")],
)
def test_google_auth_needs_both_lists(monkeypatch, audiences, principals):
    monkeypatch.setenv("TM_MCP_AUTH", "google")
    monkeypatch.setenv("TM_MCP_AUDIENCES", audiences)
    monkeypatch.setenv("TM_MCP_ALLOWED_PRINCIPALS", principals)
    with pytest.raises(ValueError, match="needs TM_MCP_AUDIENCES and TM_MCP_ALLOWED_PRINCIPALS"):
        check_http(load_settings())


def test_google_auth_settings_load(monkeypatch):
    monkeypatch.setenv("TM_MCP_ALLOWED_HOSTS", "mcp.example.com")
    monkeypatch.setenv("TM_MCP_AUTH", " Google ")
    monkeypatch.setenv("TM_MCP_AUDIENCES", f"{AUDIENCE}, client-id")
    monkeypatch.setenv("TM_MCP_ALLOWED_PRINCIPALS", "ada@example.com")
    settings = load_settings()
    check_http(settings, "0.0.0.0")
    assert (settings.mcp_auth, settings.mcp_audiences) == ("google", (AUDIENCE, "client-id"))
    assert settings.mcp_allowed_principals == ("ada@example.com",)


def test_unknown_auth_mode_fails():
    with pytest.raises(ValueError, match="google or none"):
        check_http(Settings(mcp_auth="iap"))


@pytest.mark.parametrize("prefix", ["user:", "serviceAccount:", "group:"])
def test_iam_principal_prefixes_fail(monkeypatch, prefix):
    monkeypatch.setenv("TM_MCP_AUTH", "google")
    monkeypatch.setenv("TM_MCP_AUDIENCES", AUDIENCE)
    monkeypatch.setenv("TM_MCP_ALLOWED_PRINCIPALS", f"ada@example.com, {prefix}grace@example.com")
    with pytest.raises(ValueError, match="TM_MCP_ALLOWED_PRINCIPALS must use bare emails"):
        check_http(load_settings())
