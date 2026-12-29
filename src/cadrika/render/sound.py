"""The sound of a whole sheet: one track, cut by samples from one clock.

It is made apart from the picture. The edges come from the frames of the whole sheet, so no
rounding of one clip reaches the next, and another look of the picture leaves it alone.
"""

import json
import tempfile
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.ffmpeg.run import SILENT, Monitor, ffmpeg, ffprobe
from cadrika.platform import paths
from cadrika.render.segments import Segment

# Where the sound really jumps from one place to another, both sides go down to nothing.
FADE = 8 * time.SAMPLE_RATE // 1000

LOUDNESS, PEAK = -14.0, -1.5
# What the finished file may differ by. A peak grows a little in AAC.
LOUDNESS_SLACK, PEAK_LIMIT = 0.5, -1.0
# Quieter than this is silence: there is nothing to bring to a level.
NOTHING = -60.0

# A second this loud must not come out quieter by so much: the chain takes away noise, a few dB.
HEARD, LOST = -40.0, 20.0

# afftdn gives its sound 25 ms late and says nothing.
LATE = 1200
# The rate is held on both sides: loudnorm works at 192 kHz, and with it in the same graph
# ffmpeg moves everything there without a word. Numbers of samples then mean a quarter of it.
RATE = f"aformat=sample_rates={time.SAMPLE_RATE}"
CLEAN = (
    f"{RATE},highpass=f=75,afftdn=nr=8:nf=-45:tn=1,atrim=start_sample={LATE},asetpts=N/SR/TB,"
    "acompressor=threshold=0.1:ratio=2.5:attack=15:release=250:makeup=1.5,"
    f"{RATE}"
)


@dataclass(frozen=True)
class Piece:
    """Samples `first` to `first + length` of a WAV file, or silence."""

    audio: Path | None
    first: int
    length: int


def pieces(planned: list[Segment]) -> list[Piece]:
    return [
        Piece(item.source.audio, time.ticks_to_sample(item.clip.src_in), item.samples)
        for item in planned
    ]


class _Reader:
    def __init__(self, path: Path) -> None:
        self._file = wave.open(str(path), "rb")  # noqa: SIM115 - closed by `close`
        self._channels = self._file.getnchannels()
        if (self._file.getsampwidth(), self._file.getframerate()) != (2, time.SAMPLE_RATE):
            raise CadrikaError("bad_sound", f"{path.name} is not 16 bit at 48 kHz")

    def close(self) -> None:
        self._file.close()

    def read(self, first: int, length: int) -> np.ndarray:
        """Two channels; silence where the sound has ended."""
        whole = np.zeros((length, 2), dtype="<i2")
        there = min(length, self._file.getnframes() - first)
        if there > 0:
            self._file.setpos(first)
            data = np.frombuffer(self._file.readframes(there), dtype="<i2")
            # One channel is heard from both sides, as every player does it.
            whole[:there] = data.reshape(-1, self._channels)
        return whole


def _joined(left: Piece, right: Piece) -> bool:
    return left.audio == right.audio and left.first + left.length == right.first


