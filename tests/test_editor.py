"""The editor: a frame that is the frame of the film, and a door that opens for one window."""

import asyncio
import json
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import video_lab
from test_shorts import film  # noqa: F401 - a fixture
from test_speech import hear  # noqa: F401 - the fixture of that fixture

from cadrika import app
from cadrika.adapters import web
from cadrika.platform import models, window
from cadrika.render import faces, layers, segments
from cadrika.render.sheets import FINAL, plan
from cadrika.store.folder import ProjectFolder

HOST = f"{web.HOST}:8000"


# --- a frame ------------------------------------------------------------------------------------


@pytest.fixture
def short(film, tmp_path, monkeypatch):  # noqa: F811
    """A short of two windows over noise the colour of skin, with a face in each."""
    one, add, file, _sheet = film
    name = add((3, 7, "three", "six"))["shorts"][0]["sheet"]
    picture = tmp_path / "skin.mp4"
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-f", "lavfi", "-i"),
            "color=0xd8a080:s=640x360:r=25:d=16,noise=alls=14:allf=t",
            *("-c:v", "libx264", "-preset", "ultrafast", "-qp", "8", "-pix_fmt", "yuv420p"),
            picture,
        ]
    )
    source = app.library.source

    def drawn(media, folder, monitor):
        return replace(source(media, folder, monitor), video=picture, identity="skin")

    project = tmp_path / "project" / "project.json"
    text = json.loads(project.read_text(encoding="utf-8"))
    [media] = text["media"].values()
    media["video"] |= {"width": 640, "height": 360}
    project.write_text(json.dumps(text), encoding="utf-8")
    (tmp_path / "project" / "journal.jsonl").unlink()
    windows = [
        {
            "source": {"x": x, "y": 0, "width": 320, "height": 160},
            "place": {"x": 0, "y": y, "width": 1080, "height": 540},
        }
        for x, y in ((0, 486), (320, 1030))
    ]
    assert one("scene.add", sheet=name, src_in=0, windows=file(windows))["ok"]
    looked = []
    there = [(100, 20, 220, 140), (420, 20, 540, 140)]
    monkeypatch.setattr(models, "find_faces", lambda: Path("nowhere"))
    monkeypatch.setattr(faces, "_finder", lambda _m: lambda _p: looked.append(1) or there)
    monkeypatch.setattr(app.library, "source", drawn)
    return app.build(), tmp_path / "project", name, drawn, looked


def show(service, folder, name, **asked):
    return service.call("frame.show", {"sheet": name, **asked}, channel="test", folder=folder)


