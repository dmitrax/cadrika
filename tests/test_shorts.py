"""Upright films: words that fit, stand on time, stay off faces and wait for a person."""

import hashlib
import html
import itertools
import json
import random
import shlex
import shutil
import struct
import subprocess
from importlib import resources
from pathlib import Path

import numpy as np
import pytest
import video_lab
from sample_project import sample
from test_speech import CALL, HEARD, hear  # noqa: F401 - a fixture

from cadrika import app
from cadrika.adapters import cli
from cadrika.core import approvals, captions, letters
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Art, Box, Canvas, Letters, Screen, Short, Style, Window
from cadrika.core.time import TICKS
from cadrika.core.words import Word
from cadrika.platform import models, paths
from cadrika.render import cache, faces, layers, lettering, segments, shorts_page
from cadrika.render.sheets import smaller
from cadrika.store.folder import ProjectFolder

FONTS = resources.files("cadrika.core").joinpath("fonts")
WIDE, NARROW = (
    FONTS.joinpath(name).read_bytes()
    for name in ("Unbounded-Bold.ttf", "SofiaSansExtraCondensed-Black.ttf")
)
CANVAS = Canvas(width=1080, height=1920)
FONT = Art(path="fonts/x.ttf", sha256="0" * 64)
STYLE = Style(hook=Letters(font=FONT, size=88), captions=Letters(font=FONT, size=138, upper=True))


# --- letters ------------------------------------------------------------------------------------


def test_a_font_tells_its_name_and_its_letters():
    face = letters.read(NARROW)
    assert (face.family, face.bold, face.italic) == (
        "Sofia Sans Extra Condensed Black",
        *[False] * 2,
    )
    assert letters.read(WIDE).bold
    # Capital and small letters of Russian, and what stands between them.
    russian = "".join(map(chr, range(0x410, 0x450))) + "\u0401\u0451 \u00ab\u00bb\u2014\u2116$5%"
    assert face.missing(russian) == letters.read(WIDE).missing(russian) == ""
    assert face.missing("a\u4e2d\u4e2db") == "\u4e2d"


@pytest.mark.parametrize("data", [b"", b"text", NARROW[:400], b"\0" * 5000])
def test_not_a_font(data):
    with pytest.raises(CadrikaError) as caught:
        letters.read(data)
    assert caught.value.code == "not_a_font"


def test_a_font_of_many_weights_is_refused():
    """Which weight is drawn would depend on the machine."""
    count = struct.unpack_from(">H", NARROW, 4)[0]
    data = NARROW[:4] + struct.pack(">H", count) + NARROW[6:]
    data = data[:12] + b"fvar" + data[16:]
    with pytest.raises(CadrikaError) as caught:
        letters.read(data)
    assert caught.value.code == "variable_font"


def drawn(folder, page, start, frames, at):
    """One frame of a segment with nothing but the letters, on grey."""
    folder.mkdir()
    page.segment(start, frames).lay(folder)
    raw = subprocess.run(
        [
            *(*video_lab.FFMPEG, "-f", "lavfi"),
            *("-i", f"color=0x404040:s=1080x1920:r=25:d={frames / 25}"),
            *("-vf", f"format=yuv420p{lettering.FILTER},select='eq(n,{at})',format=gray"),
            *("-frames:v", "1", "-f", "rawvideo", "-"),
        ],
        cwd=folder,
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080)


@pytest.fixture
def page(tmp_path):
    kept = []
    for name, data in (("one", WIDE), ("two", NARROW)):
        (tmp_path / name).write_bytes(data)
        kept.append((tmp_path / name, hashlib.sha256(data).hexdigest()))

    def make(*shown, hook=("They paid,", "*we did not*"), **style):
        short = Short(
            **{"id": "s", "sheet_id": "s", "transcript_id": "t", "reason": "x"},
            hook=list(hook),
            style=STYLE.model_copy(update=style),
        )
        texts = tuple(captions.Shown(n, *item) for n, item in enumerate(shown))
        faces_ = letters.read(WIDE), letters.read(NARROW)
        return lettering.Page(short, CANVAS, (25, 1), texts, faces_, tuple(kept))

    return make


