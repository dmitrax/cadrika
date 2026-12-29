"""The composition root: the only place that knows every module."""

import sys

from cadrika.adapters import cli
from cadrika.core import chapters, cuts, looks
from cadrika.core import sheets as core_sheets
from cadrika.ffmpeg import setup
from cadrika.jobs import queue
from cadrika.media import library, look
from cadrika.montage import fillers, pauses, phrases, reading, scenes
from cadrika.render import cache, page, review
from cadrika.render import sheets as render_sheets
from cadrika.service import Service
from cadrika.speech import transcribe


def build() -> Service:
    return Service(
        [
            setup.MODULE,
            library.MODULE,
            look.MODULE,
            core_sheets.MODULE,
            cuts.MODULE,
            looks.MODULE,
            chapters.MODULE,
            scenes.MODULE,
            transcribe.module(library.voice),
            reading.MODULE,
            pauses.module(library.voice),
            fillers.module(library.voice),
            phrases.module(library.voice),
            render_sheets.module(library.source),
            review.module(library.source),
            page.MODULE,
            cache.module(queue.running),
        ]
    )


def main() -> None:
    sys.exit(cli.main(build(), sys.argv[1:]))
