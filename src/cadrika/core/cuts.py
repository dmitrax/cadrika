"""Cuts by the hundred: proposed, looked at as a whole, and made in one edit.

A proposal waits in the project and changes nothing on the sheet. `cuts.preview` tells what
would go and gives a code of exactly that. `cuts.apply` takes the code and nothing else, so
nobody can apply what was not looked at, or what has changed since.
"""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

from pydantic import Field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import (
    Cut,
    Project,
    Protected,
    Recording,
    Sheet,
    WordRange,
    new_id,
    recording_length,
)
from cadrika.core.sheets import merged, on_frames, only, put_back, take_out
from cadrika.core.tools import Arguments, Clock, Module, Tool

SHOWN = 10


class Wanted(Arguments):
    src_in: Clock
    """where the cut begins in the recording: 62.5, 1:02.5 or 15000000t"""
    src_out: Clock
    """where it ends"""
    reason: str = Field(min_length=1)
    """why, for whoever looks at it later"""


class Propose(Arguments):
    cuts: list[Wanted] = Field(min_length=1)
    """a list of {src_in, src_out, reason}"""
    recording: str | None = None
    """may be left out when there is only one"""
    sheet: str | None = None
    """may be left out when there is only one"""


@dataclass(frozen=True)
class Found:
    """A cut to propose, in ticks of the recording, before it is put on whole frames."""

    src_in: int
    src_out: int
    reason: str
    edge: Literal["manual", "pause", "word"] = "manual"
    words: WordRange | None = None
    doubt: str = ""


def propose(project: Project, arguments: Propose) -> dict:
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    recording = only(project.recordings, arguments.recording, "recording")
    found = [
        Found(time.parse_clock(cut.src_in), time.parse_clock(cut.src_out), cut.reason)
        for cut in arguments.cuts
    ]
    return put_forward(project, sheet, recording, found)


def put_forward(project: Project, sheet: Sheet, recording: Recording, found: list[Found]) -> dict:
    """What was already proposed, applied or rejected with the same edges is left as it is."""
    if sheet.rate is None:
        raise CadrikaError("nothing_to_cut", "the sheet has no clips")
    length = recording_length(project, recording)
    known = {
        (cut.src_in, cut.src_out): cut.state
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.recording_id, cut.kind) == (sheet.id, recording.id, "cut_all")
    }
    before, wrong = Counter(), []
    for number, asked in enumerate(found):
        edges = on_frames(sheet.rate, asked.src_in, asked.src_out, length)
        if edges[1] <= edges[0]:
            wrong.append(
                {"argument": f"cuts.{number}", "problem": "holds no whole frame of the recording"}
            )
        elif edges in known:
            before[known[edges]] += 1
        else:
            cut = Cut(
                id=new_id("cut"),
                sheet_id=sheet.id,
                recording_id=recording.id,
                src_in=edges[0],
                src_out=edges[1],
                src_asked_in=asked.src_in,
                src_asked_out=asked.src_out,
                edge=asked.edge,
                words=asked.words,
                reason=asked.reason,
                doubt=asked.doubt,
                state="proposed",
            )
            project.cuts[cut.id] = cut
            known[edges] = "proposed"
    if wrong:
        raise CadrikaError("empty_range", f"{len(wrong)} of the cuts are empty", details=wrong)
    return {"proposed": len(found) - before.total(), "known_before": dict(before)}


def _proposed(project: Project, sheet: Sheet) -> list[Cut]:
    return _in_order(
        cut
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.kind, cut.state) == (sheet.id, "cut_all", "proposed")
    )


def _in_order(cuts) -> list[Cut]:
    return sorted(cuts, key=lambda cut: (cut.recording_id, cut.src_in, cut.src_out, cut.id))


def _show(cut: Cut) -> dict:
    return {
        "id": cut.id,
        "src": f"{time.format_clock(cut.src_in)} - {time.format_clock(cut.src_out)}",
        "seconds": _seconds(cut.src_out - cut.src_in),
        "reason": cut.reason,
        **({"doubt": cut.doubt} if cut.doubt else {}),
    }


def _seconds(ticks: int) -> float:
    """For people: to a millisecond."""
    return time.half_up(Fraction(ticks * 1000, time.TICKS)) / 1000


class List(Arguments):
    state: Literal["proposed", "applied", "restored", "rejected"] = "proposed"
    sheet: str | None = None
    """may be left out when there is only one"""
    doubtful: bool = False
    """only those whose join may be heard"""
    cursor: int = Field(0, ge=0)
    """the number of the first cut to show, as `next` of the page before"""
    limit: int = Field(100, ge=1, le=1000)


def show(project: Project, arguments: List) -> dict:
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    found = _in_order(
        cut
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.state) == (sheet.id, arguments.state)
        and (cut.doubt or not arguments.doubtful)
    )
    following = arguments.cursor + arguments.limit
    return {
        "revision": project.revision,
        "total": len(found),
        "cuts": [_show(cut) for cut in found[arguments.cursor : following]],
        "next": following if following < len(found) else None,
    }


class Reject(Arguments):
    cuts: list[str] = Field(min_length=1)
    """the ids of proposed cuts"""