def test_letters_stand_where_they_are_counted(page, tmp_path):
    """The width of a line is asked of the font and not of the picture: they must agree."""
    made = page((0, 50, "FOR EVERY *LUNCH*"), shade=0)
    picture = drawn(tmp_path / "a", made, 0, 50, 10).astype(int) > 100
    rows, columns = np.flatnonzero(picture.any(axis=1)), np.flatnonzero(picture.any(axis=0))
    below = np.flatnonzero(picture[1000:].any(axis=0))
    counted = letters.read(NARROW).width("FOR EVERY LUNCH", 138)
    assert abs((below[-1] - below[0]) - counted) < 0.04 * counted
    assert abs((below[-1] + below[0]) / 2 - 540) < 12
    # Inside what the buttons of the applications leave.
    assert rows[0] >= STYLE.top and rows[-1] <= 1920 - STYLE.bottom
    assert columns[0] >= STYLE.side and columns[-1] <= 1080 - STYLE.side


def test_a_frame_is_the_same_in_whatever_segment_it_is(page, tmp_path):
    made = page((0, 40, "ONE"), (40, 75, "TWO"), (80, 100, "THREE"))
    whole = [drawn(tmp_path / f"w{at}", made, 0, 100, at) for at in (39, 40, 74, 77, 80)]
    parts = [
        drawn(tmp_path / f"p{at}", made, start, frames, at - start)
        for at, start, frames in (
            (39, 30, 10),
            (40, 40, 5),
            (74, 41, 59),
            (77, 76, 3),
            (80, 80, 20),
        )
    ]
    for one, other in zip(whole, parts, strict=True):
        assert (one == other).all()
    assert not (whole[0] == whole[1]).all() and not (whole[2] == whole[3]).all()
    # Where nothing of a changed word is seen, the segment is the one that was.
    changed = page((0, 40, "ONE"), (40, 75, "OTHER"), (80, 100, "THREE"))
    assert changed.segment(80, 20) == made.segment(80, 20)
    assert changed.segment(30, 20) != made.segment(30, 20)


def test_what_is_said_is_never_a_command(page):
    text = page((0, 9, r"{\pos(0,0)}*A* \N B")).segment(0, 9).text.splitlines()[-1]
    assert text.endswith(r"{\c&H1FD2FF&}A{\c&HFFFFFF&} /N B") and r"(/pos(0,0))" in text


# --- dividing the words -------------------------------------------------------------------------


def spoken(*texts, pause=0):
    return [
        Word(text=text, src_in=n * 100_000, src_out=n * 100_000 + 90_000, raw_in=0, raw_out=1)
        for n, text in enumerate(texts)
    ]


@pytest.mark.parametrize("seed", range(20))
def test_every_word_is_written_once(seed):
    order = random.Random(seed)
    words = spoken(
        *(
            "".join(order.choices("abcdefgh", k=order.randint(1, 11)))
            + order.choice(["", "", ",", "."])
            for _ in range(60)
        )
    )
    left = sorted(order.sample(range(60), 40))
    face, place = letters.read(NARROW), 700
    made = captions.divide(words, left, face, STYLE, place)
    assert [n for item in made for n in left if item.first <= n <= item.last] == left
    assert " ".join(item.text for item in made) == " ".join(words[n].text for n in left)
    assert all(a.last < b.first for a, b in itertools.pairwise(made))
    for item in made:
        assert face.width(item.text.upper(), 138) <= place or " " not in item.text


def test_a_screen_ends_where_the_thought_does():
    text = "They paid huge money. For every lunch, for every dinner. And we only rested"
    made = captions.divide(spoken(*text.split()), list(range(14)), letters.read(NARROW), STYLE, 860)
    assert [item.text for item in made] == [
        *("They paid huge money.", "For every lunch,", "for every dinner."),
        "And we only rested",
    ]


