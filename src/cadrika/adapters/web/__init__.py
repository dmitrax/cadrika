"""The editor: a page for the person at this machine, and the little server behind it.

The page knows nothing of how a short is drawn. It asks for a frame in some look and shows it,
and it changes a project by the same tools as everybody else, from a short list of them.
"""

import json
import mimetypes
import secrets
import socket
import threading
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from cadrika.service import CadrikaError, Desk, Service, stop_politely

CHANNEL = "editor"
HOST = "127.0.0.1"
COOKIE = "cadrika_editor"
# What the page may change a project by. A yes of a person is not among them.
EDITS = frozenset({"shorts.style", "scene.retouch"})
# A hand rests between two sliders: a draft of every step would be made for nobody.
REST = 1.5
FILES = resources.files("cadrika.adapters.web")
ENGLISH = {
    "language": "en",
    "title": "Shorts",
    "previous": "The short before",
    "following": "The next short",
    "hook": "Title",
    "captions": "Captions",
    "retouch": "Retouch",
    "window": "Window {}",
    "shade": "Shade under the captions",
    "strength": "Strength",
    "text": "Text",
    "hook_size": "Title",
    "captions_size": "Captions",
    "color": "Colour",
    "accent": "Highlight",
    "margins": "Margins",
    "top": "Top",
    "bottom": "Bottom",
    "side": "Sides",
    "play": "Play",
    "pause": "Pause",
    "before": "Before / after",
    "before_hint": "Hold to see it as it was when you opened the editor",
    "seconds": "s",
    "approved": "approved",
    "other_color": "Own colour",
    "building": "Building the film: {}%",
    "waiting": "The film is built in a moment",
    "old_film": "This is the film before the last change",
    "no_film": "There is no film yet",
    "failed": "The film was not built: {}",
    "does_not_fit": "Does not fit: {}",
    "lost": "The editor is not running any more. Start it again.",
    "empty": "There are no shorts in this project yet.",
}


def labels(accepted: str) -> dict[str, str]:
    """In the first language of the browser that there is."""
    for language in accepted.lower().split(","):
        if language.strip().startswith("ru"):
            return json.loads(FILES.joinpath("editor_ru.json").read_text("utf-8"))
        if language.strip().startswith("en"):
            break
    return ENGLISH


class Drafts:
    """The film of each short made again after a change, one at a time, the last change only."""

    def __init__(self, service: Service, folder: Path) -> None:
        self._service, self._folder = service, folder
        self._lock = threading.Lock()
        self._busy = threading.Lock()
        self._timers: dict[str, threading.Timer] = {}
        self._jobs: dict[str, str] = {}
        self._failed: dict[str, str] = {}
        self._made: dict[str, Path] = {}

    def _call(self, tool: str, arguments: dict) -> dict:
        folder = None if tool.startswith("job.") else self._folder
        return self._service.call(tool, arguments, channel=CHANNEL, folder=folder)

    def ask(self, sheet: str, rest: float | None = None) -> None:
        with self._lock:
            self._failed.pop(sheet, None)
            if old := self._timers.pop(sheet, None):
                old.cancel()
            timer = threading.Timer(REST if rest is None else rest, self._make, (sheet,))
            timer.daemon = True
            self._timers[sheet] = timer
            job = self._jobs.get(sheet)
            timer.start()
        if job:
            self._call("job.cancel", {"job": job})

    def _make(self, sheet: str) -> None:
        with self._busy:
            with self._lock:
                if self._timers.get(sheet) is not threading.current_thread():
                    return
                del self._timers[sheet]
            try:
                job = self._call("render.start", {"sheet": sheet})["job"]
                with self._lock:
                    self._jobs[sheet] = job
                film = Path(self._service.finish(job)["file"])
            except CadrikaError as error:
                if error.code != "cancelled":
                    self._failed[sheet] = str(error)
                return
            finally:
                with self._lock:
                    self._jobs.pop(sheet, None)
        old = self._made.get(sheet)
        self._made[sheet] = film
        if old and old != film:
            # A draft of this very window that nobody will look at again.
            for path in (old.with_suffix(".json"), old):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    return

    def state(self, sheet: str) -> dict:
        with self._lock:
            job, waits = self._jobs.get(sheet), sheet in self._timers
            failed = self._failed.get(sheet)
        if job:
            told = self._call("job.get", {"job": job})["job"]["progress"]
            return {"building": round(100 * told["done"] / max(1, told["total"]))}
        return {"waiting": True} if waits else {"failed": failed} if failed else {}

    def stop(self) -> None:
        with self._lock:
            jobs = list(self._jobs.values())
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
        for job in jobs:
            self._call("job.cancel", {"job": job})
        # The worker hears of it within a moment and stops its programs.
        if self._busy.acquire(timeout=10):
            self._busy.release()