def reject(project: Project, arguments: Reject) -> dict:
    wrong = [
        {"cut": name, "state": project.cuts[name].state if name in project.cuts else None}
        for name in arguments.cuts
        if name not in project.cuts or project.cuts[name].state != "proposed"
    ]
    if wrong:
        raise CadrikaError(
            "not_proposed",
            "only a proposed cut can be rejected",
            hint="an applied one comes back with cuts.restore",
            details=wrong,
        )
    for name in arguments.cuts:
        project.cuts[name].state = "rejected"
    return {"rejected": len(set(arguments.cuts))}


class Restore(Arguments):
    cuts: list[str] = Field(min_length=1)
    """the ids of applied cuts, from cuts.list"""


def restore(project: Project, arguments: Restore) -> dict:
    """Give the time of single cuts back, whatever was edited since. What another applied cut
    also covers stays out."""
    names = list(dict.fromkeys(arguments.cuts))
    wrong = [
        {"cut": name, "state": cut.state if cut else None}
        for name in names
        if (cut := project.cuts.get(name)) is None
        or (cut.state, cut.kind) != ("applied", "cut_all")
    ]
    if wrong:
        raise CadrikaError(
            "not_applied", "only an applied cut can be restored", hint="cuts.list", details=wrong
        )
    places: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for name in names:
        cut = project.cuts[name]
        cut.state = "restored"
        places.setdefault((cut.sheet_id, cut.recording_id), []).append((cut.src_in, cut.src_out))
    returned = 0
    for (sheet_id, recording_id), ranges in places.items():
        out = [
            (cut.src_in, cut.src_out)
            for cut in project.cuts.values()
            if (cut.sheet_id, cut.recording_id, cut.kind, cut.state)
            == (sheet_id, recording_id, "cut_all", "applied")
        ]
        returned += put_back(project, project.sheets[sheet_id], recording_id, ranges, out)
    return {"restored": len(names), "returned_frames": returned}


def _conflicts(project: Project, cuts: list[Cut]) -> list[dict]:
    """Whoever proposes hundreds of cuts at once has not looked at each: a protected range
    holds against all of them. `sheet.cut` is for the one that is meant."""
    found = []
    for keep in project.protected.values():
        for cut in cuts:
            if cut.recording_id != keep.recording_id:
                continue
            # On the same frames as the cut: two ranges that meet must not seem to overlap.
            rate = project.sheets[cut.sheet_id].rate
            src_in, src_out = on_frames(rate, keep.src_in, keep.src_out, keep.src_out)
            if src_in < cut.src_out and cut.src_in < src_out:
                found.append({**_show(cut), "protected": keep.id, "why_protected": keep.reason})
    return found