def colours(raw, *, full):
    """Red, green and blue by the formula of the old matrix. ffmpeg has other code for this on
    every processor, and what two of them give is further apart than what is compared here."""
    wide, high = 1080, 1920
    numbers = np.frombuffer(raw, np.uint8).astype(float)
    light = numbers[: wide * high].reshape(high, wide)
    tints = numbers[wide * high :].reshape(2, high // 2, wide // 2) - 128
    blue, red = tints.repeat(2, axis=1).repeat(2, axis=2)
    if not full:
        light, blue, red = (light - 16) * 255 / 219, blue * 255 / 224, red * 255 / 224
    made = (light + 1.402 * red, light - 0.344136 * blue - 0.714136 * red, light + 1.772 * blue)
    return np.stack(made, axis=-1).round().clip(0, 255).astype(int)


def pixels(file):
    """Of a JPEG, as it is written in the file."""
    raw = ["-pix_fmt", "yuvj420p", "-f", "rawvideo", "-"]
    return colours(video_lab.run([*video_lab.FFMPEG, "-i", file, *raw]), full=True)


class Context:
    def __init__(self, folder):
        self.folder = folder

    def progress(self, *_numbers):
        pass

    def cancelled(self):
        return False

    def started(self, _pid):
        pass


def of_the_film(folder, name, sources, at, tmp_path):
    """The same frame out of the graph of the film, before it is encoded."""
    project = ProjectFolder(folder).load()
    planned = plan(project, project.sheets[name], sources, Context(folder), FINAL)
    segment = next(item for item in reversed(planned) if item.out_start <= at)
    beside = tmp_path / f"letters-{at}"
    segment.lettering.lay(beside)
    inside = at - segment.out_start
    graph = segments.graph(segment).removesuffix("[v]\n")
    raw = subprocess.run(
        [
            *(*video_lab.FFMPEG, *map(str, segments.inputs(segment, segment.source.video, None))),
            *("-filter_complex", f"{graph},select=eq(n\\,{inside})[v]", "-map", "[v]"),
            *("-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"),
        ],
        cwd=beside,
        capture_output=True,
        check=True,
    ).stdout
    return colours(raw, full=False)


@pytest.mark.parametrize("at", [0, 40, 97])
def test_a_frame_is_the_frame_of_the_film(short, tmp_path, at):
    service, folder, name, sources, _looked = short
    looks = {"shade": 70, "captions_size": 90, "accent": "#3fe0d0", "retouch": [30, 80]}
    asked = pixels(show(service, folder, name, at=at, **looks)["file"])
    for window_, strength in enumerate(looks.pop("retouch"), 1):
        service.call(
            *("scene.retouch", {"sheet": name, "window": window_, "strength": strength}),
            **{"channel": "test", "folder": folder},
        )
    job = service.call("shorts.style", looks, channel="test", folder=folder)["job"]
    service.finish(job)
    film_ = of_the_film(folder, name, sources, at, tmp_path)
    away = np.abs(asked - film_)
    # What is left is JPEG: about nothing on the whole, a little at the edges of letters.
    assert away.mean() < 1.5
    assert np.percentile(away, 99) < 9


def test_a_look_that_is_only_tried_changes_nothing(short):
    service, folder, name, _sources, looked = short
    before = (folder / "project.json").read_bytes()
    plain = show(service, folder, name, at=10)["file"]
    assert not looked
    even = show(service, folder, name, at=10, retouch=[0, 100])["file"]
    seen = len(looked)
    assert seen and even != plain
    one, other = pixels(plain), pixels(even)
    # The first window is somebody else, and nobody asked for them.
    assert np.abs(one[500:1000] - other[500:1000]).mean() < 0.5
    assert other[1200:1300, 420:660, 1].std() < 0.8 * one[1200:1300, 420:660, 1].std()
    show(service, folder, name, at=60, retouch=[50, 50])
    assert len(looked) == seen, "the faces of a clip are looked for once"
    assert (folder / "project.json").read_bytes() == before
    small = show(service, folder, name, at=10, small=True)["file"]
    assert Path(small).stat().st_size < Path(plain).stat().st_size


@pytest.mark.parametrize(
    ("asked", "code"),
    [
        ({"at": 10**6}, "bad_arguments"),
        ({"at": 0, "captions_size": 400}, "does_not_fit"),
        ({"at": 0, "retouch": [0, 101]}, "bad_arguments"),
    ],
)
def test_a_frame_that_cannot_be(short, asked, code):
    service, folder, name, _sources, _looked = short
    with pytest.raises(web.CadrikaError) as caught:
        show(service, folder, name, **asked)
    assert caught.value.code == code


@pytest.mark.parametrize("space", ["smpte170m", "bt709"])
def test_a_colour_of_letters_is_the_same_on_any_picture(short, tmp_path, space):
    """Which numbers a colour becomes is another thing in a film of high definition."""
    service, folder, name, _sources, _looked = short
    picture = tmp_path / "skin.mp4"
    marked = tmp_path / "marked.mp4"
    marks = ["-colorspace", space, "-color_primaries", space, "-color_trc", space]
    video_lab.run(
        [
            *(*video_lab.FFMPEG, "-i", picture, "-t", "8", "-vf", f"setparams=colorspace={space}"),
            *("-c:v", "libx264", "-preset", "ultrafast", *marks, marked),
        ]
    )
    marked.replace(picture)
    layers.colours.cache_clear()
    assert layers.matrix(picture) == space
    letters = pixels(show(service, folder, name, at=5, color="#ffd21f", shade=0)["file"])
    layers.colours.cache_clear()
    yellow = letters[200:480][(letters[200:480, :, 0] > 240) & (letters[200:480, :, 2] < 90)]
    assert np.median(yellow, axis=0) == pytest.approx((255, 210, 31), abs=4)


# --- the door -----------------------------------------------------------------------------------


class Page:
    """What a browser sends, without a browser."""

    def __init__(self, service, folder, theme=None):
        self.drafts = web.Drafts(service, folder)
        inside = web.application(service, folder, theme, self.drafts)
        self.app = web.Doorkeeper(inside, 8000, "the-key")
        self.cookie = f"{web.COOKIE}=the-key"

    def ask(self, path, body=None, **headers):
        sent = {"host": HOST, "cookie": self.cookie, "content-type": "application/json"}
        sent |= {name.replace("_", "-"): value for name, value in headers.items()}
        path, _, query = path.partition("?")
        scope = {
            **{"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1"},
            **{"method": "GET" if body is None else "POST", "scheme": "http", "root_path": ""},
            **{"path": path, "raw_path": path.encode(), "query_string": query.encode()},
            "headers": [(name.encode(), value.encode()) for name, value in sent.items() if value],
            **{"client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8000)},
        }
        told = {"body": b""}
        data = body if isinstance(body, bytes) else json.dumps(body).encode()

        given = iter([{"type": "http.request", "body": data, "more_body": False}])

        async def receive():
            if message := next(given, None):
                return message
            # The browser stays and says nothing more.
            await asyncio.Event().wait()

        async def send(message):
            if message["type"] == "http.response.start":
                told["status"] = message["status"]
                told["headers"] = {k.decode(): v.decode() for k, v in message["headers"]}
            told["body"] += message.get("body", b"")

        asyncio.run(self.app(scope, receive, send))
        return told


@pytest.fixture
def page(short):
    service, folder, name, _sources, _looked = short
    made = Page(service, folder)
    yield made, name
    made.drafts.stop()


def test_the_door_opens_for_the_window_that_was_opened(page):
    made, _name = page
    assert made.ask("/")["status"] == 200
    assert made.ask("/state", cookie="")["status"] == 403
    assert made.ask("/state", cookie=f"{web.COOKIE}=another")["status"] == 403
    opened = made.ask("/?key=the-key", cookie="")
    assert opened["status"] == 303
    assert "HttpOnly" in opened["headers"]["set-cookie"]
    assert "samesite=strict" in opened["headers"]["set-cookie"].lower()
    assert made.ask("/?key=another", cookie="")["status"] == 403
    # The key is for the first page alone.
    assert made.ask("/state?key=the-key", cookie="")["status"] == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.test"},
        {"host": "evil.test:8000"},
        {"host": "localhost:8000"},
        {"host": "127.0.0.1:9000"},
        {"origin": "http://evil.test"},
        {"origin": "null"},
    ],
)
def test_another_page_is_not_let_in(page, headers):
    made, _name = page
    assert made.ask("/state", **headers)["status"] == 403


