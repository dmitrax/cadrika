"""Upright films out of a long one: a few moments, each with a hook and captions.

A short is a sheet of the same project, so it is cut, masked, laid out, approved and rendered
as any other. It is made of what is left on the film, with the cuts the film has there.
"""

import hashlib
from importlib import resources
from pathlib import Path
from typing import Literal

from pydantic import Field

from cadrika.core import captions, letters, time
from cadrika.core.approvals import short_of
from cadrika.core.captions import left_of
from cadrika.core.errors import CadrikaError
from cadrika.core.model import (
    Art,
    Canvas,
    Letters,
    Project,
    Recording,
    Screen,
    Sheet,
    Short,
    Style,
    new_id,
)
from cadrika.core.sheets import only
from cadrika.core.tools import Arguments, Files, JobContext, Module, Tool
from cadrika.core.words import Word, bare, load
from cadrika.montage import pauses
from cadrika.montage.pauses import Voice
from cadrika.montage.phrases import edge
from cadrika.platform.files import write_atomic

CANVAS = Canvas(width=1080, height=1920)
HOOK, CAPTIONS = ("Unbounded-Bold.ttf", 88), ("SofiaSansExtraCondensed-Black.ttf", 138)
# After the last word a short goes on in silence for so long, and stops so much before the next
# voice, in windows: cut at the very end of a word, it sounds as if it were cut inside it.
BREATH, SPARE = 60, 8
# How many words are told of what comes after a short.
THEN = 12
# Shorter is not a thought, longer is not watched to the end.
SHORTEST, LONGEST = 15, 90


class Piece(Arguments):
    first: int = Field(ge=0)
    """the number of the first word, from words.read"""
    last: int = Field(ge=0)
    """of the last one, this word too"""
    begins: str = Field(min_length=1)
    """the first words as they are in the transcript, to be sure of the numbers"""
    ends: str = Field(min_length=1)
    """the last words, the same way"""


class New(Arguments):
    name: str = Field(min_length=1)
    pieces: list[Piece] = Field(min_length=1, max_length=4)
    """in the order of the short; most have one"""
    hook: list[str] = Field(min_length=1, max_length=4)
    """lines over the film, *stars* around what is in the other colour"""
    reason: str = Field(min_length=1)
    """why this moment, for the person who chooses"""


class Add(Arguments):
    transcript: str
    """from the answer of words.read: numbers of another one mean other words"""
    shorts: list[New] = Field(min_length=1, max_length=20)
    """a list of {name, pieces: [{first, last, begins, ends}], hook: [line], reason}"""
    sheet: str | None = None
    """the film they are taken from; may be left out when there is only one sheet"""


class Written(Arguments):
    first: int = Field(ge=0)
    last: int = Field(ge=0)
    text: str
    """*stars* around what is in the other colour; empty shows nothing"""


class Change(Arguments):
    sheet: str
    hook: list[str] | None = Field(None, min_length=1, max_length=4)
    screens: list[Written] | None = None
    """those that change; they take the place of the ones with the same words. Every word of the
    short stays in one. An empty list divides all the words again"""
    reason: str | None = Field(None, min_length=1)


class Write(Arguments):
    shorts: list[Change] = Field(min_length=1)
    """a list of {sheet, hook, screens: [{first, last, text}], reason}, what changes of it"""


class Read(Arguments):
    sheet: str | None = None
    """of the short; may be left out when there is only one sheet"""


class SetStyle(Arguments):
    sheets: list[str] = Field(default_factory=list)
    """the shorts to change; without it, all of them"""
    accent: str | None = Field(None, pattern=r"^#[0-9a-f]{6}$")
    """the other colour"""
    color: str | None = Field(None, pattern=r"^#[0-9a-f]{6}$")
    hook_font: str | None = None
    """a TrueType file of one weight; it is copied into the project"""
    hook_size: int | None = Field(None, ge=20, le=400)
    """in pixels, as everything here"""
    hook_letters: Literal["as_written", "capitals"] | None = None
    captions_font: str | None = None
    captions_size: int | None = Field(None, ge=20, le=400)
    captions_letters: Literal["as_written", "capitals"] | None = None
    shade: int | None = Field(None, ge=0, le=100)
    """how dark it is under the captions, in percent"""
    top: int | None = Field(None, ge=0, le=900)
    """what is left empty over the hook"""
    bottom: int | None = Field(None, ge=0, le=1500)
    """what is left empty under the captions: more of it moves them up"""
    side: int | None = Field(None, ge=0, le=400)


