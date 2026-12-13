"""A scripted fake speech-to-text provider so tests never touch the network.

Only metadata about each call is recorded. The audio bytes themselves are not
retained, mirroring the production rule that recordings are never persisted.
"""

class FakeTranscriber:
    """Returns a fixed transcript, or raises a queued error."""

    def __init__(
        self,
        transcript: str = "I think working from home has clear benefits.",
        error: Exception | None = None,
    ) -> None:
        self.transcript = transcript
        self.error = error
        self.calls: list[dict] = []

    def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
    ) -> str:
        self.calls.append(
            {
                "audio_size": len(audio),
                "filename": filename,
                "content_type": content_type,
            }
        )
        if self.error is not None:
            raise self.error
        return self.transcript
