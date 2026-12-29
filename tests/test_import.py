"""Sources as they come: every kind, cut at random, frame by frame and sample by sample.

25 frames a second hides mistakes, so no source here runs at it. More seeds than the usual
two: CADRIKA_SEEDS=20 uv run pytest -n 4 tests/test_import.py
"""

import os
import random
from array import array
from fractions import Fraction

import pytest
import video_lab

from cadrika.core import time
from cadrika.core.time import frame_ticks, frame_to_sample
from cadrika.render import sheets as render_sheets
from cadrika.render import sound

SEEDS = range(int(os.environ.get("CADRIKA_SEEDS", "2")))
SECONDS = 6

# The frames missing from the source with a variable rate: a hold of 1.7 s and a short one.
HOLES = "between(n,40,89)+between(n,100,105)"


def held(slot):
    if 40 <= slot <= 89:
        return 39
    return 99 if 100 <= slot <= 105 else slot


SOURCES = {
    "30": ({"rate": "30"}, "mp4", (30, 1), None, lambda slot: slot),
    "29.97": ({"rate": "30000/1001"}, "mp4", (30000, 1001), None, lambda slot: slot),
    # Matroska rounds every stamp to a millisecond.
    "29.97 in mkv": ({"rate": "30000/1001"}, "mkv", (30000, 1001), None, lambda slot: slot),
    "variable": ({"rate": "30", "drop": HOLES}, "mp4", (30, 1), "nearest", held),
    "late sound": ({"rate": "30", "sound_at": 0.75}, "mp4", (30, 1), None, lambda slot: slot),
    "late picture": (
        {"rate": "30000/1001", "picture_at": 0.7007},
        *("mp4", (30000, 1001), "declared", lambda slot: max(0, slot - 21)),
    ),
}


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sources")
    made = {}

    def source(name):
        if name not in made:
            options, kind, *_rest = SOURCES[name]
            path = folder / f"{name.replace(' ', '-')}.{kind}"
            made[name] = video_lab.numbered(path, seconds=SECONDS, **options)
        return made[name]

    return source


def original_sound(path):
    """The sound decoded whole by a run of its own, set where its first stamp says.

    A late AAC track begins a packet before what is heard: its first packet only warms the
    decoder up, and in such a file nothing marks it as one to be skipped.
    """
    found = video_lab.run(
        [
            *(video_lab.find_tools().ffprobe, "-v", "error", "-select_streams", "a:0"),
            *("-show_entries", "stream=start_time", "-of", "csv=p=0", path),
        ]
    )
    late = round(Fraction(found.decode().strip()) * time.SAMPLE_RATE)
    return array("h", bytes(2 * late)) + video_lab.samples(path)


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("name", SOURCES)
def test_random_cuts_are_exact(cadrika, sources, name, seed, monkeypatch):
    _options, _kind, rate, conformed, shown = SOURCES[name]
    path = sources(name)
    cadrika("project.create", name="demo")
    added = cadrika("media.add", path=path)
    assert added["ok"], added
    grid = added["media"]["grid"]
    assert (tuple(grid["rate"]), grid["conform"]) == (rate, conformed is not None)
    assert grid["chosen"] == (conformed or "declared")

    order = random.Random(seed)
    step = frame_ticks(rate)
    total = added["media"]["src_duration"] // step
    pieces = []
    for _ in range(8):
        first = order.randrange(total - 1)
        pieces.append((first, min(total, first + order.choice((1, 2, 7, 30, 61)))))
    for first, last in pieces:
        answer = cadrika("sheet.append", src_in=f"{first * step}t", src_out=f"{last * step}t")
        assert answer["clip"]["out_frames"] == last - first
    kept = []

    def track(raw, target, _monitor):
        kept.append(video_lab.samples(raw))
        raw.rename(target)
        return {}

    monkeypatch.setattr(render_sheets, "_as_it_is", track)
    film = cadrika("render.start")
    assert film["ok"], (seed, pieces, film)

    expected = [shown(slot) for first, last in pieces for slot in range(first, last)]
    assert video_lab.numbers(film["file"]) == expected, (seed, pieces)

    stamps = video_lab.stamps(film["file"])
    exact = [Fraction(number * rate[1], rate[0]) for number in range(len(expected))]
    assert stamps == exact, (seed, pieces)

    # The sound before AAC: but for the fades at the joins, not one sample may differ.
    whole = original_sound(path)
    start, wanted, joins = 0, array("h"), []
    for first, last in pieces:
        length = frame_to_sample(start + last - first, rate) - frame_to_sample(start, rate)
        entry = time.ticks_to_sample(first * step)
        piece = whole[entry : entry + length]
        piece.extend([0] * (length - len(piece)))
        wanted.extend(piece)
        joins.append(len(wanted))
        start += last - first
    assert len(wanted) == len(kept[0]) == frame_to_sample(start, rate)
    faded = {at + step for at in joins[:-1] for step in range(-sound.FADE, sound.FADE)}
    differ = [at for at, pair in enumerate(zip(wanted, kept[0], strict=True)) if pair[0] != pair[1]]
    assert set(differ) <= faded, (seed, pieces)

    # After AAC: less than a millisecond, everywhere in the film.
    found = video_lab.samples(film["file"])
    assert 0 <= len(found) - len(wanted) < 2 * 1024
    for part in range(1, 6):
        at = part * len(wanted) // 7
        if any(wanted[at : at + 400]):
            assert abs(video_lab.lag(wanted, found, at)) < 48, (seed, pieces, at)


