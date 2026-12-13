"""A general LLM (Claude) answering Jev's questions, for the MS5 comparison of Jev with a general LLM.

ClaudeTransport has the Jev client's transport signature (jev_client.Transport). It turns one Jev request (the task,
the source records and the questions) into one Claude Messages API call, reads Claude's JSON answer, and returns a
reply in Jev's shape. So the questions, the cache, the retries, the spend cap and the reading of the answers are the
same code as for Jev; only the model changes.

The difference to keep in mind: Jev returns probabilities from its own model. Claude writes its probabilities as
numbers in its answer (verbalized confidence), which is known to be less well calibrated.

The API key is the one the Jev client sends as a bearer token (run_baseline passes ANTHROPIC_API_KEY to the client),
so the client's checks and scrubbing cover it. Never logged, never cached.
"""

from __future__ import annotations

import json
import os
from typing import Any

from .jev_client import Transport, urllib_transport

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_CLAUDE_MODEL = "claude-sonnet-5-5"
# Sonnet 5.5 refuses temperature, top_p and top_k (HTTP 400); the effort level is how to keep answers short and cheap
EFFORT = "low"
MAX_TOKENS = 4096
TEXT_KEPT = 20_000  # characters of Claude's text kept with each answer in the cache
# Part of the default cache file name: answers read with an earlier version of the prompt or reader are not reused
CACHE_VERSION = "v2"
# US$ per million tokens, only to count spending against --jev-max-usd. Set TM_LLM_USD_PER_M_IN and
# TM_LLM_USD_PER_M_OUT to the current list price of the model; these defaults are on the high side on purpose.
USD_PER_M_IN = 3.0
USD_PER_M_OUT = 15.0

SYSTEM = """You resolve conflicting company data. You get a JSON object with a "task", the source "records" and
"questions". Answer every question, using only the records and what you know, as the task says.

- A question of type "choice" lists options under "criteria" (keys such as "a", "b", ... and "none"). Give a
  probability for every key, from 0 to 1, summing to 1, and set "choice" to the most probable key.
- A question of type "noul" asks whether one statement is true. Give "noul": the probability, from 0 to 1, that it is
  true.

Reply with one JSON object and nothing else (no text before or after it, no wrapper key), with one entry per
question name, for example:
{"name": {"choice": "a", "probabilities": {"a": 0.8, "b": 0.15, "none": 0.05}}, "founded": {"noul": 0.9}}"""


def _price(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        return default
    return value if value >= 0 else default


def _json_objects(text: str) -> list[dict[str, Any]]:
    """Every JSON object in Claude's text, in order: inside a code fence or not, with text around it."""
    decoder = json.JSONDecoder()
    found, i = [], text.find("{")
    while i >= 0:
        try:
            value, end = decoder.raw_decode(text, i)
        except ValueError:
            i = text.find("{", i + 1)
            continue
        if isinstance(value, dict):
            found.append(value)
        i = text.find("{", end)
    return found


def _answer_object(text: str, names: set[str]) -> dict[str, Any]:
    """The object that answers the questions: the first one with a question name as a key, also when it is wrapped
    in another key such as "answers". {} if there is none."""
    for value in _json_objects(text):
        if names & set(value):
            return value
        for inner in value.values():
            if isinstance(inner, dict) and names & set(inner):
                return inner
    return {}


def read_claude_answers(text: str, questions: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """One entry per asked question. An answer that is missing or not usable becomes {}, which the Jev reader treats
    as no usable answer (the tuned rules' value, confidence 0). Never a key that was not asked."""
    parsed = _answer_object(text, set(questions))
    answers: dict[str, dict[str, Any]] = {}
    for name, question in questions.items():
        given = parsed.get(name)
        given = given if isinstance(given, dict) else {}
        if question.get("type") == "noul":
            answers[name] = {"noul": given["noul"]} if "noul" in given else {}
            continue
        keys = set(question.get("criteria") or {})
        probs = given.get("probabilities")
        probs = {k: v for k, v in probs.items() if k in keys} if isinstance(probs, dict) else {}
        choice = given.get("choice")
        answers[name] = {"choice": choice, "probabilities": probs} if choice in keys or probs else {}
    return answers


class ClaudeTransport:
    """Wraps an HTTP transport: Jev request in, Claude call out, Jev-shaped reply back."""

    def __init__(
        self,
        transport: Transport | None = None,
        *,
        url: str = ANTHROPIC_URL,
        effort: str = EFFORT,
        max_tokens: int = MAX_TOKENS,
    ) -> None:
        self._transport = transport or urllib_transport
        self.url = url
        self.effort = effort
        self.max_tokens = max_tokens
        self.usd_in = _price("TM_LLM_USD_PER_M_IN", USD_PER_M_IN)
        self.usd_out = _price("TM_LLM_USD_PER_M_OUT", USD_PER_M_OUT)

    def payload(self, request: dict[str, Any]) -> dict[str, Any]:
        content = json.dumps(
            {**request["state"], "questions": request["questions"]}, ensure_ascii=False, sort_keys=True
        )
        return {
            "model": request["model"],
            "max_tokens": self.max_tokens,
            "system": SYSTEM,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": self.effort},
        }

    def __call__(
        self, url: str, body: bytes, headers: dict[str, str], timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        request = json.loads(body)
        auth = headers.get("Authorization", "")
        key = auth.removeprefix("Bearer ").strip()
        call_headers = {
            "x-api-key": key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        data = json.dumps(self.payload(request), ensure_ascii=False).encode("utf-8")
        status, reply_headers, raw = self._transport(self.url, data, call_headers, timeout)
        if status != 200:
            return status, reply_headers, raw  # the client retries 429 and 5xx and reports the error message
        try:
            reply = json.loads(raw)
            blocks = reply.get("content") or []
            usage = reply.get("usage") or {}
            text = "".join(
                b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
            )
            tokens_in = int(usage.get("input_tokens") or 0)
            tokens_out = int(usage.get("output_tokens") or 0)
        except (ValueError, AttributeError, TypeError):  # not retried: a retry would be paid again
            return (
                400,
                reply_headers,
                json.dumps({"error": {"message": "Claude sent a reply we cannot read"}}).encode(),
            )
        cost = tokens_in / 1e6 * self.usd_in + tokens_out / 1e6 * self.usd_out
        served = str(reply.get("model") or "")
        out = {
            # a dated name of the model asked for counts as that model; anything else is refused by the client
            "model": request["model"] if served.startswith(request["model"]) else served,
            "served_model": served,
            "answers": read_claude_answers(text, request["questions"]),
            "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out, "cost": round(cost, 6)},
            "stop_reason": reply.get("stop_reason"),
            # Claude's own words, so an answer that could not be read can be checked
            "text": text[:TEXT_KEPT],
        }
        return 200, reply_headers, json.dumps(out, ensure_ascii=False).encode("utf-8")
