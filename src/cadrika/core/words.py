"""The file of words beside a project: written once, named by its sum in `Transcript`.

Times are ticks of the media. `raw_*` is when the recogniser gave the word out, which is not
where the word is heard; `src_*` are the edges moved to the silence around it.
"""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from cadrika.core.errors import CadrikaError
from cadrika.core.model import Entity, Positive, Project, Text, Transcript, Whole


def bare(text: str) -> str:
    """Letters and digits in one case: marks and dashes are often quoted otherwise."""
    return "".join(letter for letter in text.casefold() if letter.isalnum())


class Word(Entity):
    text: Text
    src_in: Whole
    src_out: Positive
    raw_in: Whole
    raw_out: Positive


class Phrase(Entity):
    """What was recognised in one go: words by number, half-open."""

    src_in: Whole
    src_out: Positive
    first: Whole
    last: Whole


class Words(Entity):
    format: Literal[1] = 1
    engine: Text
    phrases: list[Phrase] = Field(default_factory=list)
    words: list[Word] = Field(default_factory=list)


def encode(words: Words) -> bytes:
    text = json.dumps(words.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    return (text + "\n").encode()


def of_media(project: Project, media_id: str) -> Transcript | None:
    """The newest: a new one is added at the end and the old stay for the cuts made by them."""
    found = [item for item in project.transcripts.values() if item.media_id == media_id]
    return max(found, key=lambda item: item.path) if found else None


def load(folder: Path, transcript: Transcript) -> Words:
    try:
        data = (folder / transcript.path).read_bytes()
    except FileNotFoundError:
        data = b""
    if hashlib.sha256(data).hexdigest() != transcript.sha256:
        raise CadrikaError(
            "words_missing",
            f"{transcript.path} is missing or was changed",
            hint="run speech.transcribe again",
        )
    try:
        return Words.model_validate_json(data)
    except ValidationError as error:
        raise CadrikaError("words_missing", f"{transcript.path}: {error}") from None