def test_capitals_leave_the_small_marks_out():
    assert captions.written("well, *3.5 km.* Yes!", upper=True) == "WELL *3.5 KM* YES!"
    # Without a colon it is not seen where somebody else begins to speak.
    assert captions.written("They say: no.", upper=True) == "THEY SAY: NO"
    assert captions.written("well, *yes.*", upper=False) == "well, *yes.*"


@pytest.mark.parametrize("seed", range(20))
def test_a_screen_is_seen_long_enough_where_there_is_time(seed):
    order = random.Random(seed)
    edges = [0, *sorted(order.sample(range(1, 400), 30)), 400]
    spans = [(a, b) for a, b in itertools.pairwise(edges)]
    made = captions.unhurried(spans, 14, 5)
    assert (made[0][0], made[-1][1]) == (0, 400)
    assert all(one[1] == other[0] and one[0] < one[1] for one, other in itertools.pairwise(made))
    # Nobody gives away what it needs itself, and nobody long enough before is short now.
    for (a, b), (first, last) in zip(spans, made, strict=True):
        assert last - first >= min(14, b - a)
    quick = [(0, 40), (40, 45), (45, 60), (70, 74), (90, 130)]
    assert captions.unhurried(quick, 14, 5) == [*((0, 35), (35, 46), (46, 60), (65, 79), (90, 130))]


# --- through the command line -------------------------------------------------------------------


@pytest.fixture
def film(talk, hear, tmp_path):  # noqa: F811
    one = talk(*CALL)
    hear(*HEARD)
    transcript = one("speech.transcribe")["transcript"]
    [sheet] = ProjectFolder(tmp_path / "project").load().sheets

    def file(value):
        path = tmp_path / "list.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def add(*pieces, hook=("They paid,", "*we did not*"), **options):
        names = ("first", "last", "begins", "ends")
        item = {
            "name": "one",
            "pieces": [dict(zip(names, piece, strict=True)) for piece in pieces],
            "hook": list(hook),
            "reason": "stands alone",
        }
        return one("shorts.add", transcript=transcript, sheet=sheet, shorts=file([item]), **options)

    return one, add, file, sheet


def test_a_moment_becomes_a_short(film, tmp_path):
    one, add, file, sheet = film
    # Words 0-10: One, two. Mm-hmm. Three mm four five Six Uh, oh Seven
    one("cuts.find_fillers", sheet=sheet)
    one("cuts.apply", sheet=sheet, seen=one("cuts.preview", sheet=sheet)["seen"])
    made = add((3, 7, "Three mm", "five six"), (10, 10, "seven", "Seven"))["shorts"][0]
    project = ProjectFolder(tmp_path / "project").load()
    short = project.sheets[made["sheet"]]
    assert (short.canvas.width, short.canvas.height, len(short.main)) == (1080, 1920, 2)
    assert made["unusual"] == "its length"
    told = one("captions.text", sheet=short.id)
    written = " ".join(line.split("s  ")[1] for line in told["screens"])
    assert written == "THREE MM FOUR FIVE SIX SEVEN"
    # What the film had cut is cut here too, and the film itself stays as it was.
    assert "Mm-hmm" not in written
    assert one("words.read", sheet=short.id, film=True)["lines"][0].startswith("0-2  cut:")
    before = [
        clip.model_dump() for clip in (project.clips[name] for name in project.sheets[sheet].main)
    ]
    one("sheet.cut", sheet=short.id, src_in=0, src_out=6, reason="x")
    after = ProjectFolder(tmp_path / "project").load()
    assert before == [after.clips[name].model_dump() for name in after.sheets[sheet].main]
    # The words are not those of the screens any more, and nothing is rendered so.
    assert one("render.start", sheet=short.id)["error"]["code"] == "other_words"
    assert one("shorts.write", shorts=file([{"sheet": short.id, "screens": []}]))["written"] == 1
    assert one("render.start", sheet=short.id)["ok"]


