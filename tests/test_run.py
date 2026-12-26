"""ffmpeg hangs, reads broken files and still exits with 0. Each of these happened for real."""

import time

import pytest
import video_lab

from cadrika.core.errors import CadrikaError
from cadrika.ffmpeg.run import Monitor, ffmpeg
from cadrika.ffmpeg.streams import inspect, require_equal, verify
from cadrika.platform import process

# Mono at 192k with the coder ffmpeg 9.1 takes by itself: it never returns.
HANGING_SOUND = [
    *("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8,adelay=2500:all=1"),
    *("-c:a", "aac", "-b:a", "192k"),
]
PICTURE = ["-f", "lavfi", "-i", "color=black:s=128x32:r=30:d=8"]


@pytest.mark.parametrize(
    ("arguments", "counts"),
    [
        (HANGING_SOUND, "out_time_us"),
        ([*PICTURE, *HANGING_SOUND, "-c:v", "libx264", "-preset", "ultrafast"], "frame"),
    ],
    ids=["sound", "sound beside a picture"],
)
def test_a_real_hang_is_noticed_and_killed(tmp_path, monkeypatch, arguments, counts):
    children = []

    class Recorded(process.Child):
        def __init__(self, *args):
            super().__init__(*args)
            children.append(self)

    monkeypatch.setattr(process, "Child", Recorded)
    began = time.monotonic()
    with pytest.raises(CadrikaError) as caught:
        ffmpeg([*arguments, tmp_path / "x.mp4"], counts=counts, stall=2)
    assert caught.value.code == "ffmpeg_hung"
    assert time.monotonic() - began < 15
    assert children[0].wait(0) is not None


def test_a_run_is_followed_and_cancelled():
    seen, started = [], []
    monitor = Monitor(seen.append, lambda: bool(seen), started.append)
    endless = ["-re", "-f", "lavfi", "-i", "color=black:s=128x32:r=30", "-f", "null", "-"]
    began = time.monotonic()
    with pytest.raises(CadrikaError) as caught:
        ffmpeg(endless, monitor=monitor)
    assert caught.value.code == "cancelled"
    assert seen and len(started) == 1
    assert time.monotonic() - began < 15


def test_half_a_file_is_not_a_success(tmp_path, films):
    whole = tmp_path / "whole.mkv"
    video_lab.run([*video_lab.FFMPEG, "-i", films(), "-c", "copy", whole])
    half = tmp_path / "half.mkv"
    half.write_bytes(whole.read_bytes()[: whole.stat().st_size // 2])
    with pytest.raises(CadrikaError) as caught:
        ffmpeg(["-i", half, "-c", "copy", tmp_path / "out.mkv"])
    assert caught.value.code == "broken_input"


def segment(path, *encoding, frames=20, sound=True, picture=True):
    command = [*video_lab.FFMPEG]
    if picture:
        command += ["-f", "lavfi", "-i", "testsrc2=s=128x64:r=30"]
    if sound:
        command += ["-f", "lavfi", "-i", f"anoisesrc=r=48000,atrim=end_sample={frames * 1600}"]
    if picture:
        command += ["-frames:v", str(frames)]
    video_lab.run([*command, "-c:v", "libx264", "-c:a", "pcm_s16le", *encoding, path])
    return path


def test_what_a_file_holds_is_counted(tmp_path):
    good = segment(tmp_path / "good.mov")
    assert verify(good, 20, 32000).frames == 20
    for frames, samples in ((19, 32000), (21, 32000), (20, 31999), (20, 32001)):
        with pytest.raises(CadrikaError, match=r"good\.mov"):
            verify(good, frames, samples)


@pytest.mark.parametrize("lost", ["picture", "sound"])
def test_a_lost_stream_is_refused(tmp_path, lost):
    path = segment(tmp_path / "lost.mov", **{lost: False})
    with pytest.raises(CadrikaError, match="not one picture and one sound"):
        verify(path, 20, 32000)


@pytest.mark.parametrize(
    ("encoding", "field"),
    [
        (["-crf", "30"], "video.extradata_hash"),
        (["-pix_fmt", "yuv444p"], "video.pix_fmt"),
        (["-video_track_timescale", "90000"], "video.time_base"),
        (["-aspect", "1:1"], "video.sample_aspect_ratio"),
        (["-ac", "2"], "audio.channels"),
    ],
)
def test_segments_that_do_not_join_are_named(tmp_path, encoding, field):
    first = inspect(segment(tmp_path / "first.mov")).signature
    require_equal(first, inspect(segment(tmp_path / "same.mov")).signature, "same")
    other = inspect(segment(tmp_path / "other.mov", *encoding)).signature
    with pytest.raises(CadrikaError, match=field):
        require_equal(first, other, "other")
