"""Live smoke test for the configured LLM provider.

Runs the real generation and evaluation prompts once, using a throwaway item
in memory. Nothing is written to the database.

Usage (from the project root, on the host):

    .venv/bin/python -m scripts.smoke_llm
    .venv/bin/python -m scripts.smoke_llm --model google/gemini-2.5-flash-lite
    .venv/bin/python -m scripts.smoke_llm --no-json-mode --temperature off

Environment variables are read from ``.env`` (if present) and the process
environment. The API key is never printed. Exit code 0 means both calls
succeeded and passed validation.
"""

import argparse
import json
import os
from dataclasses import replace
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

SAMPLE_RESPONSE = (
    "I agree to a certain extent, but I still prefer meeting people in person."
)


def load_dotenv(path: Path) -> None:
    """Fill unset environment variables from a simple .env file."""
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("export ")
        key, separator, value = line.partition("=")
        if not separator:
            continue
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _parse_temperature(raw: str) -> tuple[str, float | None]:
    value = raw.strip().lower()
    if value == "auto":
        return "auto", None
    if value in {"off", "none", "disabled"}:
        return "off", None
    return "fixed", float(value)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the real LLM generation and evaluation prompts once."
    )
    parser.add_argument("--model", help="override LLM_MODEL")
    parser.add_argument("--base-url", help="override LLM_BASE_URL")
    parser.add_argument(
        "--timeout", type=float, help="override LLM_TIMEOUT_SECONDS"
    )
    parser.add_argument(
        "--temperature",
        help="override LLM_TEMPERATURE: auto, off, or a number",
    )
    parser.add_argument(
        "--no-json-mode",
        action="store_true",
        help="do not send response_format (for providers that reject it)",
    )
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")

    # Imported after .env is loaded so app.config sees the final environment.
    from app.config import get_settings
    from app.drill_service import check_generated_drill
    from app.llm.openai_compat import OpenAICompatibleClient
    from app.llm.prompts import (
        EVALUATION_TEMPERATURE,
        GENERATION_TEMPERATURE,
        PROMPT_VERSION_EVALUATION,
        PROMPT_VERSION_GENERATION,
        build_evaluation_prompt,
        build_generation_prompt,
    )
    from app.llm.protocol import LLMConfigError, LLMError
    from app.llm.runner import call_llm_json
    from app.llm.schemas import EvaluationPayload, GeneratedDrillPayload
    from app.models import (
        Drill,
        LearningItem,
        LearningItemType,
        LearningStatus,
        TargetUsageMode,
        utc_now,
    )

    settings = get_settings()

    overrides: dict = {}
    if args.model:
        overrides["llm_model"] = args.model
    if args.base_url:
        overrides["llm_base_url"] = args.base_url
    if args.timeout is not None:
        overrides["llm_timeout_seconds"] = args.timeout
    if args.no_json_mode:
        overrides["llm_json_mode"] = False
    if args.temperature is not None:
        mode, value = _parse_temperature(args.temperature)
        overrides["llm_temperature_mode"] = mode
        overrides["llm_temperature_value"] = value

    if overrides:
        settings = replace(settings, **overrides)

    print("Provider :", settings.llm_base_url or "(not set)")
    print("Model    :", settings.llm_model or "(not set)")
    print("API key  :", "set" if settings.llm_api_key else "not set")
    print(
        "JSON mode:",
        "on" if settings.llm_json_mode else "off",
    )
    if settings.llm_temperature_mode == "auto":
        temperature_label = "per call"
    elif settings.llm_temperature_mode == "off":
        temperature_label = "omitted"
    else:
        temperature_label = str(settings.llm_temperature_value)
    print("Temp     :", temperature_label)
    print()

    if not settings.llm_base_url or not settings.llm_model:
        print(
            "Missing configuration. Set LLM_BASE_URL and LLM_MODEL in .env "
            "(see .env.example)."
        )
        return 2

    item = LearningItem(
        item_type=LearningItemType.expression,
        value="to a certain extent",
        definition_en="partly; in some ways",
        examples_json=json.dumps(["To a certain extent, I agree with you."]),
        tags_json="[]",
        source="smoke-test",
        status=LearningStatus.learning,
        strength=0.2,
        successful_uses=1,
        failed_uses=0,
        next_review_at=utc_now(),
    )
    client = OpenAICompatibleClient(settings)

    system, user = build_generation_prompt(
        item=item,
        exercise_type="answer_with_target",
        target_usage_mode="prompted",
        recent_prompts=[],
    )

    try:
        generation = call_llm_json(
            client=client,
            schema=GeneratedDrillPayload,
            system=system,
            user=user,
            max_attempts=settings.llm_max_attempts,
            backoff_seconds=settings.llm_retry_backoff_seconds,
            temperature=GENERATION_TEMPERATURE,
            prompt_version=PROMPT_VERSION_GENERATION,
            semantic_check=lambda payload: check_generated_drill(payload, item),
        )
    except LLMConfigError as exc:
        print("GENERATION FAILED (configuration):", exc)
        return 1
    except LLMError as exc:
        print("GENERATION FAILED:", exc)
        return 1

    print(
        "GENERATION ok in",
        generation.attempts,
        "attempt(s), served by",
        generation.model,
    )
    print(json.dumps(generation.payload.model_dump(), indent=2))
    print()

    drill = Drill(
        exercise_type=generation.payload.exercise_type,
        prompt_en=generation.payload.prompt_en,
        instructions_en=generation.payload.instructions_en,
        target_usage_mode=TargetUsageMode.prompted,
    )
    system, user = build_evaluation_prompt(
        item=item,
        drill=drill,
        response_text=SAMPLE_RESPONSE,
    )

    try:
        evaluation = call_llm_json(
            client=client,
            schema=EvaluationPayload,
            system=system,
            user=user,
            max_attempts=settings.llm_max_attempts,
            backoff_seconds=settings.llm_retry_backoff_seconds,
            temperature=EVALUATION_TEMPERATURE,
            prompt_version=PROMPT_VERSION_EVALUATION,
        )
    except LLMConfigError as exc:
        print("EVALUATION FAILED (configuration):", exc)
        return 1
    except LLMError as exc:
        print("EVALUATION FAILED:", exc)
        return 1

    print(
        "EVALUATION ok in",
        evaluation.attempts,
        "attempt(s), served by",
        evaluation.model,
    )
    print(
        json.dumps(
            evaluation.payload.model_dump(mode="json"),
            indent=2,
        )
    )
    print()
    print("PASS: both prompts returned valid, schema-conforming JSON.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
