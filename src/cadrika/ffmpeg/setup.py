"""Tools about ffmpeg itself."""

from pathlib import Path

from pydantic import Field

from cadrika.core.tools import Arguments, Module, Tool
from cadrika.platform import tools


class Install(Arguments):
    source: str | None = Field(None, description="a folder with the archives of the manifest")


class Check(Arguments):
    pass


def _answer(found: tools.Tools) -> dict:
    return {
        "ffmpeg": str(found.ffmpeg),
        "version": found.build.splitlines()[0],
        "missing": tools.missing_abilities(found),
    }


def install(arguments: Install) -> dict:
    return _answer(tools.install(Path(arguments.source) if arguments.source else None))


def check(_arguments: Check) -> dict:
    return _answer(tools.find_tools())


MODULE = Module(
    "ffmpeg",
    (
        Tool("ffmpeg.install", "Install the pinned ffmpeg", "system", Install, install),
        Tool("system.check", "Which ffmpeg runs and what it lacks", "system", Check, check),
    ),
)
