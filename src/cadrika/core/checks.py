"""One check with two answers: is the project right, and can a sheet be rendered.

The same function runs before a write, in a dry run and before a render, so nothing can be
accepted by one and refused by another.
"""

import itertools
from collections import Counter
from dataclasses import dataclass, field

from cadrika.core import time
from cadrika.core.errors import CadrikaError
from cadrika.core.model import SECTIONS, Box, Clip, Project, Sheet, recording_length


@dataclass
class Report:
    problems: list[dict] = field(default_factory=list)
    blockers: dict[str, list[dict]] = field(default_factory=dict)
    warnings: list[dict] = field(default_factory=list)


def _note(code: str, where: str, message: str) -> dict:
    return {"code": code, "where": where, "message": message}


def require_right(project: Project) -> Report:
    report = check(project)
    if report.problems:
        raise CadrikaError(
            "wrong_project", "the project would not be right", details=report.problems
        )
    return report


def require_renderable(project: Project, sheet: Sheet) -> None:
    report = require_right(project)
    if blockers := report.blockers[sheet.id]:
        raise CadrikaError("not_renderable", blockers[0]["message"], details=blockers)


def check(project: Project) -> Report:
    report = Report()
    _check_ids(project, report)
    _check_references(project, report)
    if report.problems:
        # The rest follows references, and some of them lead nowhere.
        return report
    _check_ranges(project, report)
    _check_people(project, report)
    if not report.problems:
        for sheet in project.sheets.values():
            report.blockers[sheet.id] = _blockers(project, sheet)
        _warn_about_cuts(project, report)
    return report


def _check_ids(project: Project, report: Report) -> None:
    seen = Counter()
    for section in SECTIONS:
        for key, entity in getattr(project, section).items():
            seen[entity.id] += 1
            if key != entity.id:
                report.problems.append(_note("wrong_key", key, f"{section}: the id differs"))
    seen.update(track.id for sheet in project.sheets.values() for track in sheet.tracks)
    for key, count in seen.items():
        if count > 1:
            report.problems.append(_note("same_id", key, "the id is used twice"))


def _references(project: Project):
    """Every reference in the project: who holds it, the section, the id."""
    for recording in project.recordings.values():
        for member in recording.members:
            yield recording.id, "media", member.media_id
    for sheet in project.sheets.values():
        for clip_id in _clips_of(sheet):
            yield sheet.id, "clips", clip_id
    for clip in project.clips.values():
        yield clip.id, "recordings", clip.recording_id
        if clip.anchor and clip.anchor.kind == "clip":
            yield clip.id, "clips", clip.anchor.clip_id
        elif clip.anchor:
            yield clip.id, "recordings", clip.anchor.recording_id
    for cut in project.cuts.values():
        yield cut.id, "sheets", cut.sheet_id
        yield cut.id, "recordings", cut.recording_id
        if cut.media_id:
            yield cut.id, "media", cut.media_id
        if cut.words:
            yield cut.id, "transcripts", cut.words.transcript_id
    for section in ("protected", "comments", "masks", "scenes"):
        for entity in getattr(project, section).values():
            yield entity.id, "recordings", entity.recording_id
    for mask in project.masks.values():
        yield mask.id, "media", mask.media_id
    for scene in project.scenes.values():
        yield scene.id, "sheets", scene.sheet_id
        for window in scene.windows:
            yield scene.id, "media", window.media_id
    for chapter in project.chapters.values():
        yield chapter.id, "sheets", chapter.sheet_id
        yield chapter.id, "recordings", chapter.recording_id
    for short in project.shorts.values():
        yield short.id, "sheets", short.sheet_id
        yield short.id, "transcripts", short.transcript_id
    for transcript in project.transcripts.values():
        yield transcript.id, "media", transcript.media_id


def _clips_of(sheet: Sheet) -> list[str]:
    return [*sheet.main, *(clip for track in sheet.tracks for clip in track.clips)]


def _check_references(project: Project, report: Report) -> None:
    for holder, section, wanted in _references(project):
        if wanted not in getattr(project, section):
            report.problems.append(_note("no_entity", holder, f"no {wanted} in {section}"))
    placed = Counter(clip for sheet in project.sheets.values() for clip in _clips_of(sheet))
    for clip_id in project.clips:
        if placed[clip_id] != 1:
            message = f"the clip is on {placed[clip_id]} tracks, not on one"
            report.problems.append(_note("clip_place", clip_id, message))


def _check_ranges(project: Project, report: Report) -> None:
    lengths = {
        recording.id: recording_length(project, recording)
        for recording in project.recordings.values()
    }

    def note(code: str, where: str, message: str) -> None:
        report.problems.append(_note(code, where, message))

    for recording in project.recordings.values():
        members = [member.media_id for member in recording.members]
        if len(members) != len(set(members)):
            note("same_member", recording.id, "one file is in the recording twice")
    for sheet in project.sheets.values():
        clips = _clips_of(sheet)
        if clips and (sheet.rate is None or sheet.canvas is None):
            note("no_rate", sheet.id, "a sheet with clips has no rate or canvas")
            continue
        for clip_id in clips:
            clip = project.clips[clip_id]
            end = clip.src_in + clip.out_frames * time.frame_ticks(sheet.rate)
            if end > lengths[clip.recording_id]:
                note("past_end", clip.id, "the clip ends after its recording")
            if (clip.anchor is None) != (clip_id in sheet.main):
                note("wrong_anchor", clip.id, "clips off the main track have an anchor, only they")
    _check_layers(project, note)
    for section in ("cuts", "protected", "masks", "scenes"):
        for entity in getattr(project, section).values():
            if not entity.src_in < entity.src_out <= lengths[entity.recording_id]:
                note("wrong_range", entity.id, "the range is empty or leaves its recording")
    for chapter in project.chapters.values():
        if chapter.src_at >= lengths[chapter.recording_id]:
            note("past_end", chapter.id, "the chapter begins after its recording")
    for sheet_id, count in Counter(item.sheet_id for item in project.shorts.values()).items():
        if count > 1:
            note("two_shorts", sheet_id, "a sheet is one short, not more")
    for short in project.shorts.values():
        reached = -1
        for screen in short.screens:
            if not reached < screen.first <= screen.last:
                note("wrong_range", short.id, "the screens do not go by the words")
                break
            reached = screen.last
    for comment in project.comments.values():
        if comment.src_out is not None and comment.src_out <= comment.src_in:
            note("wrong_range", comment.id, "the range is empty")
    for cut in project.cuts.values():
        members = {member.media_id for member in project.recordings[cut.recording_id].members}
        if cut.media_id not in (members if cut.kind == "mute_one" else {None}):
            note("wrong_cut", cut.id, "a mute names one file of its recording, a cut names none")
        if cut.words and cut.words.last < cut.words.first:
            note("wrong_range", cut.id, "the words are in the wrong order")