# --- fonts --------------------------------------------------------------------------------------


def _keep(folder: Path, data: bytes) -> Art:
    """A copy inside the project: the film does not change when a font of the system does."""
    letters.read(data)
    sha256 = hashlib.sha256(data).hexdigest()
    kept = f"fonts/{sha256[:16]}.ttf"
    if not (folder / kept).exists():
        write_atomic(folder / kept, data)
    return Art(path=kept, sha256=sha256)


def _own(name: str) -> bytes:
    return resources.files("cadrika.core").joinpath("fonts", name).read_bytes()


def _asked(path: str) -> bytes:
    try:
        return Path(path).expanduser().read_bytes()
    except OSError as error:
        raise CadrikaError("no_file", f"{path}: {error.strerror}") from None


def _face(folder: Path, font: Art) -> letters.Face:
    try:
        data = (folder / font.path).read_bytes()
    except OSError:
        data = b""
    if hashlib.sha256(data).hexdigest() != font.sha256:
        raise CadrikaError("font_missing", f"{font.path} is missing or was changed")
    return letters.read(data)


def _faces(folder: Path, style: Style) -> tuple[letters.Face, letters.Face]:
    return _face(folder, style.hook.font), _face(folder, style.captions.font)


# --- making them --------------------------------------------------------------------------------


def _quoted(words: list[Word], piece: Piece, left: list[bool]) -> str | None:
    """What is wrong with the numbers of a piece, told by its quotations."""
    if not piece.first <= piece.last < len(words):
        return f"the words are numbered from 0 to {len(words) - 1}, the first one first"
    here = [words[number].text for number in range(piece.first, piece.last + 1)]
    begins, ends = (bare("".join(text.split())) for text in (piece.begins, piece.ends))
    if not bare("".join(here)).startswith(begins):
        return f"the piece does not begin so, but: {' '.join(here[:8])}"
    if not bare("".join(here)).endswith(ends):
        return f"the piece does not end so, but: {' '.join(here[-8:])}"
    if not (left[piece.first] and left[piece.last]):
        return "its first or last word is cut out of the film"
    return None


def _span(words: list[Word], piece: Piece, silent: list[tuple[int, int]]) -> tuple[int, int, str]:
    """Where a piece begins and ends in the recording, and what is doubtful about it."""
    doubts = []
    start = max(0, words[piece.first].src_in - 22 * pauses.WINDOW)
    end = words[piece.last].src_out + 18 * pauses.WINDOW
    if piece.first:
        _, start, clean = edge(silent, words[piece.first - 1], words[piece.first])
        doubts += [] if clean else [f"no silence before {words[piece.first].text!r}"]
    if piece.last + 1 < len(words):
        end, _, clean = edge(silent, words[piece.last], words[piece.last + 1])
        doubts += [] if clean else [f"no silence after {words[piece.last].text!r}"]
    return start, end, "; ".join(doubts)


