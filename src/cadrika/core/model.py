"""The project: one file every render is derived from."""

import secrets
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from cadrika.core import time

SCHEMA_VERSION = 1


def new_id(kind: str) -> str:
    """Ids are made by whoever starts an edit, so that applying it stays a pure function."""
    return f"{kind}_{secrets.token_hex(6)}"


def _allowed(rate: time.Rate) -> time.Rate:
    if rate not in time.RATES:
        raise ValueError(f"the rate {rate[0]}/{rate[1]} is not one of the allowed ones")
    return rate


class Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)


# JSON has no tuples, so a rate is read leniently: two whole numbers and nothing else.
Whole = Annotated[int, Field(strict=True, ge=0)]
Positive = Annotated[int, Field(strict=True, ge=1)]
AllowedRate = Annotated[tuple[Positive, Positive], Field(strict=False), AfterValidator(_allowed)]


class MediaFile(Entity):
    role: Literal["original"] = "original"
    sha256: str
    size: Whole
    name: str


class VideoStream(Entity):
    codec: str
    width: Positive
    height: Positive


class AudioStream(Entity):
    codec: str
    sample_rate: Positive
    channels: Positive


class Media(Entity):
    id: str
    files: list[MediaFile]
    duration: Whole
    rate: AllowedRate
    video: VideoStream
    audio: AudioStream | None = None


class Member(Entity):
    """One file of a recording: time of the recording = time of the file + offset."""

    media_id: str
    offset: int = 0


class Recording(Entity):
    """Files that share one clock. A lone file is a recording of its own."""

    id: str
    name: str
    members: list[Member]


class Clip(Entity):
    """A kept range of a recording. It has no start: the start follows from the order."""

    id: str
    recording_id: str
    src_in: Whole
    out_frames: Positive
    enabled: bool = True


class Canvas(Entity):
    width: Positive
    height: Positive


class Sheet(Entity):
    id: str
    name: str
    rate: AllowedRate | None = None
    canvas: Canvas | None = None
    main: list[str] = Field(default_factory=list)


class Project(Entity):
    schema_version: Literal[1] = SCHEMA_VERSION
    id: str
    name: str
    revision: Whole = 0
    media: dict[str, Media] = Field(default_factory=dict)
    recordings: dict[str, Recording] = Field(default_factory=dict)
    sheets: dict[str, Sheet] = Field(default_factory=dict)
    clips: dict[str, Clip] = Field(default_factory=dict)
    meta: dict[str, Any] = Field(default_factory=dict)