def _check_layers(project: Project, note) -> None:
    def fits(box: Box, width: int, height: int) -> bool:
        return box.x + box.width <= width and box.y + box.height <= height

    def in_picture(where: str, recording_id: str, media_id: str, box: Box) -> None:
        if media_id not in {item.media_id for item in project.recordings[recording_id].members}:
            note("wrong_media", where, "the file is not in the recording")
            return
        video = project.media[media_id].video
        if not fits(box, video.width, video.height):
            note("wrong_box", where, f"it leaves the picture of {video.width}x{video.height}")

    for mask in project.masks.values():
        in_picture(mask.id, mask.recording_id, mask.media_id, mask.box)
    for scene in project.scenes.values():
        for window in scene.windows:
            in_picture(scene.id, scene.recording_id, window.media_id, window.source)
            canvas = project.sheets[scene.sheet_id].canvas
            if canvas is None or not fits(window.place, canvas.width, canvas.height):
                note("wrong_box", scene.id, "a window leaves the canvas")
        if scene.behind:
            in_picture(scene.id, scene.recording_id, scene.windows[0].media_id, scene.behind)
    order = sorted(
        project.scenes.values(), key=lambda item: (item.sheet_id, item.recording_id, item.src_in)
    )
    for left, right in itertools.pairwise(order):
        same = (left.sheet_id, left.recording_id) == (right.sheet_id, right.recording_id)
        if same and right.src_in < left.src_out:
            note("two_scenes", right.id, f"it begins before {left.id} ends")


def _check_people(project: Project, report: Report) -> None:
    """Agents propose, a person approves."""
    for approval in project.approvals.values():
        if approval.by.kind != "human":
            report.problems.append(_note("not_a_person", approval.id, "only a person approves"))
    for comment in project.comments.values():
        by = comment.accepted_by
        if (comment.state == "accepted") != (by is not None and by.kind == "human"):
            report.problems.append(
                _note("not_a_person", comment.id, "a comment is accepted by a person")
            )
        if (comment.state == "handed") != (comment.handed_until is not None):
            report.problems.append(
                _note("no_term", comment.id, "a comment handed to an agent has a term")
            )


def _blockers(project: Project, sheet: Sheet) -> list[dict]:
    """What the schema can say and the renderer cannot do yet."""
    found = []

    def block(code: str, where: str, message: str) -> None:
        note = _note(code, where, message)
        if note not in found:
            found.append(note)

    clips = [project.clips[clip_id] for clip_id in sheet.main]
    if not any(clip.enabled for clip in clips):
        block("empty_sheet", sheet.id, "the sheet has no enabled clips")
    if any(track.enabled and track.clips for track in sheet.tracks):
        block("only_main", sheet.id, "only the main track can be rendered so far")
    for clip in clips:
        if clip.enabled:
            _block_clip(project, sheet, clip, block)
    for cut in project.cuts.values():
        if cut.sheet_id == sheet.id and cut.kind == "mute_one" and cut.state == "applied":
            block("no_mute", cut.id, "silencing one file cannot be rendered so far")
    return found


def _block_clip(project: Project, sheet: Sheet, clip: Clip, block) -> None:
    recording = project.recordings[clip.recording_id]
    if len(recording.members) > 1 or recording.members[0].src_offset:
        block("one_file", recording.id, "only a recording of one file can be rendered so far")
        return
    grid = project.media[recording.members[0].media_id].grid
    if grid.rate != sheet.rate:
        block(
            "other_rate",
            recording.id,
            f"the recording runs at {grid.rate[0]}/{grid.rate[1]}, "
            f"the sheet at {sheet.rate[0]}/{sheet.rate[1]}",
        )
    if clip.src_audio_shift:
        block("no_shift", clip.id, "a shift of the sound cannot be rendered so far")


def _warn_about_cuts(project: Project, report: Report) -> None:
    """The clips decide what is seen. A cut that says otherwise is worth a look."""
    kept: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for sheet in project.sheets.values():
        for clip_id in sheet.main:
            clip = project.clips[clip_id]
            end = clip.src_in + clip.out_frames * time.frame_ticks(sheet.rate)
            kept.setdefault((sheet.id, clip.recording_id), []).append((clip.src_in, end))
    for cut in project.cuts.values():
        if cut.kind == "cut_all" and cut.state == "applied":
            ranges = kept.get((cut.sheet_id, cut.recording_id), [])
            if any(start < cut.src_out and cut.src_in < end for start, end in ranges):
                report.warnings.append(
                    _note("cut_is_heard", cut.id, "a part of this cut is still on the sheet")
                )
