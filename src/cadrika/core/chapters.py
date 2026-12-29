"""Chapters: titles on the time of a recording, told as times of the film."""

from pydantic import Field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Chapter, Project, Sheet, new_id, recording_length
from cadrika.core.sheets import in_film, only
from cadrika.core.tools import Arguments, Clock, Module, Tool


class Title(Arguments):
    src_at: Clock
    """where it begins in the recording: 62.5, 1:02.5 or 15000000t"""
    title: str = Field(min_length=1, max_length=100)


class Set(Arguments):
    chapters: list[Title]
    """a list of {src_at, title}: all of them, an empty list takes them away"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


def of_sheet(project: Project, sheet: Sheet) -> list[Chapter]:
    """In a fixed order, whatever their ids are."""
    found = [item for item in project.chapters.values() if item.sheet_id == sheet.id]
    return sorted(found, key=lambda item: (item.recording_id, item.src_at, item.title))


def told(project: Project, sheet: Sheet) -> list[dict]:
    """As the viewer gets them, in the order of the film. One whose own moment was cut begins
    at what is left after it, and the first one always begins the film."""
    found = []
    for item in of_sheet(project, sheet):
        [(film, _cut)] = in_film(project, sheet, item.recording_id, [item.src_at])
        found.append((film, item))
    if lost := [item for film, item in found if film is None]:
        raise CadrikaError(
            "chapter_cut",
            "nothing is left of the film after the beginning of a chapter",
            hint="chapters.set without it",
            details=[{"title": item.title} for item in lost],
        )
    found.sort(key=lambda pair: pair[0])
    return [
        {
            "film": time.format_clock(film if number else 0),
            "src": time.format_clock(item.src_at),
            "title": item.title,
        }
        for number, (film, item) in enumerate(found)
    ]


def replace(project: Project, arguments: Set) -> dict:
    sheet = only(project.sheets, arguments.sheet, "sheet")
    recording = only(project.recordings, arguments.recording, "recording")
    length = recording_length(project, recording)
    moments = [time.parse_clock(item.src_at) for item in arguments.chapters]
    wrong = [
        {"argument": f"chapters.{number}.src_at", "problem": problem}
        for number, at in enumerate(moments)
        for problem in (
            *(["is after the end of the recording"] if at >= length else []),
            *(["is not after the one before it"] if number and at <= moments[number - 1] else []),
        )
    ]
    if wrong:
        raise CadrikaError("bad_arguments", "chapters go by time", details=wrong)
    for item in of_sheet(project, sheet):
        if item.recording_id == recording.id:
            del project.chapters[item.id]
    for at, asked in zip(moments, arguments.chapters, strict=True):
        made = Chapter(
            id=new_id("chapter"),
            sheet_id=sheet.id,
            recording_id=recording.id,
            src_at=at,
            title=asked.title,
        )
        project.chapters[made.id] = made
    return {"chapters": told(project, sheet)}


class Text(Arguments):
    sheet: str | None = None
    """may be left out when there is only one"""


def text(project: Project, arguments: Text) -> dict:
    """Lines for a description: whole seconds, never before the chapter begins to be heard."""
    chapters = told(project, only(project.sheets, arguments.sheet, "sheet"))
    long = any(not item["film"].startswith("0:") for item in chapters)
    lines = []
    for item in chapters:
        clock = item["film"].split(".")[0]
        lines.append(f"{clock if long else clock[2:]} {item['title']}")
    return {"revision": project.revision, "chapters": chapters, "lines": lines}


MODULE = Module(
    "chapters",
    (
        Tool(
            *("chapters.set", "Name the parts of the film, all at once", "write", Set, replace),
            changes=True,
        ),
        Tool("chapters.text", "Chapters with their times in the film", "read", Text, text),
    ),
)
