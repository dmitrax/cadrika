"""A film for the viewer: approved, levelled, in time, and a light copy of it."""

import json
import math
import wave
from array import array

import pytest
import video_lab

from cadrika.core.errors import CadrikaError
from cadrika.core.time import SAMPLE_RATE
from cadrika.jobs import queue
from cadrika.platform import paths
from cadrika.render import sheets, sound
from cadrika.render.sound import FADE, Piece

HALF = SAMPLE_RATE // 2


def beeps(count, levels=(-12, -26)):
    """Half a second of sound, half a second of nothing, in turn loud and quiet. The pitch
    slides and no two are alike: a steady tone is noise to the filter that takes noise out."""
    made = array("h")
    for number in range(count):
        peak = 32767 * 10 ** (levels[number % len(levels)] / 20)
        low = 250 + 130 * number
        for at in range(HALF):
            seconds = at / SAMPLE_RATE
            wave_ = math.sin(math.tau * (low * seconds + 400 * seconds**2))
            made.append(round(peak * wave_))
        made.extend([0] * HALF)
    return made


def save(path, samples, channels=1):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(samples.tobytes())
    return path


def assembled(tmp_path, *parts):
    sound.assemble(list(parts), tmp_path / "out.wav")
    with wave.open(str(tmp_path / "out.wav")) as file:
        assert file.getnchannels() == 2
        both = array("h", file.readframes(file.getnframes()))
    assert both[::2] == both[1::2]
    return both[::2]


def test_a_divided_clip_sounds_as_before(tmp_path):
    level = save(tmp_path / "in.wav", array("h", [1000] * 9000))
    parts = [Piece(level, 0, 1000), Piece(level, 1000, 5000), Piece(level, 6000, 3000)]
    assert assembled(tmp_path, *parts) == array("h", [1000] * 9000)


def test_a_join_goes_down_to_nothing_and_back(tmp_path):
    level = save(tmp_path / "in.wav", array("h", [1000] * 9000))
    made = assembled(tmp_path, Piece(level, 0, 3000), Piece(level, 5000, 3000))
    assert len(made) == 6000
    assert set(made[: 3000 - FADE]) == set(made[3000 + FADE :]) == {1000}
    down, up = made[3000 - FADE : 3000], made[3000 : 3000 + FADE]
    assert list(down) == sorted(down, reverse=True) and list(up) == sorted(up)
    assert down[-1] == up[0] == 0


def test_a_piece_shorter_than_two_fades_and_one_past_the_end(tmp_path):
    level = save(tmp_path / "in.wav", array("h", [1000] * 9000))
    made = assembled(
        tmp_path,
        Piece(level, 0, 1000),
        Piece(level, 4000, 100),
        Piece(None, 0, 50),
        Piece(level, 8900, 200),
    )
    assert len(made) == 1350
    assert max(made[1000:1100]) > 900 and made[1000] == made[1099] == 0
    assert set(made[1100:1150]) == set(made[1250:]) == {0}


def onsets(samples, threshold):
    """Where each second of the beeps begins to sound."""
    found = []
    for start in range(0, len(samples), 2 * HALF):
        near = range(max(0, start - 2000), min(len(samples), start + 4000))
        found.append(next((at - start for at in near if abs(samples[at]) > threshold), None))
    return found


def test_the_whole_chain_is_not_late(tmp_path):
    raw = beeps(12)
    both = array("h", (sample for pair in zip(raw, raw, strict=True) for sample in pair))
    save(tmp_path / "raw.wav", both, channels=2)
    told = sound.master(tmp_path / "raw.wav", tmp_path / "track.wav", len(raw))
    made = video_lab.samples(tmp_path / "track.wav")
    assert len(made) == len(raw)
    assert all(at is not None and abs(at) < 48 for at in onsets(made, 1500)), onsets(made, 1500)
    assert told["mode"] in ("linear", "dynamic")
    found = sound.measure(tmp_path / "track.wav")
    assert abs(found["loudness"] + 14) < 0.5 and found["peak"] <= -1


