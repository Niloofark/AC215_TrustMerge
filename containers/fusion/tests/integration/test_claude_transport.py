"""The general-LLM comparison (`fusion-run --method jev --llm claude`) against a fake Claude only: no live calls."""

import json
from pathlib import Path

import pytest
from test_jev_fusion import (
    fake_world,  # noqa: F401 (the autouse fixture: no network, a fake Jev key)
    final_test_args,
    gold_args,
    jev_validation_run,
)

from fusion_engine import claude_transport, run_baseline
from fusion_engine.claude_transport import (
    ANTHROPIC_URL,
    ANTHROPIC_VERSION,
    DEFAULT_CLAUDE_MODEL,
    ClaudeTransport,
    read_claude_answers,
)
from fusion_engine.jev_client import JevClient, JevError

KEY = "sk-ant-fake-key-not-secret-0123456789"
QUESTIONS = {
    "name": {"type": "choice", "criteria": {"a": "Acme", "b": "Acme Holdings", "none": "None of these"}},
    "founded": {"type": "noul", "criteria": {"true": "Yes", "false": "No"}},
}


class FakeClaude:
    """Answers like the Messages API: the first option of each choice at 0.9, each noul at 0.8."""

    def __init__(self, model=DEFAULT_CLAUDE_MODEL, text=None, status=200, usage=(1000, 200)):
        self.model, self.text, self.status, self.usage = model, text, status, usage
        self.calls = []

    def __call__(self, url, body, headers, timeout):
        payload = json.loads(body)
        self.calls.append((url, payload, headers))
        if self.status != 200:
            return self.status, {}, json.dumps({"type": "error", "error": {"message": "overloaded"}}).encode()
        questions = json.loads(payload["messages"][0]["content"])["questions"]
        answers = {}
        for name, q in questions.items():
            if q["type"] == "choice":
                keys = list(q["criteria"])
                rest = 0.1 / (len(keys) - 1)
                answers[name] = {
                    "choice": keys[0],
                    "probabilities": {k: 0.9 if i == 0 else rest for i, k in enumerate(keys)},
                }
            else:
                answers[name] = {"noul": 0.8}
        text = self.text if self.text is not None else "```json\n" + json.dumps(answers) + "\n```"
        reply = {
            "model": self.model,
            "content": [{"type": "thinking", "thinking": "..."}, {"type": "text", "text": text}],
            "usage": {"input_tokens": self.usage[0], "output_tokens": self.usage[1]},
            "stop_reason": "end_turn",
        }
        return 200, {}, json.dumps(reply).encode()


def jev_request(model=DEFAULT_CLAUDE_MODEL):
    return {
        "model": model,
        "state": {"task": "t", "records": [{"source": "forbes", "name": "Acme"}]},
        "questions": QUESTIONS,
    }


def ask(fake, request=None):
    body = json.dumps(request or jev_request()).encode()
    return ClaudeTransport(fake)(
        "https://ignored.example/decisions", body, {"Authorization": f"Bearer {KEY}"}, 5.0
    )


# ---- reading Claude's text


def test_usable_answers_are_kept_and_others_become_empty():
    text = json.dumps(
        {
            "name": {"choice": "b", "probabilities": {"a": 0.2, "b": 0.7, "none": 0.1, "zz": 0.5}},
            "founded": {"noul": 0.6},
            "extra": {"noul": 1.0},
        }
    )
    got = read_claude_answers(text, QUESTIONS)
    assert got == {
        "name": {"choice": "b", "probabilities": {"a": 0.2, "b": 0.7, "none": 0.1}},
        "founded": {"noul": 0.6},
    }


@pytest.mark.parametrize(
    "text", ["", "no JSON here", "[1, 2]", '{"name": "Acme"}', '{"name": {"choice": "q"}}']
)
def test_text_without_usable_answers_gives_an_empty_answer_per_question(text):
    assert read_claude_answers(text, QUESTIONS) == {"name": {}, "founded": {}}


@pytest.mark.parametrize(
    "text",
    [
        '{"answers": {"founded": {"noul": 0.9}}}',
        '{"answers": {"founded": {"noul": 0.9}}, "notes": "checked the 2016 records"}',
        'Here is my answer:\n{"founded": {"noul": 0.9}}\nThe founding year matches two sources {mostly}.',
        '{"task": "noted"} then {"founded": {"noul": 0.9}}',
        '```json\n{"founded": {"noul": 0.9}}\n```\nI am fairly sure.',
    ],
    ids=["wrapped", "wrapped-with-notes", "text-around", "two-objects", "fence-and-text"],
)
def test_answers_are_found_in_the_shapes_claude_writes(text):
    assert read_claude_answers(text, QUESTIONS)["founded"] == {"noul": 0.9}


def test_claudes_text_is_kept_with_the_answer_but_not_the_key():
    _, _, raw = ask(FakeClaude(text='Sure. {"founded": {"noul": 0.7}}'))
    reply = json.loads(raw)
    assert reply["text"] == 'Sure. {"founded": {"noul": 0.7}}' and KEY not in raw.decode()


def test_a_fenced_json_answer_is_read():
    assert read_claude_answers('```json\n{"founded": {"noul": 0.9}}\n```', QUESTIONS)["founded"] == {
        "noul": 0.9
    }


# ---- the call


