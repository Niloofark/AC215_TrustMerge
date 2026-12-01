import sys
from dataclasses import replace
from types import ModuleType, SimpleNamespace

import pytest

from trustmerge_api.extract.service import (
    MODEL_OUTPUT_SCHEMA,
    SYSTEM_PROMPT,
    ExtractCallError,
    VertexExtractor,
)


def fake_google(monkeypatch, *, finish="STOP", error=None):
    calls = {}

    class Client:
        def __init__(self, **kwargs):
            calls["client"] = kwargs
            self.models = self
            self.closed = False

        def generate_content(self, **kwargs):
            calls["generate"] = kwargs
            if error:
                raise error
            return SimpleNamespace(
                text='{"items":[]}',
                candidates=[SimpleNamespace(finish_reason=finish)],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=1, candidates_token_count=2, thoughts_token_count=3
                ),
            )

        def close(self):
            calls["closed"] = True

    class Types:
        class HttpOptions:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class ThinkingConfig:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class Content:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class Part:
            @staticmethod
            def from_text(**kwargs):
                return kwargs

        class GenerateContentConfig:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

    google = ModuleType("google")
    genai = ModuleType("google.genai")
    genai.Client = Client
    genai.types = Types
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    return calls


def test_vertex_call_has_the_contract_shape(settings, monkeypatch):
    calls = fake_google(monkeypatch)
    reply = VertexExtractor(settings).generate("secret text")
    assert calls["client"]["vertexai"] is True
    assert calls["client"]["location"] == "global"
    assert calls["client"]["project"] == "trustmerge"
    assert calls["client"]["http_options"].kwargs["timeout"] == 30_000
    assert calls["generate"]["model"] == "gemini-3.8-flash"
    assert calls["generate"]["contents"][0].kwargs["parts"] == [{"text": "secret text"}]
    assert calls["generate"]["contents"][0].kwargs["role"] == "user"
    config = calls["generate"]["config"].kwargs
    assert config["system_instruction"] == SYSTEM_PROMPT
    assert "secret text" not in config["system_instruction"]
    assert config["response_json_schema"] == MODEL_OUTPUT_SCHEMA
    assert "tools" not in config and "temperature" not in config
    assert config["thinking_config"].kwargs["thinking_level"] == "LOW"
    assert reply.input_tokens == 1 and reply.output_tokens == 2 and reply.thought_tokens == 3
    assert calls["closed"] is True


def test_vertex_omits_thinking_when_setting_is_empty(settings, monkeypatch):
    calls = fake_google(monkeypatch)
    VertexExtractor(replace(settings, extract_thinking=None)).generate("secret text")
    assert calls["generate"]["config"].kwargs["thinking_config"] is None


@pytest.mark.parametrize("finish,error", [("MAX_TOKENS", None), ("STOP", RuntimeError("canary"))])
def test_vertex_refuses_non_stop_or_sdk_failure(settings, monkeypatch, finish, error):
    calls = fake_google(monkeypatch, finish=finish, error=error)
    with pytest.raises(ExtractCallError):
        VertexExtractor(settings).generate("secret text")
    assert calls["closed"] is True
