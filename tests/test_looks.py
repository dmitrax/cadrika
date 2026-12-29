"""Masks and scenes, pixel by pixel. A mask that is late by one frame is not a mask."""

import itertools
import json
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
import video_lab
from video_lab import HEIGHT, WIDTH

from cadrika.core.time import TICKS
from cadrika.render import layers, review
from cadrika.store.folder import ProjectFolder


@pytest.fixture
def one(cadrika, films):
    """Six seconds of numbered frames, whole on a sheet."""

    def start(rate="30"):
        cadrika("project.create", name="demo")
        cadrika("media.add", path=films(rate))
        cadrika("sheet.append")
        return cadrika

    return start


def pictures(path, width=WIDTH, height=HEIGHT):
    """Every frame in grey, as rows of pixels."""
    raw = video_lab.run(
        [
            *(*video_lab.FFMPEG, "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough"),
            *("-f", "rawvideo", "-pix_fmt", "gray", "-"),
        ]
    )
    size = width * height
    return [
        [raw[at + row * width : at + (row + 1) * width] for row in range(height)]
        for at in range(0, len(raw), size)
    ]


def region(picture, x, y, width, height):
    return [value for row in picture[y : y + height] for value in row[x : x + width]]


def number(picture, bits=range(16)):
    """The number of a frame by the bits that can be seen."""
    row = picture[HEIGHT // 2]
    return sum(1 << bit for bit in bits if row[bit * 8 + 4] > 125)


LOW, HIGH = range(8), range(8, 16)


@pytest.mark.parametrize("rate", ["30", "30000/1001"])
def test_a_mask_holds_from_its_first_frame_to_its_last(one, rate):
    """Its edges are inside frames 30 and 89, and there are cuts before it, in it and at its end."""
    call = one(rate)
    step = Fraction(*map(int, (*rate.split("/"), "1")[:2])) ** -1
    first, last = 30 * step + step / 3, 89 * step + step / 100
    call("mask.add", src_in=f"{int(first * TICKS)}t", src_out=f"{int(last * TICKS) + 1}t",
         x=0, y=0, width=64, height=32, reason="x", color="#808080")  # fmt: skip
    for src_in, src_out in ((0.2, 0.4), (1.5, 2.1), (2.8, 3.2)):
        call("sheet.cut", src_in=src_in, src_out=src_out, reason="x")
    film = call("render.start")
    assert film["ok"], film
    shown = pictures(film["file"])
    plain = [clip for clip in call("project.show")["clips"]]
    ticks = int(step * TICKS)
    expected = [clip["src_in"] // ticks + at for clip in plain for at in range(clip["out_frames"])]
    assert len(shown) == len(expected)
    hidden = 0
    for source, picture in zip(expected, shown, strict=True):
        # The half that is not hidden tells which frame it is, as far as it can.
        assert number(picture, HIGH) == source >> 8 << 8
        covered = region(picture, 0, 0, 64, 32)
        if 30 <= source <= 89:
            hidden += 1
            assert max(covered) - min(covered) <= 6, source
        else:
            assert number(picture, LOW) == source & 255, source
    assert hidden > 30


def test_a_mask_goes_outwards_to_even_pixels(one):
    call = one()
    call("mask.add", src_in=0, src_out=1, x=33, y=3, width=30, height=10, reason="x",
         color="#808080")  # fmt: skip
    call("sheet.cut", src_in=1, src_out=6, reason="x")
    for picture in pictures(call("render.start")["file"]):
        covered = region(picture, 32, 2, 32, 12)
        assert max(covered) - min(covered) <= 8


def test_a_blur_leaves_nothing_to_read(one):
    call = one()
    call("sheet.cut", src_in=0, src_out=2.8, reason="x")
    call("mask.add", src_in=3, src_out=4, x=0, y=0, width=64, height=32, reason="x", kind="blur")
    shown = pictures(call("render.start")["file"])
    # Frames 85 and 86 differ by two bars, and it is 219 steps between a bar and none.
    clear = region(shown[2], 0, 16, 64, 1)
    blurred = region(shown[20], 0, 16, 64, 1)
    assert max(clear) - min(clear) > 200
    steps = [abs(a - b) for a, b in itertools.pairwise(blurred)]
    assert max(steps) < 25


def test_masks_and_scenes_of_the_wrong_kind(one, tmp_path):
    call = one()
    refused = call("mask.add", src_in=0, src_out=1, x=100, y=0, width=64, height=8, reason="x")
    assert refused["error"]["details"][0]["code"] == "wrong_box"
    assert (
        call("mask.add", src_in=7, src_out=8, x=0, y=0, width=8, height=8, reason="x")["error"][
            "code"
        ]
        == "empty_range"
    )
    assert call("mask.remove", mask="mask_x")["error"]["code"] == "not_found"
    windows = tmp_path / "windows.json"
    box = {"x": 0, "y": 0, "width": 64, "height": 32}
    windows.write_text(json.dumps([{"source": box, "place": box | {"x": 80}}]))
    refused = call("scene.add", src_in=0, src_out=1, windows=windows)
    assert refused["error"]["details"][0]["code"] == "wrong_box"
    windows.write_text(json.dumps([{"source": box, "place": box}]))
    assert call("scene.add", src_in=0, src_out=1, windows=windows)["ok"]
    twice = call("scene.add", src_in=0.5, src_out=2, windows=windows)
    assert twice["error"]["details"][0]["code"] == "two_scenes"
    assert call("sheet.canvas", width=64, height=32)["error"]["code"] == "has_scenes"
    text = tmp_path / "art.png"
    text.write_text("not a picture")
    assert call("scene.add", src_in=2, windows=windows, art=text)["error"]["code"] == (
        "not_a_picture"
    )
    assert call("project.show")["scenes"][0]["windows"] == 1


@pytest.fixture
def scene(cadrika, tmp_path):
    """Four seconds of a picture whose left half is dark and right half is light."""

    def start(tags=(), **options):
        path = tmp_path / "halves.mp4"
        video_lab.run(
            [
                *(*video_lab.FFMPEG, "-f", "lavfi", "-i", "color=0x202020:s=320x180:r=25:d=4"),
                *("-vf", "drawbox=160:0:160:180:0xc0c0c0:fill", "-c:v", "libx264", "-crf", "5"),
                *("-pix_fmt", "yuv420p", *tags, path),
            ]
        )
        cadrika("project.create", name="demo")
        cadrika("media.add", path=path)
        cadrika("sheet.append")
        if canvas := options.pop("canvas", None):
            assert cadrika("sheet.canvas", width=canvas[0], height=canvas[1])["ok"]
        file = tmp_path / "windows.json"
        file.write_text(json.dumps(options.pop("windows")))
        added = cadrika("scene.add", windows=file, **options)
        assert added["ok"], added
        return cadrika

    return start


def box(x, y, width, height):
    return {"x": x, "y": y, "width": width, "height": height}


# The light half, cut out and put in the middle of the dark one.
WINDOW = {"source": box(200, 40, 80, 60), "place": box(20, 60, 120, 90)}


@pytest.mark.parametrize("tags", [(), ("-colorspace", "bt709"), ("-colorspace", "bt470bg")])
def test_a_window_over_a_dimmed_picture(scene, tags):
    """And the segments with a layer join those without, however the colours are marked."""
    call = scene(tags, windows=[WINDOW], src_in=1, src_out=2, color="#000000", dim=50)
    film = call("render.start")
    assert film["ok"], film
    shown = pictures(film["file"], 320, 180)
    assert len(shown) == 100
    for at, picture in enumerate(shown):
        inside, left, right = (picture[y][x] for x, y in ((80, 100), (10, 20), (300, 20)))
        if 25 <= at < 50:
            assert inside > 170 and left < 35 and 80 < right < 125, at
        else:
            assert inside < 50 and right > 170, at


def test_a_scene_comes_and_goes_over_the_cuts_in_it(scene):
    call = scene(windows=[WINDOW], src_in=1, src_out=3, fade_frames=10)
    call("sheet.cut", src_in="1.16", src_out="1.4", reason="inside the fade")
    shown = pictures(call("render.start")["file"], 320, 180)
    light = [picture[100][80] for picture in shown]
    assert len(light) == 94
    before, coming, there, going, after = (
        light[:25], light[25:35], light[35:59], light[59:69], light[69:],
    )  # fmt: skip
    assert max(before) - min(before) <= 2 and max(there) - min(there) <= 2
    assert max(after) < 50
    assert all(a < b for a, b in zip([before[-1], *coming], [*coming, there[0]], strict=True))
    assert all(a > b for a, b in zip([there[-1], *going], [*going, after[0]], strict=True))


def test_round_corners_and_two_windows(scene):
    second = {"source": box(0, 0, 80, 60), "place": box(180, 60, 120, 90)}
    call = scene(
        windows=[WINDOW | {"radius": 30}, second], src_in=0, background="color", color="#808080"
    )
    picture = pictures(call("render.start")["file"], 320, 180)[50]
    grey = picture[5][5]
    assert abs(picture[61][21] - grey) <= 3 and picture[105][22] > 170
    assert picture[61][182] < 50 and picture[105][296] < 50


def test_a_strip_of_a_call_on_a_larger_canvas(scene, tmp_path):
    """Two tiles in a strip, nothing above and below: the strip alone, on itself blurred."""
    strip = box(0, 45, 320, 90)
    behind = tmp_path / "behind.json"
    behind.write_text(json.dumps([strip]))
    call = scene(
        windows=[{"source": strip, "place": box(0, 90, 640, 180)}],
        **{"src_in": 0, "background": "blurred", "behind": behind, "dim": 50},
        **{"color": "#000000", "canvas": (640, 360)},
    )
    picture = pictures(call("render.start")["file"], 640, 360)[50]
    assert picture[180][100] < 50 and picture[180][500] > 170
    assert picture[20][100] < 40 and 70 < picture[20][600] < 130


def test_art_lies_over_all_and_is_kept_in_the_project(scene, tmp_path):
    art = tmp_path / "title.png"
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-f", "lavfi", "-i", "color=black@0:s=640x360,format=rgba"),
            *("-vf", "drawbox=0:0:640:40:white@1:t=fill:replace=1", "-frames:v", "1", art),
        ]
    )
    call = scene(windows=[WINDOW], src_in=0, src_out=2, art=art, dim=0)
    art.unlink()
    picture = pictures(call("render.start")["file"], 320, 180)[10]
    assert picture[10][10] > 220 and picture[30][10] < 50 and picture[100][80] > 170
    project = ProjectFolder(tmp_path / "project").load()
    kept = tmp_path / "project" / next(iter(project.scenes.values())).art.path
    kept.write_bytes(kept.read_bytes() + b"0")
    assert call("render.start")["error"]["code"] == "art_missing"