@pytest.mark.parametrize(("rate", "pair"), [("30", (30, 1)), ("30000/1001", (30000, 1001))])
def test_a_flash_and_a_click_stay_together(cadrika, tmp_path, rate, pair):
    """A flash at every 40th frame and a click 10 ms after it, clear of the fade of a join,
    through thirty cuts."""
    path = tmp_path / "flash.mov"
    step = Fraction(pair[1], pair[0])
    size = "s=64x64"
    click = f"between(mod(t\\,{float(40 * step):.9f})\\,0.01\\,0.011)"
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-f", "lavfi", "-i", f"color=black:{size}:r={rate}:d=20"),
            *("-f", "lavfi", "-i", f"aevalsrc='0.9*{click}':s=48000:d=20:c=stereo"),
            *("-vf", "geq=lum='if(mod(N\\,40)\\,16\\,235)':cb=128:cr=128"),
            *("-c:v", "libx264", "-preset", "veryfast", "-c:a", "pcm_s16le", path),
        ]
    )
    cadrika("project.create", name="demo")
    cadrika("media.add", path=path)
    order = random.Random(1)
    ticks = frame_ticks(pair)
    first = 0
    for _ in range(30):
        last = first + order.randint(5, 14)
        cadrika("sheet.append", src_in=f"{first * ticks}t", src_out=f"{last * ticks}t")
        first = last + order.randint(1, 6)
    film = cadrika("render.start")
    assert film["ok"], film
    raw = video_lab.run(
        [
            *(*video_lab.FFMPEG, "-i", film["file"], "-map", "0:v:0", "-fps_mode", "passthrough"),
            *("-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "gray", "-"),
        ]
    )
    flashes = [number for number, light in enumerate(raw) if light > 125]
    sound = video_lab.samples(film["file"])
    assert len(flashes) >= 5
    for flash in flashes:
        at = frame_to_sample(flash, pair) + 480
        near = range(max(0, at - 400), at + 400)
        loud = [sample for sample in near if abs(sound[sample]) > 10000]
        assert loud and abs(loud[0] - at) < 48, (flash, at, loud[:1])


# --- what the probe decides ----------------------------------------------------------------------


def add(cadrika, path):
    cadrika("project.create", name="demo")
    return cadrika("media.add", path=path)


def test_a_hole_is_found_and_the_rate_is_shown(cadrika, sources):
    answer = add(cadrika, sources("variable"))
    video = answer["media"]["video"]
    assert video["src_longest_gap"] == 51 * 8000
    assert Fraction(*video["rate"]) < 25, "the average is a rate no player uses"
    assert "30 a second" in answer["grid"]


def test_late_streams_are_noted(cadrika, sources):
    answer = add(cadrika, sources("late picture"))
    assert answer["media"]["video"]["src_start"] == 21 * 8008
    assert "held from the start" in answer["grid"]


@pytest.mark.parametrize(
    ("rate", "grid", "conform"),
    [
        ("15", (30, 1), True),
        ("120", (60, 1), True),
        ("60000/1001", (60000, 1001), False),
        ("24000/1001", (24000, 1001), False),
        ("50", (50, 1), False),
        ("22", (24000, 1001), True),
    ],
)
def test_the_grid_of_a_constant_rate(cadrika, tmp_path, rate, grid, conform):
    media = add(cadrika, video_lab.numbered(tmp_path / "x.mp4", rate, 2))["media"]
    assert (tuple(media["grid"]["rate"]), media["grid"]["conform"]) == (grid, conform)


def test_a_cover_picture_is_not_the_film(cadrika, tmp_path):
    film = video_lab.numbered(tmp_path / "film.mp4", "30", 2)
    cover = tmp_path / "cover.png"
    video_lab.run(
        [*video_lab.FFMPEG, "-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", "1", cover]
    )
    both = tmp_path / "both.mp4"
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-i", cover, "-i", film, "-map", "0", "-map", "1"),
            *("-c", "copy", "-disposition:v:0", "attached_pic", both),
        ]
    )
    answer = add(cadrika, both)
    assert answer["media"]["video"]["width"] == video_lab.WIDTH
    cadrika("sheet.append")
    assert video_lab.numbers(cadrika("render.start")["file"]) == list(range(60))


