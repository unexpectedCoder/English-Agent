"""A scripted fake speech provider so tests never touch the network."""

AUDIO = b"ID3fake-mp3-audio"


class FakeSpeechSynthesizer:
    """Records calls and returns fixed audio, or raises a set error."""

    def __init__(self, audio: bytes = AUDIO) -> None:
        self.audio = audio
        self.calls: list[dict] = []
        self.error: Exception | None = None

    def synthesize(self, *, text: str) -> bytes:
        self.calls.append({"text": text})
        if self.error is not None:
            raise self.error
        return self.audio