def test_a_mask_and_a_scene_end_an_approval(one):
    call = one()
    call("sheet.approve", seen=call("render.start")["seen"])
    mask = call("mask.add", src_in=0, src_out=1, x=0, y=0, width=8, height=8, reason="x")["mask"]
    assert call("project.show")["sheets"][0]["approved"] is False
    assert call("render.final")["error"]["code"] == "not_approved"
    call("mask.remove", mask=mask["id"])
    assert call("project.show")["sheets"][0]["approved"] is True


def test_only_the_pieces_under_a_layer_are_rendered_again(one):
    call = one()
    for second in range(1, 5):
        call("sheet.cut", src_in=second, src_out=f"{second}.5", reason="x")
    assert call("render.start")["segments"] == {"rendered": 5, "reused": 0}
    call("mask.add", src_in="2.6", src_out="2.8", x=0, y=0, width=8, height=8, reason="x")
    # One clip becomes three segments.
    assert call("render.start")["segments"] == {"rendered": 3, "reused": 4}


def test_both_sides_of_every_change_are_shown(cadrika, tmp_path):
    """Two pictures by turns, a mask, and a window whose name goes away."""
    path = tmp_path / "turns.mp4"
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=6"),
            "-vf",
            "drawbox=0:170:40:10:black:fill,drawbox=4:174:3:4:white:fill,"
            "drawbox=10:174:3:4:white:fill,drawbox=0:0:320:180:white:fill:enable='between(t,2,3.99)'",
            *("-c:v", "libx264", "-pix_fmt", "yuv420p", path),
        ]
    )
    cadrika("project.create", name="demo")
    cadrika("media.add", path=path)
    cadrika("sheet.append")
    cadrika("sheet.cut", src_in=0, src_out=1, reason="x")
    cadrika("mask.add", src_in="4.5", src_out=5, x=0, y=0, width=8, height=8, reason="x")
    answer = cadrika("review.frames", src_in=1, src_out=6)
    assert answer["ok"], answer
    folder = Path(answer["page"]).parent
    names = sorted(int(file.stem) for file in folder.glob("*.jpg"))
    # Frames of the film: a second is cut off its beginning.
    assert names == [24, 25, 74, 75, 87, 88, 99, 100] or names == [24, 25, 74, 75, 86, 87, 99, 100]
    assert answer["frames"] == 8 and answer["moved"] == []
    assert [len(item["shows"]) for item in answer["overview"]] == [8]
    assert Path(answer["overview"][0]["file"]).stat().st_size > 0
    page = Path(answer["page"]).read_text(encoding="utf-8")
    assert page.count("<img") == 8 and "the picture changes" in page
    windows = tmp_path / "windows.json"
    windows.write_text(json.dumps([{"source": box(0, 0, 320, 180), "place": box(0, 0, 320, 180)}]))
    scene = cadrika("scene.add", src_in=1, src_out="2.5", windows=windows)["scene"]
    moved = cadrika("review.frames")["moved"]
    assert [(item["scene"], item["window"], item["src"][:9]) for item in moved] == [
        (scene["id"], 0, "0:00:02.0")
    ]