def test_the_page_changes_only_what_it_may(page):
    made, name = page
    seen = made.ask("/state")
    approve = {"tool": "shorts.approve", "sheet": name, "arguments": {"seen": [f"{name}:0"]}}
    for tool in ("shorts.approve", "sheet.approve", "cache.clear", "mask.add", None):
        refused = made.ask("/edit", {**approve, "tool": tool})
        assert (refused["status"], json.loads(refused["body"])["code"]) == (409, "no_tool")
    for body in (b"no json", b"[1]"):
        assert made.ask("/edit", body)["status"] == 409
    style = {"tool": "shorts.style", "sheet": name, "arguments": {"shade": 5}}
    # A form of another page can send text, and never JSON by its name.
    assert made.ask("/edit", style, content_type="text/plain")["status"] == 409
    assert made.ask("/state")["body"] == seen["body"]


def test_a_change_is_one_edit_and_makes_a_new_film(page, monkeypatch):
    made, name = page
    monkeypatch.setattr(web, "REST", 0.0)
    before = json.loads(made.ask("/state")["body"])
    [short_] = before["shorts"]
    assert (short_["film"], short_["draft"]) == (None, {})
    assert made.ask(f"/film/{name}")["status"] == 404
    style = {"tool": "shorts.style", "sheet": name, "arguments": {"shade": 5, "sheets": ["x"]}}
    assert made.ask("/edit", style)["status"] == 200
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        state = json.loads(made.ask("/state")["body"])
        [short_] = state["shorts"]
        assert "failed" not in short_["draft"]
        if short_["draft_is_now"] and not short_["draft"]:
            break
        time.sleep(0.2)
    assert short_["draft_is_now"] and short_["look"]["shade"] == 5
    assert state["revision"] == before["revision"] + 1
    part = made.ask(f"/film/{name}", range="bytes=0-9")
    assert (part["status"], len(part["body"])) == (206, 10)
    # The place of a film on the disk is nobody's business.
    assert "/" not in short_["film"] and "\\" not in short_["film"]
    refused = made.ask("/frame", {"sheet": name, "at": 0, "captions_size": 400})
    assert json.loads(refused["body"])["code"] == "does_not_fit"
    drawn = made.ask("/frame", {"sheet": name, "at": 0})
    assert drawn["body"][:2] == b"\xff\xd8" and drawn["headers"]["content-type"] == "image/jpeg"