def test_a_sound_that_ends_too_soon_is_refused(tmp_path):
    """Its loudness is right all the same: silence is not counted."""
    whole = beeps(6, levels=(-12,))
    save(tmp_path / "raw.wav", whole)
    save(tmp_path / "short.wav", whole[: 6 * HALF] + array("h", bytes(2 * 6 * HALF)))
    levels = [sound.measure(tmp_path / name)["loudness"] for name in ("raw.wav", "short.wav")]
    assert abs(levels[0] - levels[1]) < 0.5
    with pytest.raises(CadrikaError, match=r"gone, from 0:00:03\.000 on") as caught:
        sound._require_whole(tmp_path / "raw.wav", tmp_path / "short.wav")
    assert caught.value.code == "sound_lost"
    sound._require_whole(tmp_path / "raw.wav", tmp_path / "raw.wav")
    with pytest.raises(CadrikaError, match=r"samples at 48000 Hz, not"):
        sound._require_length(tmp_path / "raw.wav", len(whole) + 1)


@pytest.fixture
def film(cadrika, tmp_path):
    """A film of twelve beeps with one cut, in a project."""

    def start(samples=None):
        voice = save(tmp_path / "voice.wav", beeps(12) if samples is None else samples)
        path = tmp_path / "film.mp4"
        video_lab.run(
            [
                *(*video_lab.FFMPEG, "-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=12"),
                *("-i", voice, "-c:v", "libx264", "-preset", "ultrafast"),
                *("-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", path),
            ]
        )
        cadrika("project.create", name="film")
        cadrika("media.add", path=path)
        cadrika("sheet.append")
        cadrika("sheet.cut", src_in=3, src_out=5, reason="x")
        return cadrika

    return start


def test_from_a_draft_to_a_light_copy(film, tmp_path):
    one = film()
    assert one("render.final")["error"]["code"] == "not_approved"
    draft = one("render.start")
    assert one("sheet.approve", seen="0" * 12)["error"]["code"] == "not_seen"
    assert one("sheet.approve", seen=draft["seen"], agent="helper")["error"]["code"] == (
        "not_a_person"
    )
    assert one("render.light")["error"]["code"] == "not_approved"
    assert one("sheet.approve", seen=draft["seen"])["approved"]["channel"] == "cli"
    assert one("project.show")["sheets"][0]["approved"] is True
    assert one("render.light")["error"]["code"] == "no_final"

    final = one("render.final", height=120)
    assert final["frames"] == draft["frames"] == 250
    assert abs(final["sound"]["loudness"] + 14) <= 0.5 and final["sound"]["peak"] <= -1
    made = video_lab.samples(final["file"])
    late = onsets(made[: 10 * SAMPLE_RATE], 1500)
    # The fourth begins at the join and fades in.
    assert late[3] is not None and 0 <= late[3] < FADE
    assert all(at is not None and abs(at) < 48 for at in late[:3] + late[4:]), late
    light = one("render.light")
    assert light["frames"] == 250
    assert abs(light["sound"]["loudness"] + 14) <= 0.5 and light["sound"]["peak"] <= -1
    streams = json.loads(
        video_lab.run(
            [
                *(video_lab.find_tools().ffprobe, "-v", "error", "-of", "json"),
                *("-show_entries", "stream=codec_name,width,height,channels", light["file"]),
            ]
        )
    )["streams"]
    assert (streams[0]["width"], streams[0]["height"], streams[1]["channels"]) == (160, 120, 1)
    assert not list((paths.cache_dir() / "work").iterdir())