def test_too_many_changes_are_refused_with_a_number_that_fits(one, monkeypatch):
    """A camera in a hand changes the picture all the time."""
    cadrika = one()
    monkeypatch.setattr(review, "MANY", 2)
    error = cadrika("review.frames", src_in=0, src_out=6, changes_over=1)["error"]
    assert error["code"] == "too_many_changes"
    enough = error["details"][0]["changes_over"]
    assert error["details"][0]["changes"] > 2 and f"changes_over {enough}" in error["hint"]
    assert cadrika("review.frames", src_in=0, src_out=6, changes_over=enough)["ok"]


def test_a_recording_is_looked_at_as_it_came(one):
    cadrika = one("30000/1001")
    cadrika("sheet.cut", src_in=0, src_out=2, reason="x")
    answer = cadrika("media.look", at="0,1.5,5.99")
    assert answer["source_size"] == [WIDTH, HEIGHT] and answer["times_smaller"] == 1
    shown = [number(pictures(Path(item["file"]))[0]) for item in answer["pictures"]]
    assert shown == [0, 44, 179]
    error = cadrika("media.look", at="1,7,1:00")["error"]
    assert (error["code"], [item["at"] for item in error["details"]]) == ("outside", ["7", "1:00"])


def test_edges_of_boxes():
    from cadrika.core.model import Box

    assert layers._even(Box(x=33, y=3, width=30, height=10), 128, 32) == (32, 2, 32, 12)
    assert layers._even(Box(x=120, y=20, width=7, height=12), 128, 32) == (120, 20, 8, 12)


def corners(count):
    """A corner of a tile: a name that stands still, and noise beside it for a person."""
    chance = np.random.default_rng(1)
    made = chance.integers(0, 255, (count, 20, 200), dtype=np.uint8)
    made[:, 4:16, :60] = 20
    made[:, 6:14, 4:56:4] = 240
    return made


def test_people_beside_a_name_are_not_a_move():
    seen = corners(40)
    assert review.left_alone(seen.reshape(40, -1)) is None
    # One spoiled picture is not a move either.
    seen[10] = 255
    assert review.left_alone(seen.reshape(40, -1)) is None
    seen[25:] = np.roll(seen[25:], 90, axis=2)
    assert review.left_alone(seen.reshape(40, -1)) == 25


def test_with_no_name_there_is_nothing_to_follow():
    noise = np.random.default_rng(1).integers(0, 255, (40, 4000), dtype=np.uint8)
    assert review.left_alone(noise) is None
    assert review.left_alone(np.full((40, 4000), 90, dtype=np.uint8)) is None
