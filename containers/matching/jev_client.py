"""Jev decision client: stdlib only, crash-safe cache, retries, spend cap. Fusion and matching keep identical copies."""

from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import http.client
import json
import logging
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("jev")

DEFAULT_BASE_URL = "https://openrouter.ai/api/alpha"
DEFAULT_MODEL = "typesafe/jev-1.13"
DEFAULT_RESPONSE_MODEL = "typesafe/jev-1.13-20260917"
INPUT_USD_PER_M = 0.042  # listed price, used only for the pre-run estimate
WORKERS = 4
MAX_RETRIES = 6
TIMEOUT_S = 30.0
MAX_RETRY_AFTER_S = 120.0
LOOPBACK = ("127.0.0.1", "::1", "localhost")

EXIT_BUDGET, EXIT_NO_KEY, EXIT_PROVIDER = 3, 4, 5

# (url, body, headers, timeout) -> (status, response headers, body)
Transport = Callable[[str, bytes, dict[str, str], float], tuple[int, dict[str, str], bytes]]


class JevError(RuntimeError):
    """The provider failed, or sent a reply we refuse (exit 5)."""

    exit_code = EXIT_PROVIDER


class JevKeyMissing(JevError):
    exit_code = EXIT_NO_KEY


class JevBudgetExceeded(JevError):
    exit_code = EXIT_BUDGET


@dataclass(frozen=True)
class JevAnswer:
    key: str
    answers: dict[str, dict[str, Any]]
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float
    cached: bool
    missing: tuple[str, ...] = ()  # asked questions the reply left out (only with allow_partial)


def request_key(request: dict[str, Any]) -> str:
    """sha256 of the request as canonical JSON, so key order does not matter."""
    text = json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def estimate_usd(requests: Iterable[dict[str, Any]]) -> float:
    """Input cost at the listed price, counting 4 bytes to a token."""
    size = sum(len(json.dumps(r, ensure_ascii=False).encode("utf-8")) for r in requests)
    return size / 4 / 1e6 * INPUT_USD_PER_M


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _percentile(sorted_values: list[float], q: float) -> float | None:
    if not sorted_values:
        return None
    return round(sorted_values[max(math.ceil(q * len(sorted_values)) - 1, 0)], 4)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # a redirect is an error, so the key never follows it elsewhere


_OPENER = urllib.request.build_opener(_NoRedirect)


