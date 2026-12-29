"""The composition root: the only place that knows every module."""

import sys

from cadrika.adapters import cli
from cadrika.core import cuts
from cadrika.core import sheets as core_sheets
from cadrika.ffmpeg import setup
from cadrika.media import library
from cadrika.montage import pauses
from cadrika.render import sheets as render_sheets
from cadrika.service import Service


def build() -> Service:
    return Service(
        [
            setup.MODULE,
            library.MODULE,
            core_sheets.MODULE,
            cuts.MODULE,
            pauses.module(library.voice),
            render_sheets.module(library.source),
        ]
    )


def main() -> None:
    sys.exit(cli.main(build(), sys.argv[1:]))
