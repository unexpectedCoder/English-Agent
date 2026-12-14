"""Application settings read from environment variables.

Deliberately small: a frozen dataclass populated with ``os.getenv`` avoids
adding a settings dependency for a few scalar values. Both the LLM provider
and the drill policy are configurable so the app can run against any
OpenAI-compatible endpoint without code changes.
"""

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    """Runtime configuration derived from the process environment."""

    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_timeout_seconds: float
    llm_max_attempts: int
    llm_retry_backoff_seconds: float

    # Provider compatibility switches. Some models reject ``response_format``
    # or ``temperature``; both can be disabled or pinned without code changes.
    llm_json_mode: bool
    llm_temperature_mode: str  # "auto" | "off" | "fixed"
    llm_temperature_value: float | None

    drill_ttl_hours: int
    drill_min_response_words: int

    # Voice input is opt-in: when ``transcribe_model`` is empty the
    # transcription endpoint reports that voice is not configured. The other
    # two values fall back to the LLM provider so a single OpenAI-compatible
    # endpoint can serve both text and audio by default.
    transcribe_model: str = ""
    transcribe_base_url: str = ""
    transcribe_timeout_seconds: float | None = None

    # Speech output mirrors voice input. When ``tts_model`` is empty the
    # speech endpoint reports that it is not configured and the learner UI
    # falls back to the browser's built-in voice, so nothing breaks.
    tts_model: str = ""
    tts_base_url: str = ""
    tts_timeout_seconds: float | None = None
    tts_voice: str = "alloy"
    # Playback speed applied by the learner UI to server audio and to the
    # browser voice. ``None`` means normal speed (1.0).
    tts_speed: float | None = 0.85


_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def _env_bool(name: str, default: bool) -> bool:
    """Read a boolean variable; blank or unset gives ``default``."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ValueError(
        f"{name} must be a boolean (true/false), got {raw!r}"
    )


def _parse_temperature(raw: str | None) -> tuple[str, float | None]:
    """Map ``LLM_TEMPERATURE`` to a mode and an optional fixed value."""
    if raw is None or not raw.strip():
        return "auto", None
    value = raw.strip().lower()
    if value == "auto":
        return "auto", None
    if value in {"off", "none", "disabled"}:
        return "off", None
    return "fixed", float(value)


def _env_int(name: str, default: int) -> int:
    """Read an integer variable, falling back to ``default`` when unset."""
    return int(os.getenv(name, str(default)))


def _env_float(name: str, default: float) -> float:
    """Read a float variable, falling back to ``default`` when unset."""
    return float(os.getenv(name, str(default)))


def _env_optional_float(
    name: str,
    default: float | None = None,
) -> float | None:
    """Read a float that is ``None`` when unset/blank.

    ``default`` applies only when the variable is unset; an explicitly blank
    value still means ``None`` (used to omit a provider parameter).
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    if not raw.strip():
        return None
    return float(raw)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, cached after the first call."""
    temperature_mode, temperature_value = _parse_temperature(
        os.getenv("LLM_TEMPERATURE")
    )
    return Settings(
        llm_base_url=os.getenv("LLM_BASE_URL", "").strip(),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        llm_timeout_seconds=_env_float("LLM_TIMEOUT_SECONDS", 60.0),
        llm_max_attempts=max(1, _env_int("LLM_MAX_ATTEMPTS", 3)),
        llm_retry_backoff_seconds=max(
            0.0, _env_float("LLM_RETRY_BACKOFF_SECONDS", 0.5)
        ),
        llm_json_mode=_env_bool("LLM_JSON_MODE", True),
        llm_temperature_mode=temperature_mode,
        llm_temperature_value=temperature_value,
        drill_ttl_hours=max(1, _env_int("DRILL_TTL_HOURS", 48)),
        drill_min_response_words=max(
            1, _env_int("DRILL_MIN_RESPONSE_WORDS", 4)
        ),
        transcribe_model=os.getenv("TRANSCRIBE_MODEL", "").strip(),
        transcribe_base_url=os.getenv("TRANSCRIBE_BASE_URL", "").strip(),
        transcribe_timeout_seconds=_env_optional_float(
            "TRANSCRIBE_TIMEOUT_SECONDS"
        ),
        tts_model=os.getenv("TTS_MODEL", "").strip(),
        tts_base_url=os.getenv("TTS_BASE_URL", "").strip(),
        tts_timeout_seconds=_env_optional_float("TTS_TIMEOUT_SECONDS"),
        tts_voice=os.getenv("TTS_VOICE", "alloy").strip() or "alloy",
        tts_speed=_clamp_speed(_env_optional_float("TTS_SPEED", 0.85)),
    )


def _clamp_speed(value: float | None) -> float | None:
    """Clamp playback speed to the 0.25-4.0 range providers accept."""
    if value is None:
        return None
    return min(4.0, max(0.25, value))