def test_a_short_ends_in_silence_after_a_whole_sentence(film, tmp_path):
    """The film keeps 0.18 s after a word. A short that stops there sounds cut in the word."""
    one, add, file, sheet = film

    def end(name):
        project = ProjectFolder(tmp_path / "project").load()
        clip = project.clips[project.sheets[name].main[-1]]
        return clip.src_in / TICKS + clip.out_frames / 25

    one("cuts.find_pauses", sheet=sheet, longer_than=300, keep_after=100, keep_before=100)
    one("cuts.apply", sheet=sheet, seen=one("cuts.preview", sheet=sheet)["seen"])
    # "One, two." ends at 2.0 and is silent to 2.5; the next voice is not let in.
    made = add((0, 1, "One", "two"))["shorts"][0]
    assert 2.35 <= end(made["sheet"]) <= 2.45 and made["then"].startswith("Mm-hmm. Three")
    assert "doubt" not in made and made["seconds"] > 2.3
    assert one("project.show")["warnings"] == []
    # "five Six" has no mark at its end, and says so.
    made = add((6, 7, "five", "six"))["shorts"][0]
    assert "the last sentence is not over" in made["doubt"] and made["then"].startswith("Uh, oh")
    screens = [{"first": 6, "last": 7, "text": "*Five, six.*"}]
    changed = one("shorts.write", shorts=file([{"sheet": made["sheet"], "screens": screens}]))
    assert "loose" not in changed
    # Whatever is cut off the end, it goes to the silence again.
    one("sheet.cut", sheet=made["sheet"], src_in=9.85, src_out=12, reason="x")
    assert end(made["sheet"]) < 9.9
    one("shorts.write", shorts=file([{"sheet": made["sheet"], "reason": "y"}]))
    assert end(made["sheet"]) > 10.1
    # A sentence cut off the end takes its captions with it.
    whole = add((0, 1, "One", "two"), (10, 10, "seven", "seven"))["shorts"][0]["sheet"]
    one("sheet.cut", sheet=whole, src_in=11.5, src_out=15.2, reason="x")
    assert one("shorts.write", shorts=file([{"sheet": whole, "reason": "y"}]))["ok"]
    assert len(one("captions.text", sheet=whole)["screens"]) == 1


@pytest.mark.parametrize(
    ("piece", "problem"),
    [
        ((3, 7, "One", "six"), "does not begin so"),
        ((3, 7, "three", "seven"), "does not end so"),
        ((7, 3, "six", "three"), "the first one first"),
        ((3, 99, "three", "six"), "numbered from 0 to 10"),
    ],
)
def test_wrong_numbers_are_refused(film, piece, problem):
    _one, add, _file, _sheet = film
    error = add(piece)["error"]
    assert error["code"] == "not_the_words" and problem in error["message"]


def test_what_does_not_fit_is_refused_before_it_is_rendered(film):
    one, add, file, _sheet = film
    error = add((3, 7, "three", "six"), hook=["A line that is much too long for it"])["error"]
    assert error["code"] == "does_not_fit" and "pixels wide" in error["message"]
    short = add((3, 7, "three", "six"))["shorts"][0]["sheet"]
    for text, problem in (("\u4e2d", "the font has no"), ("so " * 20, "pixels wide")):
        screens = [{"first": 3, "last": 7, "text": text}]
        error = one("shorts.write", shorts=file([{"sheet": short, "screens": screens}]))["error"]
        assert error["code"] == "does_not_fit" and problem in error["message"]
    # A word that is heard and not written is not passed over in silence.
    screens = [{"first": 3, "last": 5, "text": "Three"}]
    error = one("shorts.write", shorts=file([{"sheet": short, "screens": screens}]))["error"]
    assert (error["code"], [item["word"] for item in error["details"]]) == ("other_words", [6, 7])
    screens.append({"first": 6, "last": 7, "text": ""})
    assert one("shorts.write", shorts=file([{"sheet": short, "screens": screens}]))["ok"]
    # One is changed without the others; what it takes words from is divided again by hand.
    screens = [{"first": 6, "last": 7, "text": "*five: six,*"}]
    assert one("shorts.write", shorts=file([{"sheet": short, "screens": screens}]))["ok"]
    told = one("captions.text", sheet=short)["screens"]
    assert [line.split("s  ")[1] for line in told] == [
        "THREE   (heard: Three mm four)",
        "*FIVE: SIX*",
    ]


