import json
import math
import random
import wave
from array import array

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


RATE = 16_000


def sound(*pieces, seed=1):
    """Noise by pieces: seconds and dB of full scale, None for digital silence."""
    order = random.Random(seed)
    samples = array("h")
    for seconds, level in pieces:
        peak = 0 if level is None else 32768 * 10 ** (level / 20) * math.sqrt(3)
        samples.extend(
            max(-32768, min(32767, round(order.uniform(-peak, peak))))
            for _ in range(round(seconds * RATE))
        )
    return samples


def write(path, samples):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.tobytes())
    return path


@pytest.fixture
def talk(cadrika, tmp_path):
    """A recording with the given sound, in a project and whole on the sheet."""

    def start(*pieces):
        voice = write(tmp_path / "talk.wav", sound(*pieces))
        film = tmp_path / "talk.mp4"
        seconds = sum(length for length, _level in pieces)
        video_lab.run(
            [
                *(*video_lab.FFMPEG, "-f", "lavfi"),
                *("-i", f"color=black:s=64x64:r=25:d={seconds}"),
                *("-i", voice, "-c:v", "libx264", "-preset", "ultrafast", "-ar", "48000"),
                *("-c:a", "aac", "-aac_coder", "fast", "-b:a", "96k", film),
            ]
        )
        cadrika("project.create", name="talk")
        assert cadrika("media.add", path=film)["ok"]
        cadrika("sheet.append")
        return cadrika

    return start