def assemble(parts: list[Piece], target: Path) -> None:
    """The pieces one after another. Where a clip was only divided, not a sample changes."""
    ramp = np.arange(FADE, dtype=np.float32)[:, None] / FADE
    readers = {path: _Reader(path) for path in {part.audio for part in parts} if path}
    try:
        with wave.open(str(target), "wb") as made:
            made.setnchannels(2)
            made.setsampwidth(2)
            made.setframerate(time.SAMPLE_RATE)
            for number, part in enumerate(parts):
                if part.audio is None:
                    made.writeframesraw(bytes(4 * part.length))
                    continue
                sound = readers[part.audio].read(part.first, part.length)
                size = min(FADE, part.length // 2)
                if number and not _joined(parts[number - 1], part):
                    sound[:size] = sound[:size] * ramp[:size] * (FADE / max(size, 1))
                if number + 1 < len(parts) and not _joined(part, parts[number + 1]):
                    down = ramp[:size][::-1] * (FADE / max(size, 1))
                    sound[part.length - size :] = sound[part.length - size :] * down
                made.writeframesraw(sound.tobytes())
    finally:
        for reader in readers.values():
            reader.close()


@contextmanager
def workspace() -> Iterator[Path]:
    """A place for hours of plain sound, on the disk of the cache and not in memory."""
    folder = paths.cache_dir() / "work"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        yield Path(temporary)


def _stats(name: str) -> str:
    return f"I={LOUDNESS:g}:TP={PEAK:g}:LRA=11:print_format=json:stats_file={name}"


def _read(file: Path) -> dict:
    return {
        name: value if name == "normalization_type" else float(value)
        for name, value in json.loads(file.read_text(encoding="utf-8")).items()
    }


def measure(path: Path, monitor: Monitor = SILENT) -> dict:
    """What a listener gets: one channel counts as heard from both sides."""
    with workspace() as folder:
        # A name without a path: a colon of a Windows drive would end the option.
        ffmpeg(
            [
                *("-i", path.resolve(), "-map", "0:a:0"),
                *("-af", f"loudnorm=dual_mono=true:{_stats('found')}", "-f", "null", "-"),
            ],
            counts="out_time_us",
            monitor=monitor,
            folder=folder,
        )
        found = _read(folder / "found")
    return {"loudness": found["input_i"], "peak": found["input_tp"]}


def master(raw: Path, target: Path, samples: int, monitor: Monitor = SILENT) -> dict:
    """Cleaned, evened out and brought to the level of the platforms, over the whole film."""
    folder = target.parent
    whole = f"apad=whole_len={samples},atrim=end_sample={samples}"
    ffmpeg(
        [
            *("-i", raw, "-filter_complex"),
            f"[0:a]{CLEAN},{whole},asplit[a][b];[b]loudnorm={_stats('first')}[c]",
            *("-map", "[a]", "-c:a", "pcm_f32le", "-rf64", "auto", folder / "clean.wav"),
            *("-map", "[c]", "-f", "null", "-"),
        ],
        counts="out_time_us",
        monitor=monitor,
        folder=folder,
    )
    _require_length(folder / "clean.wav", samples)
    first = _read(folder / "first")
    if first["input_i"] < NOTHING:
        level = "anull"
    else:
        measured = ":".join(
            f"measured_{name}={first[f'input_{key}']}"
            for name, key in (("I", "i"), ("TP", "tp"), ("LRA", "lra"), ("thresh", "thresh"))
        )
        level = (
            f"loudnorm={_stats('second')}:linear=true:{measured}:offset={first['target_offset']}"
        )
    ffmpeg(
        [
            *("-i", folder / "clean.wav", "-af", f"{level},aresample={time.SAMPLE_RATE}"),
            *("-c:a", "pcm_s16le", "-rf64", "auto", target),
        ],
        counts="out_time_us",
        monitor=monitor,
        folder=folder,
    )
    (folder / "clean.wav").unlink()
    _require_length(target, samples)
    _require_whole(raw, target)
    mode = "none" if level == "anull" else _read(folder / "second")["normalization_type"]
    return {"before": first["input_i"], "mode": mode}


def _require_length(path: Path, samples: int) -> None:
    stream = ffprobe(["-show_entries", "stream=duration_ts,sample_rate", path])["streams"][0]
    found = int(stream["duration_ts"]), int(stream["sample_rate"])
    if found != (samples, time.SAMPLE_RATE):
        raise CadrikaError(
            "bad_sound", f"{path.name} has {found[0]} samples at {found[1]} Hz, not {samples}"
        )


def _seconds(path: Path) -> np.ndarray:
    """The level of every second, dB of full scale."""
    found = []
    with wave.open(str(path), "rb") as file:
        while data := file.readframes(time.SAMPLE_RATE):
            samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
            found.append(np.sqrt(np.mean(samples**2)))
    return 20 * np.log10(np.array(found) + 1e-9)


def _require_whole(raw: Path, made: Path) -> None:
    """Loudness is measured without the silence, so a film that falls silent halfway passes.
    Here every second that was heard must be heard still."""
    before, after = _seconds(raw), _seconds(made)
    lost = np.flatnonzero((before > HEARD) & (after < before - LOST))
    if len(lost):
        place = time.format_clock(int(lost[0]) * time.TICKS)
        raise CadrikaError("sound_lost", f"{len(lost)} s of the sound are gone, from {place} on")


def require_level(path: Path, monitor: Monitor = SILENT) -> dict:
    """The file itself is measured: loudnorm changes its way of working without a word."""
    found = measure(path, monitor)
    silent = found["loudness"] < NOTHING
    off = abs(found["loudness"] - LOUDNESS) > LOUDNESS_SLACK or found["peak"] > PEAK_LIMIT
    if off and not silent:
        raise CadrikaError(
            "wrong_level",
            f"the film is at {found['loudness']} LUFS with peaks of {found['peak']} dBTP, "
            f"not at {LOUDNESS:g} and under {PEAK_LIMIT:g}",
            details=[found],
        )
    return found
