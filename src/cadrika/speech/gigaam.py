"""The recogniser itself: GigaAM v4 with punctuation, over the pieces Silero finds speech in."""

import os
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

RATE = 16_000
ENGINE = "gigaam-v4-e2e, onnx-asr 0.13.0"


@dataclass(frozen=True)
class Heard:
    """One piece of speech. Everything is in samples of the recording at 16 kHz."""

    start: int
    end: int
    tokens: list[tuple[str, int, int]]


def recognise(voice: Path, model: Path) -> Iterator[Heard]:
    """Piece by piece, so that whoever asks can stop after any of them."""
    # Heavy to import, and no other command needs them.
    import numpy as np
    import onnx_asr
    import onnxruntime

    options = onnxruntime.SessionOptions()
    # Left alone it takes every core, and the machine is not only ours.
    options.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    options.inter_op_num_threads = 1
    # Threads that wait by spinning take as many cores again, and it is no faster.
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.log_severity_level = 3
    vad = onnx_asr.load_vad("silero", model / "vad", sess_options=options)
    asr = onnx_asr.load_model(
        "gigaam-v4-e2e-rnnt",
        model / "asr",
        sess_options=options,
        # The other way is numpy, whose own threads take every core and answer to no option.
        preprocessor_config={"sess_options": options, "use_numpy_preprocessors": False},
    )
    with wave.open(str(voice), "rb") as sound:
        samples = np.frombuffer(sound.readframes(sound.getnframes()), dtype="<i2")
    waveform = samples.astype(np.float32) / 32768
    for piece in (
        asr.with_vad(vad).with_timestamps().recognize(waveform, sample_rate=RATE, batch_size=1)
    ):
        start = round(piece.start * RATE)
        times = zip(
            piece.tokens or [], piece.timestamps or [], piece.end_timestamps or [], strict=True
        )
        yield Heard(
            start,
            round(piece.end * RATE),
            [(text, start + round(a * RATE), start + round(b * RATE)) for text, a, b in times],
        )
