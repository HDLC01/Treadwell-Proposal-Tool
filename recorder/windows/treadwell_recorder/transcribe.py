"""Turning a call's audio into words on this PC: faster-whisper, model "small", int8 on the CPU (proven
on Hanz's PC on 2026-12-01). The model is downloaded once into %LOCALAPPDATA%\\Treadwell Call
Recorder\\models (about 500 MB) and loaded only while a call is turned into words, then let go, so
the recorder sits small in the background.

The contact's name, their company, the salesperson's name and "Treadwell" are passed as hints (the
prompt, and `hotwords` where this faster-whisper has it), so Whisper spells them right.
"""
from __future__ import annotations

import inspect
import logging
import os
import time
from pathlib import Path

from . import payload

log = logging.getLogger("recorder")


class Transcriber:
    def __init__(self, model: str, model_dir: Path) -> None:
        self.model = model
        self.model_dir = Path(model_dir)
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

    def _load(self):
        from faster_whisper import WhisperModel
        self.model_dir.mkdir(parents=True, exist_ok=True)
        kwargs = dict(device="cpu", compute_type="int8", download_root=str(self.model_dir))
        try:
            return WhisperModel(self.model, local_files_only=True, **kwargs)
        except Exception:  # noqa: BLE001 - not downloaded yet: fetch it (needs the internet once)
            log.info("downloading the speech model '%s' (first run, about 500 MB)", self.model)
            return WhisperModel(self.model, **kwargs)

    def ensure_model(self) -> None:
        """Download the model at start-up, so the first call does not wait for it."""
        t0 = time.monotonic()
        model = self._load()
        del model
        log.info("speech model ready (%.0f s)", time.monotonic() - t0)

    def transcribe(self, parts: list[dict], hints: list[str]) -> list[dict]:
        t0 = time.monotonic()
        model = self._load()
        options = dict(language="en", vad_filter=True, beam_size=5, condition_on_previous_text=False,
                       initial_prompt=payload.prompt_from_hints(hints))
        if "hotwords" in inspect.signature(model.transcribe).parameters:
            options["hotwords"] = " ".join(hints)
        out: list[dict] = []
        try:
            for part in parts:
                segments, _info = model.transcribe(part["path"], **options)
                out += payload.offset_segments(part["speaker"], float(part.get("offset_s") or 0.0),
                                               [{"start": s.start, "end": s.end, "text": s.text} for s in segments])
        finally:
            del model
        log.info("made the words for %d file(s) in %.0f s", len(parts), time.monotonic() - t0)
        return out
