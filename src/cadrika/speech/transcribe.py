"""From the sound of a media to its words, in a file of the project."""

import hashlib
import math
from collections.abc import Callable
from pathlib import Path

from cadrika.core import time, words
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Media, Project, Transcript, new_id
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, JobContext, Module, Tool
from cadrika.core.words import Phrase, Word, Words
from cadrika.platform import models
from cadrika.platform.files import write_atomic
from cadrika.speech import edges, gigaam

SAMPLE = time.TICKS // gigaam.RATE

# The sound of a media for listening machines: one channel at 16 kHz, as a WAV file.
Voice = Callable[[Media, JobContext], Path]


class Install(Arguments):
    source: str | None = None
    """a folder with the files of the model, when they are not to be downloaded"""


def install(arguments: Install) -> dict:
    return {"model": str(models.install(Path(arguments.source) if arguments.source else None))}


class Transcribe(Arguments):
    media: str | None = None
    """may be left out when there is only one"""


def _spoken(token: str) -> bool:
    return any(letter.isalnum() for letter in token)


def _raw_words(piece: gigaam.Heard) -> list[tuple[str, int, int]]:
    """Tokens to words. A mark goes with the word before it, but has no sound of its own."""
    found: list[list] = []
    for text, start, end in piece.tokens:
        if text.startswith(" ") or not found:
            found.append(["", None, None])
        word = found[-1]
        word[0] += text
        if _spoken(text):
            word[1] = start if word[1] is None else word[1]
            word[2] = max(end, start + 1)
    return [(text.strip(), start, end) for text, start, end in found if start is not None]


def assemble(pieces: list[gigaam.Heard], voice: Path) -> Words:
    phrases, raw = [], []
    for piece in pieces:
        first = len(raw)
        raw += _raw_words(piece)
        if len(raw) > first:
            phrases.append(
                Phrase(
                    src_in=piece.start * SAMPLE,
                    src_out=piece.end * SAMPLE,
                    first=first,
                    last=len(raw),
                )
            )
    times = [(start * SAMPLE, end * SAMPLE) for _text, start, end in raw]
    snapped = edges.heard(times, edges.envelope(voice))
    return Words(
        engine=gigaam.ENGINE,
        phrases=phrases,
        words=[
            Word(text=text, raw_in=start, raw_out=end, src_in=src_in, src_out=src_out)
            for (text, _start, _end), (start, end), (src_in, src_out) in zip(
                raw, times, snapped, strict=True
            )
        ],
    )


def module(voice: Voice) -> Module:
    def transcribe(context: JobContext, arguments: Transcribe) -> dict:
        project = context.project()
        media = only(project.media, arguments.media, "media")
        if media.audio is None:
            raise CadrikaError("no_sound", f"{media.files[0].name} has no sound")
        known = words.of_media(project, media.id)
        if known and known.engine == gigaam.ENGINE and _whole(context.folder, known):
            return {"revision": project.revision, "changed": False, "transcript": known.id}
        model = models.find()
        sound = voice(media, context)
        total = math.ceil(media.src_duration / time.TICKS)
        pieces = []
        for piece in gigaam.recognise(sound, model):
            if context.cancelled():
                raise CadrikaError("cancelled", "stopped on request")
            pieces.append(piece)
            context.progress(min(total, piece.end // gigaam.RATE), total)
        found = assemble(pieces, sound)
        return _keep(context, media, found)

    return Module(
        "speech",
        (
            Tool("speech.install", "Install the speech model", "system", Install, install),
            Tool(
                *("speech.transcribe", "The words of a media, in a file of the project", "job"),
                *(Transcribe, transcribe),
                changes=True,
            ),
        ),
    )


def _whole(folder: Path, transcript: Transcript) -> bool:
    try:
        words.load(folder, transcript)
    except CadrikaError:
        return False
    return True


def _keep(context: JobContext, media: Media, found: Words) -> dict:
    data = words.encode(found)
    number = 1 + len(context.project().transcripts)
    name = new_id("text")
    # The number comes first: the newest is the last by name.
    path = f"transcripts/{number:03}-{name}.json"
    file = context.folder / path
    write_atomic(file, data)

    def edit(project: Project) -> dict:
        project.transcripts[name] = Transcript(
            id=name,
            media_id=media.id,
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            engine=found.engine,
        )
        return {"transcript": name, "words": len(found.words), "phrases": len(found.phrases)}

    try:
        answer = context.commit(edit)
    except BaseException:
        file.unlink(missing_ok=True)
        raise
    if not answer["changed"]:
        file.unlink(missing_ok=True)
    return answer