def test_an_edit_ends_the_approval_and_undo_brings_it_back(film):
    one = film()
    seen = one("render.start")["seen"]
    one("sheet.approve", seen=seen)
    one("sheet.cut", src_in=8, src_out=9, reason="later")
    assert one("project.show")["sheets"][0]["approved"] is False
    assert one("render.final")["error"]["code"] == "not_approved"
    assert one("sheet.approve", seen=seen)["error"]["code"] == "not_seen"
    one("sheet.undo")
    assert one("project.show")["sheets"][0]["approved"] is True


def test_a_light_copy_is_never_of_an_older_sheet(film):
    one = film()
    one("sheet.approve", seen=one("render.start")["seen"])
    assert one("render.final", height=120)["ok"]
    one("sheet.cut", src_in=8, src_out=9, reason="later")
    one("sheet.approve", seen=one("render.start")["seen"])
    assert one("render.light")["error"]["code"] == "no_final"


def test_silence_is_left_alone(film):
    one = film(array("h", bytes(2 * 12 * SAMPLE_RATE)))
    one("sheet.approve", seen=one("render.start")["seen"])
    assert one("render.final", height=120)["sound"]["mode"] == "none"


def test_a_film_at_a_wrong_level_is_not_given_out(film, monkeypatch, tmp_path):
    one = film()
    one("sheet.approve", seen=one("render.start")["seen"])
    monkeypatch.setattr(sound, "master", lambda raw, track, *_rest: raw.rename(track) and {"x": 1})
    assert one("render.final", height=120)["error"]["code"] == "wrong_level"
    assert not list((tmp_path / "project" / "renders").glob("*final*"))


def test_the_sound_stops_the_picture_and_says_why(film, monkeypatch):
    one = film()

    def broken(*_arguments):
        raise ValueError("no sound today")

    monkeypatch.setattr(sheets, "_as_it_is", broken)
    assert "no sound today" in one("render.start")["error"]["message"]


def test_a_cut_renders_only_its_own_segment_at_any_rate(cadrika, films):
    """At 30000/1001 the sound of a clip depends on its place on the sheet. The picture alone
    does not, and it is all that a segment holds."""
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films("30000/1001"))
    for second in range(5):
        cadrika("sheet.append", src_in=second, src_out=second + 1)
    cadrika("render.start")
    cadrika("sheet.cut", src_in=0, src_out="0.04", reason="one frame")
    assert cadrika("render.start")["segments"] == {"rendered": 1, "reused": 4}


def test_a_smaller_picture_keeps_its_shape_and_even_sides():
    from cadrika.core.model import Canvas

    def size(width, height, limit=1080):
        made = sheets.smaller(Canvas(width=width, height=height), limit)
        return made.width, made.height

    assert size(2560, 1440) == (1920, 1080)
    assert size(1280, 720) == (1280, 720)
    assert size(1366, 768, 360) == (640, 360)
    assert size(2100, 1440) == (1576, 1080)


def test_the_cache_is_told_before_it_is_emptied(film):
    one = film()
    one("render.start")
    shown = one("cache.show")
    assert shown["segments"]["files"] == 4 and shown["media"]["bytes"] > 0
    told = one("cache.clear")
    assert (told["cleared"], told["segments"]) == (False, shown["segments"])
    assert one("cache.show") == shown


def test_the_cache_is_not_emptied_under_a_job(cadrika):
    job = queue.start("render.start", "x", {}, None)
    queue.claim("worker", job.id)
    assert queue.running() == [job.id]
    assert cadrika("cache.clear", yes=True)["error"]["code"] == "busy"
    queue.finish(job.id, "worker", "done", answer={"x": 1})
    assert cadrika("cache.clear", yes=True, what="work")["cleared"] is True


def test_after_emptying_everything_is_made_again(film):
    one = film()
    first = one("render.start")
    assert one("cache.clear", yes=True)["cleared"] is True
    assert one("cache.show")["segments"]["files"] == 0
    again = one("render.start")
    assert again["segments"] == {"rendered": 2, "reused": 0}
    assert again["frames"] == first["frames"]
