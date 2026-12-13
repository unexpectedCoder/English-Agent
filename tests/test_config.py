"""Environment-driven configuration parsing."""

import pytest

from app.config import get_settings

LLM_ENV_VARS = (
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODEL",
    "LLM_TIMEOUT_SECONDS",
    "LLM_MAX_ATTEMPTS",
    "LLM_RETRY_BACKOFF_SECONDS",
    "LLM_JSON_MODE",
    "LLM_TEMPERATURE",
    "DRILL_TTL_HOURS",
    "DRILL_MIN_RESPONSE_WORDS",
    "TRANSCRIBE_MODEL",
    "TRANSCRIBE_BASE_URL",
    "TRANSCRIBE_TIMEOUT_SECONDS",
)


@pytest.fixture(autouse=True)
def clean_llm_environment(monkeypatch):
    for name in LLM_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults_enable_json_mode_and_per_call_temperature():
    settings = get_settings()

    assert settings.llm_json_mode is True
    assert settings.llm_temperature_mode == "auto"
    assert settings.llm_temperature_value is None


@pytest.mark.parametrize("value", ["false", "0", "no", "off"])
def test_json_mode_can_be_disabled(monkeypatch, value):
    monkeypatch.setenv("LLM_JSON_MODE", value)

    assert get_settings().llm_json_mode is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "on"])
def test_json_mode_can_be_enabled(monkeypatch, value):
    monkeypatch.setenv("LLM_JSON_MODE", value)

    assert get_settings().llm_json_mode is True


def test_temperature_can_be_omitted(monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE", "off")
    settings = get_settings()

    assert settings.llm_temperature_mode == "off"
    assert settings.llm_temperature_value is None


def test_temperature_can_be_pinned(monkeypatch):
    monkeypatch.setenv("LLM_TEMPERATURE", "0.3")
    settings = get_settings()

    assert settings.llm_temperature_mode == "fixed"
    assert settings.llm_temperature_value == pytest.approx(0.3)


def test_invalid_json_mode_fails_fast(monkeypatch):
    monkeypatch.setenv("LLM_JSON_MODE", "maybe")

    with pytest.raises(ValueError):
        get_settings()


def test_voice_input_is_disabled_by_default():
    settings = get_settings()

    assert settings.transcribe_model == ""
    assert settings.transcribe_base_url == ""
    assert settings.transcribe_timeout_seconds is None


def test_transcribe_settings_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("TRANSCRIBE_MODEL", "whisper-1")
    monkeypatch.setenv("TRANSCRIBE_BASE_URL", "http://local/v1")
    monkeypatch.setenv("TRANSCRIBE_TIMEOUT_SECONDS", "12.5")

    settings = get_settings()

    assert settings.transcribe_model == "whisper-1"
    assert settings.transcribe_base_url == "http://local/v1"
    assert settings.transcribe_timeout_seconds == pytest.approx(12.5)


def test_blank_transcribe_timeout_stays_none(monkeypatch):
    monkeypatch.setenv("TRANSCRIBE_TIMEOUT_SECONDS", "  ")

    assert get_settings().transcribe_timeout_seconds is None