def test_the_look_is_changed_for_one_or_for_all(film, tmp_path):
    one, add, _file, _sheet = film
    names = [add((3, 7, "three", "six"))["shorts"][0]["sheet"] for _ in range(2)]
    assert one("shorts.style", sheets=names[0], accent="#3fe0d0")["changed"] == 1
    font = tmp_path / "other.ttf"
    font.write_bytes(WIDE)
    one("shorts.style", captions_font=font, captions_size=60, captions_letters="as_written")
    looks = {
        s.sheet_id: s.style for s in ProjectFolder(tmp_path / "project").load().shorts.values()
    }
    assert [looks[name].accent for name in names] == ["#3fe0d0", "#ffd21f"]
    assert all((s.captions.size, s.captions.upper) == (60, False) for s in looks.values())
    assert one("shorts.style", captions_size=300)["error"]["code"] == "does_not_fit"
    font.write_text("no font")
    assert one("shorts.style", hook_font=font)["error"]["code"] == "not_a_font"


@pytest.fixture
def no_faces(monkeypatch):
    monkeypatch.setattr(models, "find_faces", lambda: Path("nowhere"))
    monkeypatch.setattr(faces, "_finder", lambda _model: lambda _picture: [])


def test_one_line_approves_what_is_ticked(film, no_faces, capsys):
    one, add, file, sheet = film
    names = [add((3, 7, "three", "six"))["shorts"][0]["sheet"] for _ in range(2)]
    assert one("review.shorts")["error"]["code"] == "no_draft"
    seen = [f"{name}:{one('render.start', sheet=name)['seen']}" for name in names]
    page = Path(one("review.shorts", language="ru")["page"]).read_text(encoding="utf-8")
    assert all(f'value="{item}"' in page for item in seen)
    assert shorts_page.labels("ru")["title"] in page and shorts_page.ENGLISH["title"] not in page
    line = html.unescape(page.split("data-line='")[1].split("'")[0])
    assert one("shorts.approve", seen=seen[0], agent="helper")["error"]["code"] == "not_a_person"
    assert one("render.final", sheet=names[0])["error"]["code"] == "not_approved"
    assert cli.main(app.build(), shlex.split(line + ",".join(seen))[1:]) == 0
    capsys.readouterr()
    shown = {item["id"]: item["approved"] for item in one("project.show")["sheets"]}
    assert shown == {names[0]: True, names[1]: True, sheet: False}
    # Another word is another film.
    one("shorts.write", shorts=file([{"sheet": names[0], "hook": ["Other"]}]))
    assert one("render.final", sheet=names[0])["error"]["code"] == "not_approved"
    assert one("shorts.approve", seen=seen[0])["error"]["code"] == "not_seen"


def test_every_label_has_its_translation():
    russian = shorts_page.labels("ru")
    assert list(russian) == list(shorts_page.ENGLISH)
    for name, label in shorts_page.ENGLISH.items():
        assert russian[name].count("{}") == label.count("{}") and not russian[name].isascii()


# --- what was there before ----------------------------------------------------------------------


