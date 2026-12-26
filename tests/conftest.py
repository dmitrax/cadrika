import json

import pytest
import video_lab

from cadrika import app
from cadrika.adapters import cli
from cadrika.platform.tools import find_tools


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Each test has its own machine, but the ffmpeg of this one.

    Without ffmpeg the tests fail: a skipped render test looks like a passed one.
    """
    monkeypatch.setenv("CADRIKA_FFMPEG", str(find_tools().ffmpeg.parent))
    monkeypatch.setenv("CADRIKA_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def cadrika(tmp_path, capsys):
    """The command line, run in this process: a tool and its arguments in, its answer out."""
    service = app.build()
    menu = service.menu()
    jobs = {tool["name"] for tool in menu if tool["is_job"]}
    of_a_project = {tool["name"] for tool in menu if tool["needs_project"]}

    def call(tool, **arguments):
        words = [tool]
        if tool in of_a_project:
            words += ["--project", str(tmp_path / "project")]
        if tool in jobs:
            arguments = {"wait": True, **arguments}
        for key, value in arguments.items():
            name = f"--{key.replace('_', '-')}"
            if value is not False:
                words += [name] if value is True else [name, str(value)]
        code = cli.main(service, words)
        answer = json.loads(capsys.readouterr().out)
        assert answer["ok"] is (code == 0)
        return answer

    return call


@pytest.fixture(scope="session")
def films(tmp_path_factory):
    """Numbered films by rate, made once."""
    folder = tmp_path_factory.mktemp("films")
    made = {}

    def film(rate="30", seconds=6):
        if (rate, seconds) not in made:
            name = f"film-{rate.replace('/', '-')}-{seconds}.mp4"
            made[rate, seconds] = video_lab.numbered(folder / name, rate, seconds)
        return made[rate, seconds]

    return film
