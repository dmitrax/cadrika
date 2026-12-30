"""Another layout for a while: windows cut from the picture, over a background."""

import hashlib
from pathlib import Path
from typing import Literal

from pydantic import Field

from cadrika.core.errors import CadrikaError
from cadrika.core.looks import span
from cadrika.core.model import Art, Box, Project, Scene, Window, new_id
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Clock, JobContext, Module, Tool
from cadrika.platform.files import write_atomic

PNG = b"\x89PNG\r\n\x1a\n"


class Place(Arguments):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class Shown(Arguments):
    source: Place
    """what to cut from the picture, in its pixels"""
    place: Place
    """where it stands, in pixels of the canvas"""
    radius: int = Field(0, ge=0)
    """of round corners"""
    retouch: int = Field(0, ge=0, le=100)
    """how much the skin of the faces in it is evened out, in percent"""


class Add(Arguments):
    src_in: Clock
    """where it begins in the recording: 62.5, 1:02.5 or 15000000t"""
    src_out: Clock | None = None
    """where it ends; without it, at the end of the recording"""
    windows: list[Shown] = Field(min_length=1, max_length=2)
    """a list of {source, place, radius, retouch}, both boxes are {x, y, width, height}"""
    background: Literal["picture", "blurred", "color"] = "picture"
    """the whole picture, the same blurred, or one colour"""
    behind: list[Place] = Field(default_factory=list, max_length=1)
    """a list of one {x, y, width, height}: the part of the picture the background is made of,
    when it is not all of it"""
    color: str = Field("#1a1a1a", pattern=r"^#[0-9a-f]{6}$")
    """of the background, or of what lies over it"""
    dim: int = Field(60, ge=0, le=100)
    """how much of the colour lies over the background, in percent"""
    fade_frames: int = Field(0, ge=0)
    """how long it comes and goes"""
    art: str | None = None
    """a PNG to lay over it all, of the shape of the canvas: titles, names, frames"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def _keep(folder: Path, path: Path) -> Art:
    """A copy inside the project, named by its sum: the film does not depend on a file that
    somebody may change or lose."""
    try:
        data = path.expanduser().read_bytes()
    except OSError as error:
        raise CadrikaError("no_file", f"{path}: {error.strerror}") from None
    if not data.startswith(PNG):
        raise CadrikaError("not_a_picture", f"{path.name} is not a PNG")
    sha256 = hashlib.sha256(data).hexdigest()
    kept = f"art/{sha256[:16]}.png"
    if not (folder / kept).exists():
        write_atomic(folder / kept, data)
    return Art(path=kept, sha256=sha256)


def add(context: JobContext, arguments: Add) -> dict:
    art = _keep(context.folder, Path(arguments.art)) if arguments.art else None

    def edit(project: Project) -> dict:
        sheet = only(project.sheets, arguments.sheet, "sheet")
        recording = only(project.recordings, arguments.recording, "recording")
        if len(recording.members) != 1:
            raise CadrikaError("one_file", "a scene is made of a recording of one file so far")
        media_id = recording.members[0].media_id
        scene = Scene(
            id=new_id("scene"),
            sheet_id=sheet.id,
            recording_id=recording.id,
            **span(project, recording, arguments.src_in, arguments.src_out),
            windows=[
                Window(
                    media_id=media_id,
                    source=Box(**window.source.model_dump()),
                    place=Box(**window.place.model_dump()),
                    radius=window.radius,
                    retouch=window.retouch,
                )
                for window in arguments.windows
            ],
            background=arguments.background,
            behind=Box(**arguments.behind[0].model_dump()) if arguments.behind else None,
            color=arguments.color,
            dim=arguments.dim,
            fade_frames=arguments.fade_frames,
            art=art,
        )
        project.scenes[scene.id] = scene
        return {"scene": scene.model_dump(mode="json")}

    return context.commit(edit)


MODULE = Module(
    "scenes",
    (Tool("scene.add", "Show windows of the picture for a time", "job", Add, add, changes=True),),
)
