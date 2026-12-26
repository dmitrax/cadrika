"""The thinnest way through every layer: project, file, two pieces, film."""

import json

import pytest
import video_lab

from cadrika import app
from cadrika.adapters import cli


@pytest.fixture
def cadrika(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CADRIKA_HOME", str(tmp_path / "home"))
    service = app.build()

    def call(tool, **arguments):
        words = [word for key, value in arguments.items() for word in (f"--{key}", str(value))]
        code = cli.main(service, [tool, "--project", str(tmp_path / "project"), *words])
        answer = json.loads(capsys.readouterr().out)
        assert answer["ok"] is (code == 0)
        return answer

    return call


@pytest.mark.parametrize(("rate", "frame"), [("30", 8000), ("30000/1001", 8008)])
def test_two_pieces_become_a_film(cadrika, tmp_path, rate, frame):
    film = video_lab.numbered(tmp_path / "film.mp4", rate, 6)
    assert cadrika("project.create", name="demo")["ok"]
    assert cadrika("media.add", path=film)["ok"]
    for first, last in ((100, 161), (7, 40)):
        answer = cadrika(
            "sheet.append", **{"src-in": f"{first * frame}t", "src-out": f"{last * frame}t"}
        )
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
    assert cadrika("render.start")["error"]["code"] == "empty_sheet"