def test_a_film_without_words_is_what_it_was(monkeypatch):
    """Approvals and rendered segments from before there were shorts still hold."""
    project = sample()
    project.scenes["scene_1"].windows[0].retouch = 0
    assert approvals.digest(project, project.sheets["sheet_main"]) == (
        "4482f7da06d999bb76d3f47c032ea03720b8b601f406e2c0c306c5e55b5878c9"
    )
    seen = []
    monkeypatch.setattr(cache, "key_of", lambda parts: seen.append(parts) or "key")
    clip = project.clips["clip_a"]
    source = segments.Source("name", Path("a.mov"), None)
    plain = segments.Segment(source, clip, 0, (30, 1), Canvas(width=64, height=36))
    segments.key(plain)
    assert set(seen[0]) == {
        *("version", "source", "inputs", "graph", "encoding", "frames", "ffmpeg", "encoder")
    }
    assert "ass=" not in seen[0]["graph"]


def test_an_upright_film_is_not_made_narrow():
    assert smaller(CANVAS, 1080) == CANVAS
    assert smaller(CANVAS, 720) == Canvas(width=720, height=1280)
    assert smaller(Canvas(width=2560, height=1440), 1080) == Canvas(width=1920, height=1080)


# --- faces --------------------------------------------------------------------------------------


def test_the_answer_of_the_model_becomes_boxes():
    out = {}
    for step in (8, 16, 32):
        cells = (640 // step) ** 2
        out |= {f"{name}_{step}": np.zeros((1, cells, 1), np.float32) for name in ("cls", "obj")}
        out[f"bbox_{step}"] = np.zeros((1, cells, 4), np.float32)
    # Row 10, column 5 of the squares of 16 pixels, and nearly the same face from its neighbour.
    for place, sure in ((10 * 40 + 5, 0.9), (10 * 40 + 6, 0.8), (0, 0.5)):
        out["cls_16"][0, place] = out["obj_16"][0, place] = sure
        out["bbox_16"][0, place] = (0.5, 0.5, np.log(4), np.log(5))
    [(sure, box)] = faces.decode(out)
    assert sure == pytest.approx(0.9) and box == pytest.approx((56, 128, 120, 208))


def test_letters_on_a_face_and_a_face_in_two(film, monkeypatch, tmp_path):
    one, add, file, _sheet = film
    short = add((3, 7, "three", "six"))["shorts"][0]["sheet"]
    place = {"x": 0, "y": 480, "width": 1080, "height": 1080}
    windows = [{"source": {"x": 0, "y": 0, "width": 64, "height": 64}, "place": place}]
    one("scene.add", sheet=short, src_in=0, windows=file(windows))
    monkeypatch.setattr(models, "find_faces", lambda: Path("nowhere"))

    def there(*box):
        """A face, in pixels of the recording, which is 64 by 64 and is looked at tenfold."""
        monkeypatch.setattr(faces, "_finder", lambda _m: lambda _p: [tuple(e * 10 for e in box)])
        # Another face in the same picture is not found without looking again.
        shutil.rmtree(paths.cache_dir() / "faces", ignore_errors=True)
        found = one("review.faces", sheet=short)["found"]
        return {item["problem"] for item in found}

    # A pixel of the recording is 17 of the film: the captions begin at row 1483, the 59th.
    assert there(20, 10, 44, 40) == set()
    assert there(20, 30, 44, 64) == {"captions on a face"}
    one("shorts.style", top=560)
    assert there(20, 10, 44, 40) == {"hook on a face"}
    one("shorts.style", top=206)
    scene = next(iter(ProjectFolder(tmp_path / "project").load().scenes))
    one("scene.remove", scene=scene)
    windows[0]["source"] |= {"x": 30, "width": 34}
    one("scene.add", sheet=short, src_in=0, windows=file(windows))
    assert there(20, 10, 44, 40) == {"a window cuts a face"}


def test_skin_is_evened_out_for_one_person_only(cadrika, tmp_path, monkeypatch):
    """Two halves of the same spotted skin: one is asked for, and there only where the face is."""
    film = tmp_path / "skin.mp4"
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-f", "lavfi"),
            *("-i", "color=0xd8a080:s=640x360:r=25:d=2,noise=alls=14:allf=t"),
            *("-f", "lavfi", "-i", "anullsrc=r=48000", "-t", "2", "-c:v", "libx264", "-qp", "8"),
            *("-pix_fmt", "yuv420p", "-c:a", "aac", film),
        ]
    )
    cadrika("project.create", name="two")
    assert cadrika("media.add", path=film)["ok"]
    cadrika("sheet.append")
    halves = [{"x": x, "y": 0, "width": 320, "height": 360} for x in (0, 320)]
    windows = tmp_path / "windows.json"
    windows.write_text(json.dumps([{"source": half, "place": half} for half in halves]))
    cadrika("scene.add", src_in=0, windows=windows)
    monkeypatch.setattr(models, "find_faces", lambda: Path("nowhere"))
    # A face in each half: from 100 to 220 across, from 80 to 240 down.
    there = [(100, 80, 220, 240), (420, 80, 540, 240)]
    monkeypatch.setattr(faces, "_finder", lambda _model: lambda _picture: there)

    def spots(*box):
        raw = video_lab.run(
            [
                *(*video_lab.FFMPEG, "-i", cadrika("render.start")["file"], "-frames:v", "1"),
                *("-f", "rawvideo", "-pix_fmt", "gray", "-"),
            ]
        )
        left, top, right, bottom = box
        picture = np.frombuffer(raw, np.uint8).reshape(360, 640)
        return picture[top:bottom, left:right].std()

    face, other, corner = (440, 110, 520, 210), (120, 110, 200, 210), (580, 290, 636, 350)
    before = [spots(*box) for box in (face, other, corner)]
    assert cadrika("scene.retouch", window=3, strength=9)["error"]["code"] == "bad_arguments"
    assert cadrika("scene.retouch", window=2, strength=80)["scenes"] == 1
    after = [spots(*box) for box in (face, other, corner)]
    assert after[0] < 0.7 * before[0]
    assert after[1:] == pytest.approx(before[1:], rel=0.05)


