"""The thinnest way through every layer: project, file, two pieces, film."""

import pytest
import video_lab


@pytest.mark.parametrize(("rate", "frame"), [("30", 8000), ("30000/1001", 8008)])
def test_two_pieces_become_a_film(cadrika, films, rate, frame):
    assert cadrika("project.create", name="demo")["ok"]
    assert cadrika("media.add", path=films(rate))["ok"]
    for first, last in ((100, 161), (7, 40)):
        answer = cadrika("sheet.append", src_in=f"{first * frame}t", src_out=f"{last * frame}t")
        assert answer["clip"]["out_frames"] == last - first
    answer = cadrika("render.start")
    assert answer["frames"] == 94
    assert video_lab.numbers(answer["file"]) == [*range(100, 161), *range(7, 40)]


def test_errors_are_answers(cadrika):
    assert cadrika("project.show")["error"]["code"] == "no_project"
    assert cadrika("project.create", name="demo")["ok"]
    assert cadrika("project.create", name="demo")["error"]["code"] == "project_exists"
    assert cadrika("media.add", path="nowhere.mp4")["error"]["code"] == "no_file"
    assert cadrika("media.add")["error"]["details"][0]["argument"] == "path"
    refused = cadrika("render.start")["error"]
    assert refused["code"] == "not_renderable"
    assert refused["details"][0]["code"] == "empty_sheet"
