"""Speech to text on this service's own machine: session audio is never sent to anyone else.

TRANSCRIBER=local uses faster-whisper (the model named in WHISPER_MODEL is downloaded once, into the `models` volume).
TRANSCRIBER=fake returns fixed lines for tests. TRANSCRIBER=off hides the note-taker."""
from __future__ import annotations

import functools
import os
import threading
from pathlib import Path
from typing import Any

SPEAKERS = ("therapist", "client")  # the recorder puts the therapist in the left channel and the client in the right
_one_at_a_time = threading.Lock()  # one transcription fills the CPU; several at once would only slow each other down

FAKE = [{"t": 2, "who": "therapist", "text": "How has the week been?"},
        {"t": 6, "who": "client", "text": "I still lie awake, but writing my worries down in the evening helped a little."},
        {"t": 14, "who": "therapist", "text": "Shall we keep the evening writing going, ten minutes before bed?"},
        {"t": 19, "who": "client", "text": "Yes, I can do that on weekdays."}]


def mode() -> str:
    return os.getenv("TRANSCRIBER", "local")


def assert_safe_config() -> None:
    """The fixed lines must never be filed as if a real client had said them."""
    if mode() == "fake" and os.getenv("DEMO_MODE", "0") != "1" and os.getenv("APP_ENV", "development") == "production":
        raise RuntimeError("TRANSCRIBER=fake is not allowed when APP_ENV=production and DEMO_MODE=0")


def available() -> bool:
    return mode() in ("local", "fake")


@functools.lru_cache(maxsize=1)
def _model() -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(os.getenv("WHISPER_MODEL", "small"), device="cpu", compute_type="int8",
                        cpu_threads=int(os.getenv("WHISPER_THREADS", "4")), download_root=os.getenv("WHISPER_DIR", "/data/models"))


def transcribe(files: list[Path]) -> list[dict[str, Any]]:
    """[{t: seconds from the start, who, text}] in the order things were said. Raises if a file cannot be read."""
    if mode() == "fake":
        return [dict(line) for line in FAKE]
    from faster_whisper.audio import decode_audio

    lines: list[dict[str, Any]] = []
    offset = 0.0
    with _one_at_a_time:
        for path in files:
            channels = decode_audio(str(path), split_stereo=True)
            part: list[dict[str, Any]] = []
            for who, audio in zip(SPEAKERS, channels):
                # silence is skipped, so two channels cost about as much as one
                segments, _ = _model().transcribe(audio, vad_filter=True, beam_size=1, condition_on_previous_text=False)
                part += [{"t": round(offset + s.start, 1), "who": who, "text": s.text.strip()} for s in segments if s.text.strip()]
            lines += sorted(part, key=lambda line: line["t"])
            offset += len(channels[0]) / 16000
    return lines
