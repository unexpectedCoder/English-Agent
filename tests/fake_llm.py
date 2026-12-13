"""A scripted fake provider so tests never touch the network."""

from app.llm.protocol import LLMCompletion


class FakeLLMClient:
    """Returns queued responses, or raises queued exceptions, in order."""

    def __init__(self, responses: list | None = None) -> None:
        self.responses: list = list(responses or [])
        self.calls: list[dict] = []

    def push(self, response) -> None:
        self.responses.append(response)

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float | None = None,
    ) -> LLMCompletion:
        self.calls.append(
            {"system": system, "user": user, "temperature": temperature}
        )
        if not self.responses:
            raise AssertionError(
                "FakeLLMClient received an unexpected LLM request: "
                f"{user[:200]}"
            )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, LLMCompletion):
            return item
        return LLMCompletion(text=item, model="fake-model", duration_ms=1)
