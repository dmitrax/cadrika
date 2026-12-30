"""The project: one file every render is derived from. This is schema version 4.

Names say whose time a number is: `src_*` are ticks of a recording, `out_*` are frames of a
sheet. Ranges are half-open. A field that is not described here is an error, not a surprise
for later: other people's data goes into `meta`. The version grows with every new stored field,
even when there is nothing to convert, or an older program would silently drop it.

Not here on purpose: absolute paths, paths of the cache, the look of any interface.
"""

import secrets
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from cadrika.core import time

SCHEMA_VERSION = 4


def new_id(kind: str) -> str:
    """Ids are made by whoever starts an edit, so that applying it stays a pure function."""
    return f"{kind}_{secrets.token_hex(6)}"


def _allowed(rate: time.Rate) -> time.Rate:
    if rate not in time.RATES:
        raise ValueError(f"the rate {rate[0]}/{rate[1]} is not one of the allowed ones")
    return rate


class Entity(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)


Whole = Annotated[int, Field(ge=0)]
Positive = Annotated[int, Field(ge=1)]
Text = Annotated[str, Field(min_length=1)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Color = Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]
# JSON has no tuples, so only the pair itself is read leniently, never the numbers in it.
Pair = Annotated[
    tuple[Annotated[int, Field(strict=True, ge=1)], Annotated[int, Field(strict=True, ge=1)]],
    Field(strict=False),
]
AllowedRate = Annotated[Pair, AfterValidator(_allowed)]
Meta = dict[str, Any]


# --- media: what was brought in -------------------------------------------------------------


class MediaFile(Entity):
    """Found by its sum. `path` is relative and only for a file inside the project folder."""

    role: Literal["original", "proxy"] = "original"
    sha256: Sha256
    size: Whole
    name: Text
    path: str | None = None


class VideoStream(Entity):
    """`rate` is what the file declares, which may be nonsense: see `Grid` for the one in use."""

    codec: Text
    width: Positive
    height: Positive
    rate: Pair | None = None
    src_start: Whole = 0
    src_duration: Whole
    src_longest_gap: Whole = 0


class AudioStream(Entity):
    codec: Text
    sample_rate: Positive
    channels: Positive
    src_start: Whole = 0
    src_duration: Whole


class Grid(Entity):
    """The constant rate a render sees. `conform` says the file had to be put on it."""

    rate: AllowedRate
    chosen: Literal["declared", "nearest"]
    conform: bool


class Media(Entity):
    id: Text
    files: Annotated[list[MediaFile], Field(min_length=1)]
    src_duration: Positive
    grid: Grid
    video: VideoStream
    audio: AudioStream | None = None
    meta: Meta = Field(default_factory=dict)


class Member(Entity):
    """One file of a recording: time of the recording = time of the file + offset."""

    media_id: Text
    src_offset: int = 0


class Recording(Entity):
    """Files that share one clock. A lone file is a recording of its own."""

    id: Text
    name: Text
    members: Annotated[list[Member], Field(min_length=1)]


# --- the sheet ------------------------------------------------------------------------------


class RecordingAnchor(Entity):
    kind: Literal["recording"] = "recording"
    recording_id: Text
    src_at: Whole


class ClipAnchor(Entity):
    kind: Literal["clip"] = "clip"
    clip_id: Text
    out_offset: int = 0


class Clip(Entity):
    """A kept range of a recording.

    On the main track it has no start: that follows from the order. On any other track it is
    tied to what it belongs to, never to a frame of the sheet, or the first cut would move it.
    """

    id: Text
    recording_id: Text
    src_in: Whole
    out_frames: Positive
    enabled: bool = True
    anchor: Annotated[RecordingAnchor | ClipAnchor, Field(discriminator="kind")] | None = None
    link_id: str | None = None
    origin_id: str | None = None
    src_audio_shift: int = 0
    meta: Meta = Field(default_factory=dict)


class Canvas(Entity):
    width: Positive
    height: Positive


class Track(Entity):
    id: Text
    kind: Literal["video", "audio", "overlay"]
    enabled: bool = True
    clips: list[str] = Field(default_factory=list)


class Sheet(Entity):
    """The rate and the canvas are taken from the first clip and locked while there are any."""

    id: Text
    name: Text
    rate: AllowedRate | None = None
    canvas: Canvas | None = None
    main: list[str] = Field(default_factory=list)
    tracks: list[Track] = Field(default_factory=list)
    meta: Meta = Field(default_factory=dict)


class WordRange(Entity):
    """Words by number in one transcript. A new transcript has a new id, so an edit made with
    the old numbers cannot hit other words."""

    transcript_id: Text
    first: Whole
    last: Whole


class Cut(Entity):
    """Why something is not there, and how to bring it back. What is rendered is in the clips.

    `cut_all` takes the time out for everybody, `mute_one` silences one file and moves nothing.
    """

    id: Text
    sheet_id: Text
    recording_id: Text
    kind: Literal["cut_all", "mute_one"] = "cut_all"
    media_id: str | None = None
    src_in: Whole
    src_out: Positive
    src_asked_in: Whole
    src_asked_out: Positive
    edge: Literal["manual", "pause", "word"] = "manual"
    manual_edge: bool = False
    words: WordRange | None = None
    reason: Text
    doubt: str = ""
    """why the join may be heard, for the one who approves the film; empty when it should not"""
    state: Literal["proposed", "applied", "restored", "rejected"] = "applied"


class Protected(Entity):
    """A range no automatic cut may enter."""

    id: Text
    recording_id: Text
    src_in: Whole
    src_out: Positive
    reason: Text


class Box(Entity):
    """A rectangle in pixels: of the picture as a player shows it, or of the canvas."""

    x: Whole
    y: Whole
    width: Positive
    height: Positive


