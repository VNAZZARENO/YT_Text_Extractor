"""Speech-to-text fallback with faster-whisper, for videos that ship no subtitles."""

import subprocess
from pathlib import Path

import numpy as np

DEFAULT_MODEL = "small"
SAMPLE_RATE = 16000


def decode_audio(audio: Path) -> np.ndarray:
    """Decode to 16 kHz mono float32 with ffmpeg (faster-whisper's PyAV path breaks on av>=19)."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
        check=True, capture_output=True, stdin=subprocess.DEVNULL,
    )
    return np.frombuffer(out.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_audio(
    audio: Path,
    model_size: str = DEFAULT_MODEL,
    lang: str | None = None,
) -> tuple[str, list[tuple[float, str]]]:
    """Transcribe an audio file on CPU. Returns (detected language, [(start_seconds, text)])."""
    # Imported lazily: loading ctranslate2 is slow and only needed on this path
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    segments, info = model.transcribe(decode_audio(audio), language=lang, vad_filter=True, beam_size=5)
    cues = [(seg.start, seg.text.strip()) for seg in segments if seg.text.strip()]
    return info.language, cues