def _take(project: Project, film: Sheet, recording: Recording, name: str, spans) -> Sheet:
    """A new sheet of what the film has between the edges, with the cuts it has there."""
    frame = time.frame_ticks(film.rate)
    made = Sheet(id=new_id("sheet"), name=name, rate=film.rate, canvas=CANVAS.model_copy())
    for start, end, _doubt in spans:
        first, last = (edge_at // frame * frame for edge_at in (start, end))
        for clip in [project.clips[item] for item in film.main]:
            if clip.recording_id != recording.id or not clip.enabled:
                continue
            begin = max(first, clip.src_in)
            stop = min(last, clip.src_in + clip.out_frames * frame)
            # The film may stand between two frames of the recording.
            length = (stop - begin) // frame
            if length > 0:
                piece = clip.model_copy(
                    deep=True,
                    update={"id": new_id("clip"), "src_in": begin, "out_frames": length},
                )
                piece.origin_id = None
                project.clips[piece.id] = piece
                made.main = [*made.main, piece.id]
        for cut in list(project.cuts.values()):
            here = (cut.sheet_id, cut.recording_id, cut.kind, cut.state)
            if here == (film.id, recording.id, "cut_all", "applied") and (
                first <= cut.src_in and cut.src_out <= last
            ):
                copy = cut.model_copy(deep=True, update={"id": new_id("cut"), "sheet_id": made.id})
                project.cuts[copy.id] = copy
    project.sheets[made.id] = made
    return made


def _settle(project: Project, sheet: Sheet, silent: list[tuple[int, int]]) -> str:
    """Let the last clip end in the silence after the last word, and say when there is none.

    The film has that pause cut short, so the end is taken from the recording."""
    frame = time.frame_ticks(sheet.rate)
    clip = project.clips[sheet.main[-1]]
    end = clip.src_in + clip.out_frames * frame
    for first, last in silent:
        start, stop = first * pauses.WINDOW, last * pauses.WINDOW
        if start - frame <= end <= stop + frame:
            wanted = min(start + BREATH * pauses.WINDOW, stop - SPARE * pauses.WINDOW)
            clip.out_frames = max(1, (max(wanted, start) - clip.src_in) // frame)
            end = clip.src_in + clip.out_frames * frame
            for cut in project.cuts.values():
                here = (cut.sheet_id, cut.recording_id, cut.state) == (
                    *(sheet.id, clip.recording_id, "applied"),
                )
                # The pause that was cut here is heard again: this cut is no more.
                if here and clip.src_in <= cut.src_in < end:
                    cut.state = "restored"
            return ""
    return "it ends while somebody is speaking"


def _after(project: Project, sheet: Sheet, words: list[Word]) -> str:
    """What is said next in the recording, to see whether the thought was over."""
    clip = project.clips[sheet.main[-1]]
    end = clip.src_in + clip.out_frames * time.frame_ticks(sheet.rate)
    return " ".join([word.text for word in words if word.src_in >= end][:THEN])


def _divide(
    project: Project, sheet: Sheet, words: list[Word], transcript: str, style: Style, face
) -> list[Screen]:
    recording_id = project.clips[sheet.main[0]].recording_id
    left, _fillers = left_of(project, sheet, recording_id, transcript, words)
    numbers = [number for number, there in enumerate(left) if there]
    return captions.divide(words, numbers, face, style, captions.room(sheet.canvas, style))


def _placed(old: list[Screen], new: list[Written]) -> list[Screen]:
    kept = [
        screen
        for screen in old
        if not any(item.first <= screen.last and screen.first <= item.last for item in new)
    ]
    made = [Screen(**item.model_dump()) for item in new]
    return sorted([*kept, *made], key=lambda screen: screen.first)


def _refuse(project: Project, chosen: list[Short], folder: Path) -> None:
    wrong = [
        {"sheet": short.sheet_id, **item}
        for short in chosen
        for item in captions.problems(
            short, project.sheets[short.sheet_id].canvas, *_faces(folder, short.style)
        )
    ]
    if wrong:
        raise CadrikaError(
            "does_not_fit",
            f"{len(wrong)} lines cannot be written so: {wrong[0]['problem']}",
            hint="shorter lines, or a smaller size with shorts.style",
            details=wrong,
        )


def _seconds(project: Project, sheet: Sheet) -> float:
    frames = sum(project.clips[name].out_frames for name in sheet.main)
    return round(frames * time.frame_ticks(sheet.rate) / time.TICKS, 1)


def module(voice: Voice) -> Module:
    def add(context: JobContext, arguments: Add) -> dict:
        project = context.project()
        film = only(project.sheets, arguments.sheet, "sheet")
        if not film.main or short_of(project, film):
            raise CadrikaError("no_film", "shorts are taken from a film with clips on it")
        recording = project.recordings[project.clips[film.main[0]].recording_id]
        media = pauses.only_media(project, recording)
        known = pauses.words_of(project, media, context.folder)
        if known is None:
            raise CadrikaError("no_words", "there is no transcript", hint="speech.transcribe")
        transcript, words = known[0], known[1].words
        if transcript != arguments.transcript:
            raise CadrikaError("other_words", f"the transcript is {transcript} now")
        left, _fillers = left_of(project, film, recording.id, transcript, words)
        if wrong := [
            {"argument": f"shorts.{number}.pieces.{place}", "problem": problem}
            for number, item in enumerate(arguments.shorts)
            for place, piece in enumerate(item.pieces)
            if (problem := _quoted(words, piece, left))
        ]:
            raise CadrikaError("not_the_words", wrong[0]["problem"], details=wrong)
        levels = pauses.loudness(voice(media, context))
        silent = pauses.silences(levels, pauses.measured_levels(levels, None)["quieter_than"])
        style = Style(
            hook=Letters(font=_keep(context.folder, _own(HOOK[0])), size=HOOK[1]),
            captions=Letters(
                font=_keep(context.folder, _own(CAPTIONS[0])), size=CAPTIONS[1], upper=True
            ),
        )
        face = _face(context.folder, style.captions.font)

        def edit(project: Project) -> dict:
            told, made = [], []
            for item in arguments.shorts:
                spans = [_span(words, piece, silent) for piece in item.pieces]
                sheet = _take(project, project.sheets[film.id], recording, item.name, spans)
                loose = _settle(project, sheet, silent)
                short = Short(
                    id=new_id("short"),
                    sheet_id=sheet.id,
                    transcript_id=transcript,
                    reason=item.reason,
                    hook=item.hook,
                    style=style.model_copy(deep=True),
                    screens=_divide(project, sheet, words, transcript, style, face),
                )
                project.shorts[short.id] = short
                made.append(short)
                length = _seconds(project, sheet)
                unended = "the last sentence is not over" if captions.unfinished(short) else ""
                doubts = [*(span[2] for span in spans), loose, unended]
                doubt = "; ".join(filter(None, doubts))
                told.append(
                    {
                        "sheet": sheet.id,
                        "name": item.name,
                        "seconds": length,
                        "screens": len(short.screens),
                        "then": _after(project, sheet, words),
                        **({"doubt": doubt} if doubt else {}),
                        **({} if SHORTEST <= length <= LONGEST else {"unusual": "its length"}),
                    }
                )
            _refuse(project, made, context.folder)
            return {"shorts": told}

        return context.commit(edit)

    def write(context: JobContext, arguments: Write) -> dict:
        project = context.project()
        film = _short(project, only(project.sheets, arguments.shorts[0].sheet, "sheet"))
        media = project.media[project.transcripts[film.transcript_id].media_id]
        levels = pauses.loudness(voice(media, context))
        silent = pauses.silences(levels, pauses.measured_levels(levels, None)["quieter_than"])

        def edit(project: Project) -> dict:
            changed, loose = [], []
            for item in arguments.shorts:
                sheet = only(project.sheets, item.sheet, "sheet")
                short = _short(project, sheet)
                words = _words(project, short, context.folder)
                left, _fillers = left_of(
                    project,
                    sheet,
                    project.clips[sheet.main[0]].recording_id,
                    short.transcript_id,
                    words,
                )
                # What was cut out since is not written any more.
                short.screens = [
                    screen for screen in short.screens if any(left[screen.first : screen.last + 1])
                ]
                if item.hook is not None:
                    short.hook = item.hook
                if item.reason is not None:
                    short.reason = item.reason
                if item.screens:
                    short.screens = _placed(short.screens, item.screens)
                elif item.screens is not None:
                    face = _face(context.folder, short.style.captions.font)
                    short.screens = _divide(
                        project, sheet, words, short.transcript_id, short.style, face
                    )
                if any(screen.last >= len(words) for screen in short.screens):
                    raise CadrikaError("bad_arguments", f"there are {len(words)} words")
                # The end may have been cut since, or a sentence taken away from it.
                doubt = _settle(project, sheet, silent)
                if captions.unfinished(short):
                    doubt = "the last sentence is not over"
                if doubt:
                    then = _after(project, sheet, words)
                    loose.append({"sheet": sheet.id, "doubt": doubt, "then": then})
                captions.timed(project, sheet, words)
                changed.append(short)
            _refuse(project, changed, context.folder)
            return {"written": len(changed), **({"loose": loose} if loose else {})}

        return context.commit(edit)

    def style(context: JobContext, arguments: SetStyle) -> dict:
        fonts = {
            name: _keep(context.folder, _asked(path))
            for name, path in (
                ("hook", arguments.hook_font),
                ("captions", arguments.captions_font),
            )
            if path
        }

        def edit(project: Project) -> dict:
            names = arguments.sheets or [item.sheet_id for item in project.shorts.values()]
            chosen = [_short(project, only(project.sheets, name, "sheet")) for name in names]
            if not chosen:
                raise CadrikaError("no_shorts", "there are no shorts", hint="shorts.add")
            for short in chosen:
                for name in ("color", "accent", "shade", "top", "bottom", "side"):
                    if (value := getattr(arguments, name)) is not None:
                        setattr(short.style, name, value)
                for name in ("hook", "captions"):
                    look: Letters = getattr(short.style, name)
                    look.font = fonts.get(name, look.font)
                    look.size = getattr(arguments, f"{name}_size") or look.size
                    if case := getattr(arguments, f"{name}_letters"):
                        look.upper = case == "capitals"
            _refuse(project, chosen, context.folder)
            return {"changed": len(chosen)}

        return context.commit(edit)

    return Module(
        "shorts",
        (
            Tool(
                *("shorts.add", "Make upright films of moments of a film", "job", Add, add),
                changes=True,
            ),
            Tool(
                *("shorts.write", "Change the words on a short", "job", Write, write),
                changes=True,
            ),
            Tool(
                *("shorts.style", "Change how the words look", "job", SetStyle, style),
                changes=True,
            ),
            Tool("captions.text", "What is written on a short, and when", "files", Read, read),
        ),
    )


def _short(project: Project, sheet: Sheet) -> Short:
    if (short := short_of(project, sheet)) is None:
        raise CadrikaError("not_a_short", f"{sheet.id} is not a short", hint="shorts.add")
    return short


def _letters(short: Short, folder: Path, canvas: Canvas) -> dict:
    """About how many letters go in a line, by the mean width of those in use now."""
    told = {}
    for name, look, lines in (
        ("hook", short.style.hook, short.hook),
        ("captions", short.style.captions, [item.text for item in short.screens]),
    ):
        text = captions.plain(captions.written(" ".join(lines), look.upper))
        width = _face(folder, look.font).width(text, look.size)
        told[name] = int(captions.room(canvas, short.style) * len(text) / width) if width else 0
    return told


def _words(project: Project, short: Short, folder: Path) -> list[Word]:
    return load(folder, project.transcripts[short.transcript_id]).words


def read(project: Project, files: Files, arguments: Read) -> dict:
    """The screens to look through, and beside them what was heard when it is not the same."""
    sheet = only(project.sheets, arguments.sheet, "sheet")
    short = _short(project, sheet)
    words = _words(project, short, files.path)
    shown = {item.number: item for item in captions.timed(project, sheet, words)}
    recording_id = project.clips[sheet.main[0]].recording_id
    left, _fillers = left_of(project, sheet, recording_id, short.transcript_id, words)
    rate, lines = sheet.rate, []
    for number, screen in enumerate(short.screens):
        numbers = (n for n in range(screen.first, screen.last + 1) if left[n])
        heard = " ".join(words[n].text for n in numbers)
        text = captions.plain(screen.text)
        item = shown.get(number)
        clock = f"{item.first * rate[1] / rate[0]:7.2f}s" if item else "        "
        beside = "" if bare(text) == bare(heard) else f"   (heard: {heard})"
        lines.append(f"{screen.first}-{screen.last}  {clock}  {item.text if item else ''}{beside}")
    return {
        "revision": project.revision,
        "hook": short.hook,
        "seconds": _seconds(project, sheet),
        # As it is drawn; how wide a line may be is told in letters of a usual width.
        "letters_in_a_line": _letters(short, files.path, sheet.canvas),
        "screens": lines,
        "then": _after(project, sheet, words),
    }