def test_a_look_of_the_machine_stays_in_its_folder(short, tmp_path):
    service, folder, *_rest = short
    theme = tmp_path / "theme"
    assert Page(service, folder, theme).ask("/theme/theme.css")["status"] == 200
    theme.mkdir()
    (theme / "theme.css").write_text(":root{--bg:red}", encoding="utf-8")
    (tmp_path / "secret.css").write_text("secret", encoding="utf-8")
    made = Page(service, folder, theme)
    assert made.ask("/theme/theme.css")["body"] == b":root{--bg:red}"
    for path in ("../secret.css", "/../secret.css", str(tmp_path / "secret.css")):
        assert b"secret" not in made.ask(f"/theme/{path}")["body"]


def test_the_labels_are_in_both_languages():
    russian = web.labels("ru-RU,ru;q=0.9,en;q=0.8")
    assert list(russian) == list(web.ENGLISH)
    assert web.labels("en-US,ru") == web.labels("") == web.ENGLISH
    for name, label in web.ENGLISH.items():
        assert russian[name].count("{}") == label.count("{}")
        assert name == "language" or not russian[name].isascii()
    text = "".join(
        web.FILES.joinpath(f"editor.{kind}").read_text("utf-8") for kind in ("html", "js")
    )
    unused = [
        name for name in web.ENGLISH if f'"{name}"' not in text and f"label.{name}" not in text
    ]
    assert unused == []


# --- the window ---------------------------------------------------------------------------------


def test_a_window_without_tabs_or_a_tab(monkeypatch, tmp_path):
    started, opened = [], []
    browser = tmp_path / "browser"
    monkeypatch.setattr(
        window.subprocess, "Popen", lambda command, **_more: started.append(command)
    )
    monkeypatch.setattr(window.webbrowser, "open", opened.append)
    monkeypatch.setattr(window, "_browsers", lambda: [browser])
    window.open_window("http://127.0.0.1:1/")
    assert (started, opened) == ([], ["http://127.0.0.1:1/"])
    browser.touch()
    window.open_window("http://127.0.0.1:1/")
    assert started == [[str(browser), "--app=http://127.0.0.1:1/"]]