class Doorkeeper:
    """Only the window that was opened here: another page in the same browser can reach this
    address too, by a name of its own or by a form."""

    def __init__(self, app, port: int, key: str) -> None:
        self._app, self._key = app, key
        self._hosts = {f"{HOST}:{port}"}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        request = Request(scope)
        host, origin = request.headers.get("host", ""), request.headers.get("origin")
        if host not in self._hosts or (origin and origin != f"http://{host}"):
            answer = _refused("not from this window")
        elif self._is_key(request.cookies.get(COOKIE, "")):
            await self._app(scope, receive, send)
            return
        elif request.url.path == "/" and self._is_key(
            parse_qs(request.url.query).get("key", [""])[0]
        ):
            answer = RedirectResponse("/", 303)
            answer.set_cookie(COOKIE, self._key, httponly=True, samesite="strict")
        else:
            answer = _refused("open the editor with its command")
        await answer(scope, receive, send)

    def _is_key(self, given: str) -> bool:
        return secrets.compare_digest(given.encode(), self._key.encode())


def _refused(why: str) -> JSONResponse:
    return JSONResponse({"code": "refused", "message": why}, 403)


def _told(error: CadrikaError) -> JSONResponse:
    return JSONResponse(error.as_dict(), 409)


def _fresh(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    return response


def application(service: Service, folder: Path, theme: Path | None, drafts: Drafts) -> Starlette:
    # The places of the films stay here: a page asks by the name of a sheet and never by a path.
    known: dict[str, str] = {}

    def call(tool: str, arguments: dict, options: dict | None = None) -> dict:
        return service.call(tool, arguments, channel=CHANNEL, folder=folder, options=options)

    def page(_request: Request) -> Response:
        answer = Response(FILES.joinpath("editor.html").read_bytes(), media_type="text/html")
        answer.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'"
        )
        return _fresh(answer)

    def own(request: Request) -> Response:
        name = request.url.path.removeprefix("/")
        kind = mimetypes.guess_type(name)[0]
        return _fresh(Response(FILES.joinpath(name).read_bytes(), media_type=kind))

    def look(request: Request) -> Response:
        """The look of this machine; without one the page has its own."""
        if theme and theme.is_dir():
            file = (theme / request.path_params["name"]).resolve()
            if file.is_relative_to(theme.resolve()) and file.is_file():
                return _fresh(FileResponse(file))
        return Response(
            "", 200 if request.url.path.endswith(".css") else 404, media_type="text/css"
        )

    def words(request: Request) -> Response:
        return _fresh(JSONResponse(labels(request.headers.get("accept-language", ""))))

    def state(_request: Request) -> Response:
        try:
            told = call("shorts.show", {})
        except CadrikaError as error:
            return _told(error)
        for short in told["shorts"]:
            film = short.pop("draft")
            known[short["sheet"]] = film
            short["film"] = Path(film).name if film else None
            short["draft"] = drafts.state(short["sheet"])
        return _fresh(JSONResponse(told))

    async def asked(request: Request) -> dict:
        if request.headers.get("content-type", "").partition(";")[0] != "application/json":
            raise CadrikaError("bad_arguments", "JSON is expected")
        try:
            given = json.loads(await request.body())
        except ValueError as error:
            raise CadrikaError("bad_arguments", f"not JSON: {error}") from None
        if not isinstance(given, dict):
            raise CadrikaError("bad_arguments", "an object is expected")
        return given

    async def frame(request: Request) -> Response:
        try:
            told = await _apart(call, "frame.show", await asked(request))
        except CadrikaError as error:
            return _told(error)
        return _fresh(FileResponse(told["file"], media_type="image/jpeg"))

    async def edit(request: Request) -> Response:
        try:
            given = await asked(request)
            tool, sheet = given.get("tool"), given.get("sheet")
            if tool not in EDITS or not isinstance(sheet, str):
                raise CadrikaError("no_tool", f"the editor does not change anything by {tool}")
            told = await _apart(change, tool, sheet, given.get("arguments", {}))
        except CadrikaError as error:
            return _told(error)
        return _fresh(JSONResponse(told))

    def change(tool: str, sheet: str, arguments: dict) -> dict:
        named = {"sheets": [sheet]} if tool == "shorts.style" else {"sheet": sheet}
        told = call(tool, {**arguments, **named})
        if "job" in told:
            told = service.finish(told["job"])
        drafts.ask(sheet)
        return told

    async def build(request: Request) -> Response:
        """The film of a short somebody else has changed, or that never had one."""
        try:
            sheet = (await asked(request)).get("sheet")
        except CadrikaError as error:
            return _told(error)
        if sheet not in known:
            return JSONResponse({"code": "not_found", "message": "no such short"}, 404)
        if not await _apart(drafts.state, sheet):
            await _apart(drafts.ask, sheet, 0.0)
        return _fresh(JSONResponse({}))

    def film(request: Request) -> Response:
        place = known.get(request.path_params["sheet"])
        if not place or not Path(place).is_file():
            return JSONResponse({"code": "no_film", "message": "no film"}, 404)
        return _fresh(FileResponse(place, media_type="video/mp4"))

    return Starlette(
        routes=[
            Route("/", page),
            *(Route(f"/{name}", own) for name in ("editor.css", "editor.js")),
            Route("/theme/{name:path}", look),
            Route("/labels", words),
            Route("/state", state),
            Route("/frame", frame, methods=["POST"]),
            Route("/edit", edit, methods=["POST"]),
            Route("/build", build, methods=["POST"]),
            Route("/film/{sheet}", film),
        ]
    )


async def _apart(work: Callable, *arguments: object) -> dict:
    from starlette.concurrency import run_in_threadpool

    return await run_in_threadpool(work, *arguments)


def serve(
    service: Service,
    folder: Path,
    desk: Desk | None,
    theme: Path | None,
    tell: Callable[[dict], None],
) -> None:
    """Until it is stopped. The folder is opened first: a wrong one is told at once."""
    folder = folder.resolve()
    service.call("shorts.show", {}, channel=CHANNEL, folder=folder)
    drafts, key = Drafts(service, folder), secrets.token_urlsafe(32)
    # The server gives a request to end back to us, and a film being built is stopped first.
    stop_politely()
    with socket.create_server((HOST, 0)) as door:
        port = door.getsockname()[1]
        app = Doorkeeper(application(service, folder, theme, drafts), port, key)
        url = f"http://{HOST}:{port}/?key={key}"
        tell({"editor": url, "hint": "Ctrl+C stops it"})
        if desk:
            desk.open_window(url)
        settings = uvicorn.Config(
            app, log_level="warning", lifespan="off", server_header=False, access_log=False
        )
        try:
            uvicorn.Server(settings).run(sockets=[door])
        except KeyboardInterrupt:
            pass
        finally:
            drafts.stop()