def urllib_transport(
    url: str, body: bytes, headers: dict[str, str], timeout: float
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        with err:
            return err.code, dict(err.headers), err.read()


class JevClient:
    """Asks Jev for decisions. Answers are cached on disk by request, so a rerun pays only for what is new."""

    def __init__(
        self,
        cache_path: str | Path,
        *,
        model: str | None = None,
        expected_model: str | None = None,
        base_url: str | None = None,
        max_usd: float = 1.0,
        api_key: str | None = None,
        transport: Transport | None = None,
        sleep: Callable[[float], None] | None = None,
        timeout_s: float = TIMEOUT_S,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        self.model = model or os.environ.get("TM_JEV_MODEL") or DEFAULT_MODEL
        self.expected_model = (
            expected_model or os.environ.get("TM_JEV_RESPONSE_MODEL") or DEFAULT_RESPONSE_MODEL
        )
        base = base_url or os.environ.get("TM_JEV_BASE_URL") or DEFAULT_BASE_URL
        self.url = base.rstrip("/") + "/decisions"
        parts = urllib.parse.urlsplit(self.url)
        if parts.scheme == "http" and parts.hostname not in LOOPBACK:
            note = f"jev: TM_JEV_BASE_URL uses http:// for host {parts.hostname}, so the API key is sent unencrypted"
            log.warning(note)
            print(note, file=sys.stderr)
        self.max_usd = max_usd
        self._key = (os.environ.get("OPENROUTER_API_KEY", "") if api_key is None else api_key).strip()
        self._transport = transport or urllib_transport
        self._sleep = sleep or time.sleep
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.cache_path = Path(cache_path)
        self.spent_usd = 0.0  # new calls only; a cache hit costs nothing
        self.new_calls = 0
        self._cache: dict[str, dict[str, Any]] = {}
        self._offset = 0
        self._torn_at = -1
        self._writable = False
        if self.cache_path.is_dir():
            raise JevError(f"the Jev cache path {self.cache_path} is a folder, not a file")
        self._lock = threading.Lock()
        self._refresh()

    # ---- cache

    def _refresh(self) -> None:
        """Read the lines other writers added since the last read. A torn last line is skipped."""
        try:
            with open(self.cache_path, "rb") as f:
                fcntl.flock(f, fcntl.LOCK_SH)
                f.seek(self._offset)
                data = f.read()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise JevError(f"cannot read the Jev cache {self.cache_path}: {exc.strerror or exc}") from None
        end = data.rfind(b"\n") + 1
        for line in data[:end].splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
                ok = isinstance(entry.get("key"), str) and isinstance(entry.get("response"), dict)
            except (ValueError, AttributeError):
                ok = False
            if not ok:
                log.warning("jev cache: skipped a line that is not a whole answer")
            elif entry.get("model") == self.expected_model:
                self._cache[entry["key"]] = entry
        if data[end:].strip() and self._torn_at != self._offset + end:
            log.warning("jev cache: ignoring a half-written last line")
            self._torn_at = self._offset + end
        self._offset += end

    def _append(self, entry: dict[str, Any]) -> None:
        """One whole line per write, under an exclusive lock, so processes sharing the file never interleave."""
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        if self._key and self._key in line:
            raise JevError("refusing to write the API key into the cache")
        data = line.encode("utf-8")
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.cache_path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "r+b", buffering=0) as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                size = os.fstat(fd).st_size
                if size and os.pread(fd, 1, size - 1) != b"\n":
                    data = b"\n" + data  # end a line a crashed writer left half-written
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
                os.fsync(fd)
        except OSError as exc:
            raise JevError(f"cannot write the Jev cache {self.cache_path}: {exc.strerror or exc}") from None

    @contextmanager
    def _reservation(self, key: str) -> Iterator[None]:
        """Hold this request's cross-process reservation until its answer is cached."""
        lock_dir = self.cache_path.parent / f".{self.cache_path.name}.locks"
        lock_path = lock_dir / key
        fd = -1
        try:
            lock_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as exc:
            if fd >= 0:
                os.close(fd)
            raise JevError(f"cannot reserve the Jev cache {self.cache_path}: {exc.strerror or exc}") from None
        try:
            yield
        finally:
            os.close(fd)

    def _require_key(self) -> None:
        """Exit 4 unless the key is set and is one printable word: a CR, LF or space would break the header."""
        if not self._key:
            raise JevKeyMissing("OPENROUTER_API_KEY is not set")
        if not re.fullmatch(r"[!-~]+", self._key):
            raise JevKeyMissing("OPENROUTER_API_KEY has spaces or control characters inside it")

    def _ensure_writable(self) -> None:
        """Before the first paid call: a paid answer that cannot be saved is lost, so stop here instead."""
        if self._writable:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(self.cache_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600))
        except OSError as exc:
            raise JevError(f"cannot write the Jev cache {self.cache_path}: {exc.strerror or exc}") from None
        self._writable = True

    def _lookup(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            if key not in self._cache:
                self._refresh()
            return self._cache.get(key)

    def is_cached(self, request: dict[str, Any]) -> bool:
        return self._lookup(request_key(request)) is not None

    def _from_entry(self, entry: dict[str, Any], cached: bool) -> JevAnswer:
        reply = entry["response"]
        usage = reply.get("usage") or {}
        return JevAnswer(
            key=entry["key"],
            answers=reply.get("answers") or {},
            model=str(entry.get("model")),
            input_tokens=int(_num(usage.get("input_tokens")) or 0),
            output_tokens=int(_num(usage.get("output_tokens")) or 0),
            cost_usd=_num(usage.get("cost")) or 0.0,
            latency_s=_num(entry.get("latency_s")) or 0.0,
            cached=cached,
        )

    # ---- calls

    def _scrub(self, text: object) -> str:
        """Strip anything that looks like a key before text goes into an error or a log line."""
        out = str(text)
        if self._key:
            out = out.replace(self._key, "***")
        return re.sub(r"sk-[A-Za-z0-9_-]{8,}", "***", out)

    def _reason(self, body: bytes) -> str:
        try:
            message = json.loads(body)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            return ""
        return ": " + self._scrub(message)[:200]

    def _retry_delay(self, attempt: int, headers: dict[str, str]) -> float:
        lowered = {k.lower(): v for k, v in headers.items()}
        try:
            return min(max(float(lowered["retry-after"]), 0.0), MAX_RETRY_AFTER_S)
        except (KeyError, ValueError):
            return float(min(2**attempt, 30))

    def _check_budget(self) -> None:
        if self.spent_usd >= self.max_usd:
            raise JevBudgetExceeded(
                f"cap of ${self.max_usd:.2f} reached; answers so far are cached, and a rerun resumes"
            )

    def decide(self, request: dict[str, Any], *, allow_partial: bool = False) -> JevAnswer:
        """One answer: from the cache, else from Jev. With allow_partial, missing answers are left out, not refused."""
        key = request_key(request)
        entry = self._lookup(key)
        if entry is not None:
            return self._from_entry(entry, cached=True)
        self._require_key()
        self._ensure_writable()
        with self._reservation(key):
            entry = self._lookup(key)
            if entry is not None:
                return self._from_entry(entry, cached=True)
            return self._decide_reserved(key, request, allow_partial)

    def _decide_reserved(self, key: str, request: dict[str, Any], allow_partial: bool) -> JevAnswer:
        with self._lock:
            self._check_budget()
        body = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        last = ""
        for attempt in range(self.max_retries + 1):
            started = time.monotonic()
            try:
                status, reply_headers, reply = self._transport(self.url, body, headers, self.timeout_s)
            except (OSError, http.client.HTTPException) as exc:
                status, reply_headers, reply = 0, {}, b""
                last = f"{type(exc).__name__}: {self._scrub(exc)}"[:200]
            except Exception as exc:  # not retried; its text may hold the key, so scrub it and hide the chain
                text = f"{type(exc).__name__}: {self._scrub(exc)[:200]}"
                raise JevError(f"the transport failed ({text})") from None
            else:
                latency = time.monotonic() - started
                if status == 200:
                    return self._accept(key, request, reply, latency, allow_partial)
                last = f"HTTP {status}{self._reason(reply)}"
                if not (status == 429 or status >= 500):
                    raise JevError(f"Jev refused the request ({last})")
            if attempt == self.max_retries:
                break
            delay = self._retry_delay(attempt, reply_headers)
            log.warning("jev: %s; retry %d of %d in %.0f s", last, attempt + 1, self.max_retries, delay)
            self._sleep(delay)
        raise JevError(f"Jev did not answer after {self.max_retries + 1} tries ({last})")

    def _accept(
        self, key: str, request: dict[str, Any], body: bytes, latency: float, allow_partial: bool
    ) -> JevAnswer:
        try:
            reply = json.loads(body)
        except ValueError:
            raise JevError("Jev sent a reply that is not JSON") from None
        if not isinstance(reply, dict):
            raise JevError("Jev sent a reply that is not a JSON object")
        usage = reply.get("usage") if isinstance(reply.get("usage"), dict) else {}
        cost = _num(usage.get("cost"))
        with self._lock:
            self.new_calls += 1
            self.spent_usd += cost or 0.0  # a refused reply was still billed
        if reply.get("model") != self.expected_model:
            raise JevError(
                f"Jev answered as model {self._scrub(reply.get('model'))!r}, expected {self.expected_model!r}"
            )
        answers = reply.get("answers")
        if not isinstance(answers, dict):
            raise JevError("Jev's reply has no answers")
        if cost is None or cost < 0:
            raise JevError("Jev's reply has no usable usage.cost, so spending cannot be counted")
        asked = list((request.get("questions") or {}).keys())
        missing = tuple(q for q in asked if not isinstance(answers.get(q), dict))
        if missing and not allow_partial:
            raise JevError(f"Jev left {len(missing)} of {len(asked)} questions unanswered; reply not used")
        entry = {
            "key": key,
            "model": reply["model"],
            "response": reply,
            "latency_s": round(latency, 4),
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        if not missing:  # an incomplete reply is used once and asked again next time
            self._append(entry)
            with self._lock:
                self._cache[key] = entry
        return dataclasses.replace(self._from_entry(entry, cached=False), missing=missing)

    def decide_many(
        self, requests: Iterable[dict[str, Any]], workers: int = WORKERS, *, allow_partial: bool = False
    ) -> list[JevAnswer]:
        """Answers in input order. In-flight calls finish and are cached before an error is raised."""
        requests = list(requests)
        keys = [request_key(r) for r in requests]
        first: dict[str, int] = {}  # one call per distinct request, in input order
        for i, k in enumerate(keys):
            first.setdefault(k, i)
        with self._lock:
            self._refresh()
            todo = [requests[i] for k, i in first.items() if k not in self._cache]
        if todo:
            self._require_key()
        if todo:
            self._ensure_writable()
        self._preflight(todo)
        stop = threading.Event()

        def work(i: int) -> JevAnswer | None:
            if stop.is_set():
                return None
            try:
                return self.decide(requests[i], allow_partial=allow_partial)
            except BaseException:  # whatever went wrong, send nothing more: every call costs money
                stop.set()
                raise

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {k: pool.submit(work, i) for k, i in first.items()}
            errors: list[Exception] = []
            done: dict[str, JevAnswer] = {}
            for key, future in futures.items():
                try:
                    answer = future.result()
                except Exception as exc:
                    errors.append(exc)
                else:
                    if answer is not None:
                        done[key] = answer
        if errors:
            raise errors[0]
        self.check_spent()
        seen: set[str] = set()
        out = []
        for key in keys:
            out.append(done[key] if key not in seen else dataclasses.replace(done[key], cached=True))
            seen.add(key)
        return out

    def _preflight(self, todo: list[dict[str, Any]]) -> None:
        if not todo:
            return
        estimate = estimate_usd(todo)
        if estimate > self.max_usd - self.spent_usd:
            raise JevBudgetExceeded(
                f"estimate ${estimate:.4f} is over the ${self.max_usd:.2f} cap; nothing was sent"
            )

    def check_spent(self) -> None:
        """Exit 3 when the spend ended at or over the cap, even if every question was answered."""
        if self.new_calls and self.spent_usd >= self.max_usd:
            raise JevBudgetExceeded(
                f"spent ${self.spent_usd:.4f}, at or over the ${self.max_usd:.2f} cap; "
                "answers are cached, and a rerun resumes"
            )

    def summary(self, answers: Iterable[JevAnswer]) -> dict[str, object]:
        """Model, request counts, cost, tokens and latency of a set of answers (cached ones included)."""
        answers = list(answers)
        latencies = sorted(a.latency_s for a in answers)
        return {
            "model": self.expected_model,
            "requests": len(answers),
            "cached": sum(a.cached for a in answers),
            "cost_usd": round(sum(a.cost_usd for a in answers), 6),
            "spent_usd": round(self.spent_usd, 6),
            "input_tokens": sum(a.input_tokens for a in answers),
            "output_tokens": sum(a.output_tokens for a in answers),
            "latency_p50_s": _percentile(latencies, 0.5),
            "latency_p95_s": _percentile(latencies, 0.95),
        }