def test_a_turned_and_stretched_picture_is_shown_right(cadrika, tmp_path):
    flat = video_lab.numbered(tmp_path / "flat.mp4", "30", 1, extra=("-aspect", "2:1"))
    turned = tmp_path / "turned.mp4"
    video_lab.run([*video_lab.FFMPEG, "-display_rotation", "90", "-i", flat, "-c", "copy", turned])
    assert [add(cadrika, flat)["media"]["video"][side] for side in ("width", "height")] == [64, 32]
    media = cadrika("media.add", path=turned)
    assert [media["media"]["video"][side] for side in ("width", "height")] == [32, 64]
    cadrika("sheet.append", recording=media["recording"]["id"])
    film = cadrika("render.start")["file"]
    assert (tmp_path / film).exists()


def test_a_film_without_sound_gets_silence(cadrika, tmp_path):
    answer = add(cadrika, video_lab.numbered(tmp_path / "quiet.mp4", "30", 1, sound=""))
    assert answer["media"]["audio"] is None
    cadrika("sheet.append")
    film = cadrika("render.start")["file"]
    assert video_lab.numbers(film) == list(range(30))
    assert not any(video_lab.samples(film))


def test_what_cannot_be_taken_says_why(cadrika, tmp_path):
    stream = video_lab.numbered(tmp_path / "x.ts", "30", 1)
    refused = add(cadrika, stream)["error"]
    assert refused["code"] == "repack_first"
    assert "-c copy" in refused["hint"]
    sound = tmp_path / "x.wav"
    video_lab.run([*video_lab.FFMPEG, "-f", "lavfi", "-i", "sine=d=1", sound])
    assert cadrika("media.add", path=sound)["error"]["code"] == "no_picture"
    text = tmp_path / "x.mp4"
    text.write_text("not a film")
    assert cadrika("media.add", path=text)["error"]["code"] == "unreadable_media"
    assert cadrika("project.show")["media"] == []


# --- where the files are ----------------------------------------------------------------------


def test_the_same_file_is_added_once(cadrika, films, tmp_path):
    first = add(cadrika, films())
    copy = tmp_path / "copy.mp4"
    copy.write_bytes(films().read_bytes())
    second = cadrika("media.add", path=copy)
    assert second["changed"] is False
    assert second["media"] == first["media"]


def test_a_project_moves_to_another_machine(cadrika, films, tmp_path, monkeypatch, home):
    film = tmp_path / "here" / "film.mp4"
    film.parent.mkdir()
    film.write_bytes(films().read_bytes())
    add(cadrika, film)
    cadrika("sheet.append", src_in=1, src_out=2)
    text = (tmp_path / "project" / "project.json").read_text(encoding="utf-8")
    assert "here" not in text and str(tmp_path) not in text

    monkeypatch.setenv("CADRIKA_HOME", str(tmp_path / "another"))
    film.unlink()
    other = tmp_path / "there" / "deep" / "renamed.mp4"
    other.parent.mkdir(parents=True)
    other.write_bytes(films().read_bytes())
    (other.parent / "not it.mp4").write_bytes(b"0" * other.stat().st_size)
    assert cadrika("render.start")["error"]["code"] == "media_missing"
    assert cadrika("media.locate", path=tmp_path / "project")["missing"][0]["name"] == "film.mp4"
    assert list(cadrika("media.locate", path=tmp_path / "there")["found"].values()) == [str(other)]
    # What was made from the original is made again.
    assert video_lab.numbers(cadrika("render.start")["file"]) == list(range(30, 60))


def test_a_file_inside_the_project_travels_with_it(cadrika, films, tmp_path, monkeypatch):
    cadrika("project.create", name="demo")
    inside = tmp_path / "project" / "raw" / "film.mp4"
    inside.parent.mkdir()
    inside.write_bytes(films().read_bytes())
    answer = cadrika("media.add", path=inside)
    assert answer["media"]["files"][0]["path"] == "raw/film.mp4"
    cadrika("sheet.append", src_in=1, src_out=2)
    monkeypatch.setenv("CADRIKA_HOME", str(tmp_path / "another"))
    assert cadrika("render.start")["ok"]