def _code(project: Project, sheet: Sheet, cuts: list[Cut]) -> str:
    """Of the cuts, of the sheet they fall on, and of what is protected from them."""
    seen = [
        [sheet.id, sheet.rate],
        [project.clips[name].model_dump(mode="json") for name in sheet.main],
        [cut.model_dump(mode="json") for cut in cuts],
        [project.protected[name].model_dump(mode="json") for name in sorted(project.protected)],
    ]
    text = json.dumps(seen, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _make(project: Project, sheet: Sheet, cuts: list[Cut]) -> int:
    removed = 0
    for recording_id in sorted({cut.recording_id for cut in cuts}):
        ranges = [(cut.src_in, cut.src_out) for cut in cuts if cut.recording_id == recording_id]
        removed += take_out(project, sheet, recording_id, ranges)[0]
    for cut in cuts:
        cut.state = "applied"
    return removed


class Preview(Arguments):
    sheet: str | None = None
    """may be left out when there is only one"""


def preview(project: Project, arguments: Preview) -> dict:
    """The trial run. It works on a copy, the same way `apply` works on the project."""
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    cuts = _proposed(project, sheet)
    if not cuts:
        raise CadrikaError("nothing_to_cut", "no cuts are proposed for this sheet")
    seen = _code(project, sheet, cuts)
    before = _length(project, sheet)
    trial = project.model_copy(deep=True)
    reasons = _by_reason(trial, trial.sheets[sheet.id])
    return {
        "revision": project.revision,
        "seen": seen,
        "cuts": len(cuts),
        "removed_frames": sum(entry["frames"] for entry in reasons.values()),
        "length": {
            "before": time.format_clock(before),
            "after": time.format_clock(_length(trial, trial.sheets[sheet.id])),
        },
        "reasons": {
            reason: {
                "cuts": entry["cuts"],
                "seconds": _seconds(entry["frames"] * time.frame_ticks(sheet.rate)),
            }
            for reason, entry in reasons.items()
        },
        "longest": [
            _show(cut) for cut in sorted(cuts, key=lambda cut: cut.src_in - cut.src_out)[:SHOWN]
        ],
        "shortest_left": _shortest(trial, trial.sheets[sheet.id]),
        "not_on_the_sheet": _absent(project, sheet, cuts),
        "conflicts": _conflicts(project, cuts),
    }


def _by_reason(project: Project, sheet: Sheet) -> dict[str, dict]:
    """Make the proposed cuts, one reason after another, and tell what each of them took.

    A time that two cuts cover goes to what was meant, then to a filler, then to a pause.
    """
    order = ("manual", "word", "pause")
    groups: dict[str, list[Cut]] = {}
    for cut in sorted(_proposed(project, sheet), key=lambda cut: order.index(cut.edge)):
        # The same words are written in many ways: `filler: Uh` and `filler: uh.` are one row.
        reason = cut.reason.partition(":")[0] if cut.edge == "word" else cut.reason
        groups.setdefault(reason, []).append(cut)
    return {
        reason: {"cuts": len(cuts), "frames": _make(project, sheet, cuts)}
        for reason, cuts in groups.items()
    }


def _length(project: Project, sheet: Sheet) -> int:
    clips = (project.clips[name] for name in sheet.main)
    return sum(clip.out_frames for clip in clips if clip.enabled) * time.frame_ticks(sheet.rate)


def _shortest(project: Project, sheet: Sheet) -> list[dict]:
    """What is left between two cuts, when it is short, is where a cut is heard."""
    frame = time.frame_ticks(sheet.rate)
    clips = sorted((project.clips[name] for name in sheet.main), key=lambda clip: clip.out_frames)
    return [
        {"src_in": time.format_clock(clip.src_in), "seconds": _seconds(clip.out_frames * frame)}
        for clip in clips[:SHOWN]
    ]


def on_sheet(project: Project, sheet: Sheet) -> dict[str, list[tuple[int, int]]]:
    """What of each recording is on the main track."""
    frame = time.frame_ticks(sheet.rate) if sheet.rate else 0
    kept: dict[str, list[tuple[int, int]]] = {}
    for clip in (project.clips[name] for name in sheet.main):
        kept.setdefault(clip.recording_id, []).append(
            (clip.src_in, clip.src_in + clip.out_frames * frame)
        )
    return {name: merged(ranges) for name, ranges in kept.items()}


def _absent(project: Project, sheet: Sheet, cuts: list[Cut]) -> list[dict]:
    """Cuts that would take nothing: their time is off the sheet already."""
    kept = on_sheet(project, sheet)
    return [
        _show(cut)
        for cut in cuts
        if not any(
            start < cut.src_out and cut.src_in < end
            for start, end in kept.get(cut.recording_id, [])
        )
    ]


class Apply(Arguments):
    seen: str
    """the code `cuts.preview` gave: it stands for exactly what was shown"""
    sheet: str | None = None
    """may be left out when there is only one"""


def apply(project: Project, arguments: Apply) -> dict:
    sheet: Sheet = only(project.sheets, arguments.sheet, "sheet")
    cuts = _proposed(project, sheet)
    if not cuts:
        raise CadrikaError("nothing_to_cut", "no cuts are proposed for this sheet")
    if arguments.seen != _code(project, sheet, cuts):
        raise CadrikaError(
            "not_seen",
            "this is not what the preview showed",
            hint="run cuts.preview again and look at it",
        )
    if conflicts := _conflicts(project, cuts):
        raise CadrikaError(
            "protected",
            f"{len(conflicts)} times a cut enters a protected range",
            hint="reject these cuts",
            details=conflicts,
        )
    return {"applied": len(cuts), "removed_frames": _make(project, sheet, cuts)}


class Protect(Arguments):
    src_in: Clock
    """where the range begins in the recording: 62.5, 1:02.5 or 15000000t"""
    src_out: Clock
    """where it ends"""
    reason: str = Field(min_length=1)
    """why it must stay"""
    recording: str | None = None
    """may be left out when there is only one"""


def protect(project: Project, arguments: Protect) -> dict:
    recording = only(project.recordings, arguments.recording, "recording")
    src_in = time.parse_clock(arguments.src_in)
    src_out = min(time.parse_clock(arguments.src_out), recording_length(project, recording))
    if src_out <= src_in:
        raise CadrikaError("empty_range", "the range is empty or outside the recording")
    made = Protected(
        id=new_id("keep"),
        recording_id=recording.id,
        src_in=src_in,
        src_out=src_out,
        reason=arguments.reason,
    )
    project.protected[made.id] = made
    return {"protected": made.model_dump(mode="json")}


MODULE = Module(
    "cuts",
    (
        Tool(
            *("cuts.propose", "Put cuts forward, the sheet stays", "write", Propose, propose),
            changes=True,
        ),
        Tool("cuts.list", "Cuts of a sheet by their state", "read", List, show),
        Tool(
            *("cuts.reject", "Turn proposed cuts down", "write", Reject, reject),
            changes=True,
        ),
        Tool(
            *("cuts.restore", "Give single applied cuts back", "write", Restore, restore),
            changes=True,
        ),
        Tool("cuts.preview", "What the proposed cuts would do", "read", Preview, preview),
        Tool(
            *("cuts.apply", "Make the cuts the preview showed, as one edit", "write"),
            *(Apply, apply),
            changes=True,
        ),
        Tool(
            *("protect.add", "Keep a range from cuts made in bulk", "write", Protect, protect),
            changes=True,
        ),
    ),
)