def test_the_call_uses_the_anthropic_api_with_the_key_as_x_api_key_and_no_sampling_settings():
    fake = FakeClaude()
    status, _, _ = ask(fake)
    url, payload, headers = fake.calls[0]
    assert status == 200 and url == ANTHROPIC_URL
    assert headers == {
        "x-api-key": KEY,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    assert payload["model"] == DEFAULT_CLAUDE_MODEL and payload["output_config"] == {"effort": "low"}
    assert not {"temperature", "top_p", "top_k"} & set(payload)  # Sonnet 5.5 refuses them with HTTP 400
    sent = json.loads(payload["messages"][0]["content"])
    assert sent["questions"] == QUESTIONS and sent["records"] == [{"source": "forbes", "name": "Acme"}]
    assert KEY not in json.dumps(payload)


def test_the_reply_has_jevs_shape_and_counts_the_cost(monkeypatch):
    monkeypatch.setenv("TM_LLM_USD_PER_M_IN", "2")
    monkeypatch.setenv("TM_LLM_USD_PER_M_OUT", "10")
    _, _, raw = ask(FakeClaude(usage=(1000, 200)))
    reply = json.loads(raw)
    assert reply["model"] == DEFAULT_CLAUDE_MODEL and reply["usage"]["cost"] == pytest.approx(0.004)
    assert reply["answers"]["name"]["choice"] == "a" and reply["answers"]["founded"] == {"noul": 0.8}


def test_a_dated_model_name_counts_as_the_model_asked_for():
    _, _, raw = ask(FakeClaude(model=DEFAULT_CLAUDE_MODEL + "-20260928"))
    reply = json.loads(raw)
    assert reply["model"] == DEFAULT_CLAUDE_MODEL and reply["served_model"].endswith("20260928")


def test_errors_pass_through_so_the_client_retries_overload(tmp_path):
    fakes = iter([FakeClaude(status=529), FakeClaude()])
    current = {}

    def transport(url, body, headers, timeout):
        current.setdefault("n", 0)
        current["n"] += 1
        return next(fakes)(url, body, headers, timeout)

    client = JevClient(
        tmp_path / "c.jsonl",
        model=DEFAULT_CLAUDE_MODEL,
        expected_model=DEFAULT_CLAUDE_MODEL,
        api_key=KEY,
        transport=ClaudeTransport(transport),
        sleep=lambda s: None,
    )
    answer = client.decide(jev_request())
    assert current["n"] == 2 and answer.answers["founded"] == {"noul": 0.8}
    assert KEY not in (tmp_path / "c.jsonl").read_text()


def test_another_model_answering_is_refused(tmp_path):
    client = JevClient(
        tmp_path / "c.jsonl",
        model=DEFAULT_CLAUDE_MODEL,
        expected_model=DEFAULT_CLAUDE_MODEL,
        api_key=KEY,
        transport=ClaudeTransport(FakeClaude(model="claude-haiku-5-5")),
        sleep=lambda s: None,
    )
    with pytest.raises(JevError, match="expected"):
        client.decide(jev_request())


# ---- fusion-run --llm claude


@pytest.fixture
def anthropic_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.delenv("TM_LLM_MODEL", raising=False)


def llm_args(tmp_path, run_id, *extra):
    args = gold_args(tmp_path, run_id, "--limit", "5", "--llm", "claude", *extra)
    args.remove("--jev-cache")
    args.remove(str(tmp_path / "jev" / "cache.jsonl"))
    return args


def test_an_llm_run_labels_its_values_llm_and_uses_its_own_cache(tmp_path, anthropic_key, monkeypatch):
    monkeypatch.setenv("TM_JEV_CACHE_DIR", str(tmp_path / "jev"))
    fake = FakeClaude()
    out = run_baseline.main(
        llm_args(tmp_path, "20261212-1400_llm-claude_validation_gold"), jev_transport=fake
    )
    info = json.loads((out / "run.json").read_text())
    assert (
        len(fake.calls) == 5
        and info["jev"]["llm"] == "claude"
        and info["jev"]["model"] == DEFAULT_CLAUDE_MODEL
    )
    assert info["description"].startswith("A general LLM (Claude)") and info["threshold"] is None
    decisions = [json.loads(line) for line in (out / "fusion_decisions.jsonl").read_text().splitlines()]
    assert any(d["method"] == "llm:" + DEFAULT_CLAUDE_MODEL for d in decisions)
    assert not any(d["method"].startswith("jev:") for d in decisions)
    cache = tmp_path / "jev" / "llm-claude-v2-cache.jsonl"
    assert cache.is_file() and KEY not in cache.read_text()


def test_without_the_key_an_llm_run_exits_4_and_sends_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    fake = FakeClaude()
    with pytest.raises(SystemExit) as stop:
        run_baseline.cli(llm_args(tmp_path, "20261212-1400_llm"), jev_transport=fake)
    assert stop.value.code == 4 and not fake.calls and "ANTHROPIC_API_KEY" in capsys.readouterr().err
    assert not (tmp_path / "runs" / "20261212-1400_llm").exists()


def test_the_llm_test_split_refuses_jevs_validation_threshold(tmp_path, anthropic_key):
    prior = jev_validation_run(tmp_path, 0.85)
    args = [*final_test_args(tmp_path, prior, "20261212-1500_llm_test"), "--llm", "claude"]
    with pytest.raises(SystemExit, match="same model"):
        run_baseline.main(args, jev_transport=FakeClaude())


@pytest.mark.parametrize("flags", [["--llm", "claude"], ["--jev-raw"]])
def test_the_llm_and_raw_flags_need_method_jev(flags):
    with pytest.raises(SystemExit) as stop:
        run_baseline.parse_args(["--method", "tuned", "--split", "validation", *flags])
    assert stop.value.code == 2


def test_the_module_never_sets_sampling_settings():
    source = Path(claude_transport.__file__).read_text()
    assert '"temperature"' not in source and '"top_p"' not in source