def test_a_face_that_is_not_seen_for_a_moment_is_where_it_was():
    scene = sample().scenes["scene_1"].model_copy(deep=True)
    whole = Box(x=0, y=0, width=1000, height=1000)
    scene.windows = [Window(media_id="m", source=whole, place=whole, retouch=50)]
    found = [
        *(faces.Face(n * TICKS, (100 + 10 * n, 100, 200 + 10 * n, 200)) for n in range(4)),
        faces.Face(TICKS, (600, 100, 700, 200)),
    ]
    [ovals] = faces.ovals(found, scene, 0, 4 * TICKS)
    # One that moved is one, and somebody else beside is another.
    assert len(ovals) == 2 and ovals[0][0] < 100 < 230 < ovals[0][2] < 600
    assert faces.ovals(found, scene, 5 * TICKS, 6 * TICKS) != ((),)
    assert faces.ovals(found, scene, 9 * TICKS, 10 * TICKS) == ((),)
    scene.windows[0].retouch = 0
    assert faces.ovals(found, scene, 0, 4 * TICKS) == ((),)


def test_a_blurred_background_has_the_shape_of_the_film():
    project = sample()
    scene = project.scenes["scene_1"].model_copy(
        update={
            "windows": [
                Window(
                    media_id="m",
                    source=Box(x=0, y=0, width=8, height=8),
                    place=Box(x=0, y=0, width=8, height=8),
                )
            ]
        }
    )
    for canvas, small in (
        (CANVAS, "scale=90:160"),
        (Canvas(width=1920, height=1080), "scale=160:90"),
    ):
        over = layers.Layers((), scene, 0, 10, None, canvas)
        assert small in "".join(layers.lines(over, "a", "b", "c", (64, 36), canvas, (30, 1)))


def test_screens_go_by_the_words():
    assert Screen(first=1, last=1, text="").text == ""
    assert TICKS == 240_000
