"""OpenAI-compatible client behaviour, exercised with a mock transport."""

import json

import httpx
import pytest

from app.config import Settings
from app.llm.openai_compat import OpenAICompatibleClient
from app.llm.protocol import (
    LLMConfigError,
    LLMOutputError,
    LLMTransportError,
)


def make_settings(
    *,
    base_url: str = "http://fake.local/v1",
    api_key: str = "key",
    json_mode: bool = True,
    temperature_mode: str = "auto",
    temperature_value: float | None = None,
):
    return Settings(
        llm_base_url=base_url,
        llm_api_key=api_key,
        llm_model="fake-model",
        llm_timeout_seconds=5.0,
        llm_max_attempts=3,
        llm_retry_backoff_seconds=0.0,
        llm_json_mode=json_mode,
        llm_temperature_mode=temperature_mode,
        llm_temperature_value=temperature_value,
        drill_ttl_hours=48,
        drill_min_response_words=4,
    )


def make_client(handler, **settings_kwargs):
    transport = httpx.MockTransport(handler)
    return OpenAICompatibleClient(
        make_settings(**settings_kwargs),
        http_client=httpx.Client(transport=transport),
    )


def test_sends_expected_request_and_returns_text():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "served-model",
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"total_tokens": 12},
            },
        )

    client = make_client(handler)
    completion = client.complete_json(
        system="system", user="user", temperature=0.2
    )

    assert completion.text == '{"ok": true}'
    assert completion.model == "served-model"
    assert captured["url"].endswith("/chat/completions")
    assert captured["headers"]["authorization"] == "Bearer key"
    assert captured["body"]["response_format"] == {"type": "json_object"}
    assert captured["body"]["temperature"] == 0.2
    assert captured["body"]["messages"][0]["role"] == "system"


def test_missing_config_fails_before_network():
    client = make_client(lambda request: httpx.Response(500), base_url="")
    with pytest.raises(LLMConfigError):
        client.complete_json(system="s", user="u")


def test_retryable_status_raises_transport_error():
    client = make_client(lambda request: httpx.Response(503, text="down"))
    with pytest.raises(LLMTransportError):
        client.complete_json(system="s", user="u")


def test_auth_error_raises_config_error():
    client = make_client(lambda request: httpx.Response(401, text="bad key"))
    with pytest.raises(LLMConfigError):
        client.complete_json(system="s", user="u")


def test_unexpected_envelope_raises_output_error():
    client = make_client(
        lambda request: httpx.Response(200, text="<html>oops</html>")
    )
    with pytest.raises(LLMOutputError):
        client.complete_json(system="s", user="u")


def test_empty_completion_raises_output_error():
    client = make_client(
        lambda request: httpx.Response(
            200, json={"choices": [{"message": {"content": "   "}}]}
        )
    )
    with pytest.raises(LLMOutputError):
        client.complete_json(system="s", user="u")


def test_no_api_key_omits_authorization_header():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = dict(request.headers)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{}"}}]},
        )

    client = make_client(handler, api_key="")
    client.complete_json(system="s", user="u")

    assert "authorization" not in captured["headers"]


def capture_request(**settings_kwargs):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "{}"}}]},
        )

    return make_client(handler, **settings_kwargs), captured


def test_json_mode_can_be_disabled():
    client, captured = capture_request(json_mode=False)
    client.complete_json(system="s", user="u")

    assert "response_format" not in captured["body"]


def test_temperature_can_be_omitted():
    client, captured = capture_request(temperature_mode="off")
    client.complete_json(system="s", user="u", temperature=0.7)

    assert "temperature" not in captured["body"]


def test_fixed_temperature_overrides_per_call_value():
    client, captured = capture_request(
        temperature_mode="fixed", temperature_value=0.3
    )
    client.complete_json(system="s", user="u", temperature=0.9)

    assert captured["body"]["temperature"] == 0.3
