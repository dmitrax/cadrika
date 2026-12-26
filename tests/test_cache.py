"""A segment is rendered once, until something that shapes its bytes changes."""

import os

import pytest
import video_lab

from cadrika.render import cache, segments
from cadrika.store.folder import Call, ProjectFolder


@pytest.fixture
def three(cadrika, films):
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films())
    for first in (0, 1, 2):
        cadrika("sheet.append", src_in=first, src_out=first + 1)

    def render():
        answer = cadrika("render.start")
        assert answer["ok"], answer
        return answer

    return render


def counts(answer):
    return answer["segments"]["rendered"], answer["segments"]["reused"]


def edit_clip(tmp_path, number, **changes):
    def edit(project):
        sheet = next(iter(project.sheets.values()))
        clip = project.clips[sheet.main[number]]
        for name, value in changes.items():
            setattr(clip, name, value)
        return {}

    ProjectFolder(tmp_path / "project").commit(edit, Call("test"))


def test_only_a_changed_clip_is_rendered(three, tmp_path):
    first = three()
    assert counts(first) == (3, 0)
    assert video_lab.numbers(first["file"]) == list(range(90))
    assert counts(three()) == (0, 3)
    edit_clip(tmp_path, 1, out_frames=20)
    second = three()
    assert counts(second) == (1, 2)
    assert video_lab.numbers(second["file"]) == [*range(50), *range(60, 90)]


def test_a_damaged_segment_is_rendered_again(three):
    three()
    victim = sorted(cache.folder().glob("*/*.mov"))[1]
    data = bytearray(victim.read_bytes())
    data[len(data) // 2] ^= 1
    victim.write_bytes(data)
    answer = three()
    assert counts(answer) == (1, 2)
    assert video_lab.numbers(answer["file"]) == list(range(90))


def test_another_ffmpeg_or_encoder_empties_the_cache(three, monkeypatch):
    three()
    monkeypatch.setattr(segments, "fingerprint", lambda _tools, _rate: "another x264")
    assert counts(three()) == (3, 0)


def test_nothing_is_left_beside_the_segments(three):
    three()
    kinds = sorted(path.suffix for path in cache.folder().rglob("*") if path.is_file())
    assert kinds == [".json"] * 3 + [".mov"] * 3


def test_a_failed_segment_leaves_its_graph_in_the_answer_and_no_film(
    cadrika, three, tmp_path, monkeypatch
):
    graph = segments.graph
    monkeypatch.setattr(
        segments, "graph", lambda segment: graph(segment).replace("end_frame=30", "end_frame=29")
    )
    answer = cadrika("render.start")
    assert answer["error"]["code"] == "bad_segment"
    assert "29 frames, not 30" in answer["error"]["message"]
    assert "end_frame=29" in answer["error"]["details"][0]["graph"]
    assert not list((tmp_path / "project" / "renders").glob("*"))
    assert not [path for path in cache.folder().rglob("*") if path.is_file()]


def test_a_changed_original_is_not_rendered(cadrika, films, tmp_path):
    film = tmp_path / "film.mp4"
    film.write_bytes(films().read_bytes())
    cadrika("project.create", name="demo")
    cadrika("media.add", path=film)
    cadrika("sheet.append", src_in=3, src_out=5)
    film.write_bytes(film.read_bytes()[: film.stat().st_size // 2])
    answer = cadrika("render.start")
    assert answer["error"]["code"] == "media_missing"
    assert "media.locate" in answer["error"]["hint"]


def test_the_oldest_go_first_and_the_used_stay(home):
    files = []
    for number in range(4):
        path = cache.folder() / "aa" / f"{number}.mov"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"0" * 10)
        path.with_suffix(".json").write_text("{}")
        os.utime(path, (number, number))
        files.append(path)
    cache.trim({files[0]}, limit=20)
    assert [path.exists() for path in files] == [True, False, False, True]
    assert not files[1].with_suffix(".json").exists()
