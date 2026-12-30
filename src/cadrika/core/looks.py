"""What is seen: the canvas of a sheet, masks over a recording, and taking a scene away."""

from typing import Literal

from pydantic import Field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import (
    Box,
    Canvas,
    Mask,
    Project,
    Recording,
    Sheet,
    Style,
    new_id,
    recording_length,
)
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Clock, Module, Tool


def span(project: Project, recording: Recording, src_in: str, src_out: str | None) -> dict:
    """A range of a recording as it was asked for, held inside it."""
    length = recording_length(project, recording)
    first = time.parse_clock(src_in)
    last = length if src_out is None else min(length, time.parse_clock(src_out))
    if last <= first:
        raise CadrikaError("empty_range", "the range is empty or outside the recording")
    return {"src_in": first, "src_out": last}


class Look(Arguments):
    """The numbers of how the words of a short look. What is left out stays as it is."""

    accent: str | None = Field(None, pattern=r"^#[0-9a-f]{6}$")
    """the other colour"""
    color: str | None = Field(None, pattern=r"^#[0-9a-f]{6}$")
    hook_size: int | None = Field(None, ge=20, le=400)
    """in pixels, as everything here"""
    captions_size: int | None = Field(None, ge=20, le=400)
    shade: int | None = Field(None, ge=0, le=100)
    """how dark it is under the captions, in percent"""
    top: int | None = Field(None, ge=0, le=900)
    """what is left empty over the hook"""
    bottom: int | None = Field(None, ge=0, le=1500)
    """what is left empty under the captions: more of it moves them up"""
    side: int | None = Field(None, ge=0, le=400)

    def on(self, style: Style) -> Style:
        made = style.model_copy(deep=True)
        for name in ("color", "accent", "shade", "top", "bottom", "side"):
            if (value := getattr(self, name)) is not None:
                setattr(made, name, value)
        made.hook.size = self.hook_size or made.hook.size
        made.captions.size = self.captions_size or made.captions.size
        return made


class SetCanvas(Arguments):
    width: int = Field(ge=16, le=7680, multiple_of=2)
    height: int = Field(ge=16, le=7680, multiple_of=2)
    sheet: str | None = None
    """may be left out when there is only one"""


def set_canvas(project: Project, arguments: SetCanvas) -> dict:
    """Windows of scenes stand on the canvas: with another one they would be elsewhere."""
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    if not sheet.main:
        raise CadrikaError("empty_sheet", "the canvas is taken from the first clip: add it first")
    if any(scene.sheet_id == sheet.id for scene in project.scenes.values()):
        raise CadrikaError(
            "has_scenes", "the windows of the scenes are placed on this canvas", hint="scene.remove"
        )
    sheet.canvas = Canvas(width=arguments.width, height=arguments.height)
    return {"canvas": sheet.canvas.model_dump()}


class AddMask(Arguments):
    src_in: Clock
    """where it begins in the recording: 62.5, 1:02.5 or 15000000t"""
    src_out: Clock
    """where it ends"""
    x: int = Field(ge=0)
    """pixels of the picture as a player shows it, from its left upper corner"""
    y: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    reason: str = Field(min_length=1)
    """what is hidden, without repeating it"""
    kind: Literal["cover", "blur"] = "cover"
    """a cover hides for good; a blur looks softer, and large letters may be guessed"""
    color: str = Field("#1a1a1a", pattern=r"^#[0-9a-f]{6}$")
    recording: str | None = None
    """may be left out when there is only one"""


def add_mask(project: Project, arguments: AddMask) -> dict:
    recording = only(project.recordings, arguments.recording, "recording")
    if len(recording.members) != 1:
        raise CadrikaError("one_file", "a mask is put on a recording of one file so far")
    mask = Mask(
        id=new_id("mask"),
        recording_id=recording.id,
        media_id=recording.members[0].media_id,
        **span(project, recording, arguments.src_in, arguments.src_out),
        box=Box(x=arguments.x, y=arguments.y, width=arguments.width, height=arguments.height),
        kind=arguments.kind,
        color=arguments.color,
        reason=arguments.reason,
    )
    project.masks[mask.id] = mask
    return {"mask": mask.model_dump(mode="json")}


class RemoveMask(Arguments):
    mask: str


def remove_mask(project: Project, arguments: RemoveMask) -> dict:
    if arguments.mask not in project.masks:
        raise CadrikaError("not_found", f"no mask {arguments.mask}")
    del project.masks[arguments.mask]
    return {"removed": arguments.mask}


class RemoveScene(Arguments):
    scene: str


def remove_scene(project: Project, arguments: RemoveScene) -> dict:
    if arguments.scene not in project.scenes:
        raise CadrikaError("not_found", f"no scene {arguments.scene}")
    del project.scenes[arguments.scene]
    return {"removed": arguments.scene}


class Retouch(Arguments):
    window: int = Field(ge=1, le=2)
    """whose skin: the number of the window in the scenes, from one"""
    strength: int = Field(ge=0, le=100)
    """in percent; 0 takes it away"""
    sheet: str | None = None
    """may be left out when there is only one"""


def retouch(project: Project, arguments: Retouch) -> dict:
    """Of one person in all the scenes of a sheet, and never of everybody at once: the others
    have not been asked."""
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    chosen = [
        scene.windows[arguments.window - 1]
        for scene in project.scenes.values()
        if scene.sheet_id == sheet.id and len(scene.windows) >= arguments.window
    ]
    if not chosen:
        raise CadrikaError("no_window", "no scene of the sheet has such a window", hint="scene.add")
    for window in chosen:
        window.retouch = arguments.strength
    return {"scenes": len(chosen)}


MODULE = Module(
    "looks",
    (
        Tool(
            *("sheet.canvas", "Set the size of the film", "write", SetCanvas, set_canvas),
            changes=True,
        ),
        Tool(
            *("mask.add", "Hide a part of the picture for a time", "write", AddMask, add_mask),
            changes=True,
        ),
        Tool(
            *("scene.retouch", "Even out the skin of one person", "write", Retouch, retouch),
            changes=True,
        ),
        Tool(*("mask.remove", "Show it again", "write", RemoveMask, remove_mask), changes=True),
        Tool(
            *("scene.remove", "Take a layout away", "write", RemoveScene, remove_scene),
            changes=True,
        ),
    ),
)