class Mask(Entity):
    """A part of a picture nobody may see, on the time of its recording: it is on every sheet,
    and no cut moves it or drops it."""

    id: Text
    recording_id: Text
    media_id: Text
    src_in: Whole
    src_out: Positive
    box: Box
    kind: Literal["cover", "blur"] = "cover"
    color: Color = "#1a1a1a"
    reason: Text


class Window(Entity):
    """A piece of a picture and where on the canvas it stands. `retouch` is how much the skin of
    the faces in it is evened out, in percent: a window is a person, and others stay as they are."""

    media_id: Text
    source: Box
    place: Box
    radius: Whole = 0
    retouch: Annotated[int, Field(ge=0, le=100)] = 0


class Art(Entity):
    """A ready picture of the shape of the canvas, clear where the film shows through."""

    path: Text
    sha256: Sha256


class Scene(Entity):
    """Another layout for a range of a recording: up to two windows over a background.

    `dim` is how much of `color` lies over the background, in percent; `behind` is the part of
    the picture the background is made of, when it is not all of it.
    """

    id: Text
    sheet_id: Text
    recording_id: Text
    src_in: Whole
    src_out: Positive
    windows: Annotated[list[Window], Field(min_length=1, max_length=2)]
    background: Literal["picture", "blurred", "color"] = "picture"
    behind: Box | None = None
    color: Color = "#1a1a1a"
    dim: Annotated[int, Field(ge=0, le=100)] = 60
    fade_frames: Whole = 0
    art: Art | None = None


class Chapter(Entity):
    """Where a part of the film begins, on the time of the recording: a cut moves it with what
    is said there."""

    id: Text
    sheet_id: Text
    recording_id: Text
    src_at: Whole
    title: Text


class Letters(Entity):
    """How a line is written: a font kept in the project, by its sum, and its size in pixels."""

    font: Art
    size: Positive
    upper: bool = False


class Style(Entity):
    """How the words of a short look. `top`, `bottom` and `side` are what is left empty: the
    buttons of the applications lie there. `shade` darkens the picture under the captions, in
    percent."""

    hook: Letters
    captions: Letters
    color: Color = "#ffffff"
    accent: Color = "#ffd21f"
    shade: Annotated[int, Field(ge=0, le=100)] = 45
    top: Whole = 206
    bottom: Whole = 320
    side: Whole = 110


class Screen(Entity):
    """What is written while the words `first` to `last` are heard. *Stars* are around what is
    in the other colour; an empty text shows nothing."""

    first: Whole
    last: Whole
    text: str


class Short(Entity):
    """A sheet that is an upright film: a hook over it all and captions under the speech."""

    id: Text
    sheet_id: Text
    transcript_id: Text
    reason: Text
    hook: Annotated[list[Text], Field(min_length=1, max_length=4)]
    style: Style
    screens: list[Screen] = Field(default_factory=list)


class Transcript(Entity):
    """The words are in a file of their own, which never changes."""

    id: Text
    media_id: Text
    path: Text
    sha256: Sha256
    engine: Text


class Participant(Entity):
    id: Text
    name: Text
    caption: str = ""
    state: Literal["proposed", "confirmed"] = "proposed"


# --- what people say about it: undo never touches these ----------------------------------------


class Author(Entity):
    kind: Literal["human", "agent"]
    name: Text


class Comment(Entity):
    """A note on the time of the recording, so that no cut can move it."""

    id: Text
    recording_id: Text
    src_in: Whole
    src_out: Positive | None = None
    text: Text
    author: Author
    channel: Text
    at: Text
    state: Literal["new", "handed", "done", "accepted"] = "new"
    handed_until: str | None = None
    accepted_by: Author | None = None


class Approval(Entity):
    """What a person decided about, by the hash of what they saw.

    Whether it still holds is computed on reading. `method` names the way the hash was taken.
    """

    id: Text
    subject_id: Text
    decision: Literal["approved", "rejected"]
    method: Literal["v1", "v2", "v3", "v4"] = "v3"
    sha256: Sha256
    by: Author
    channel: Text
    at: Text
    revision: Whole


# --- the project ------------------------------------------------------------------------------


class Project(Entity):
    schema_version: Literal[4] = SCHEMA_VERSION
    id: Text
    name: Text
    revision: Whole = 0
    media: dict[str, Media] = Field(default_factory=dict)
    recordings: dict[str, Recording] = Field(default_factory=dict)
    sheets: dict[str, Sheet] = Field(default_factory=dict)
    clips: dict[str, Clip] = Field(default_factory=dict)
    cuts: dict[str, Cut] = Field(default_factory=dict)
    protected: dict[str, Protected] = Field(default_factory=dict)
    masks: dict[str, Mask] = Field(default_factory=dict)
    scenes: dict[str, Scene] = Field(default_factory=dict)
    chapters: dict[str, Chapter] = Field(default_factory=dict)
    transcripts: dict[str, Transcript] = Field(default_factory=dict)
    shorts: dict[str, Short] = Field(default_factory=dict)
    participants: dict[str, Participant] = Field(default_factory=dict)
    comments: dict[str, Comment] = Field(default_factory=dict)
    approvals: dict[str, Approval] = Field(default_factory=dict)


# What an undo brings back, and what it leaves alone.
EDITED = (
    *("media", "recordings", "sheets", "clips", "cuts", "protected", "transcripts"),
    *("masks", "scenes", "chapters", "participants", "shorts"),
)
SAID = ("comments", "approvals")
SECTIONS = EDITED + SAID


def recording_length(project: Project, recording: Recording) -> int:
    return max(
        project.media[member.media_id].src_duration + member.src_offset
        for member in recording.members
    )
