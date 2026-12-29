"""Putting what a search found forward: beside what people decided, never over it."""

from collections import Counter

from cadrika.core import cuts
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Project, Recording, Sheet, recording_length
from cadrika.core.sheets import merged, on_frames


def place(
    project: Project, sheet: Sheet, recording: Recording, found: list[cuts.Found], edge: str
) -> dict:
    """What the last search found takes the place of what the same search found before."""
    if sheet.rate is None:
        raise CadrikaError("nothing_to_cut", "the sheet has no clips")
    here = [
        cut
        for cut in project.cuts.values()
        if (cut.sheet_id, cut.recording_id, cut.kind) == (sheet.id, recording.id, "cut_all")
    ]
    for cut in here:
        if cut.edge == edge and cut.state == "proposed":
            del project.cuts[cut.id]
    rest = [cut for cut in here if cut.id in project.cuts]
    # What was turned down stays so when another search puts its edges elsewhere.
    turned_down = [
        (cut.src_in, cut.src_out)
        for cut in rest
        if cut.edge == edge and cut.state in ("rejected", "restored")
    ]
    kept_safe = [
        (keep.src_in, keep.src_out)
        for keep in project.protected.values()
        if keep.recording_id == recording.id
    ]
    gone = merged(
        [(cut.src_in, cut.src_out) for cut in rest if cut.state in ("proposed", "applied")]
    )
    length = recording_length(project, recording)
    shown = cuts.on_sheet(project, sheet).get(recording.id, [])
    left_out: Counter = Counter()
    chosen = []
    for piece in found:
        if _meets(piece, turned_down):
            left_out["rejected_before"] += 1
        elif _meets(piece, kept_safe):
            left_out["protected"] += 1
        elif _inside(on_frames(sheet.rate, piece.src_in, piece.src_out, length), gone):
            left_out["inside_other_cuts"] += 1
        elif not _meets(piece, shown):
            left_out["not_on_the_sheet"] += 1
        else:
            chosen.append(piece)
    return cuts.put_forward(project, sheet, recording, chosen) | {"left_out": dict(left_out)}


def _meets(piece: cuts.Found, ranges: list[tuple[int, int]]) -> bool:
    return any(start < piece.src_out and piece.src_in < end for start, end in ranges)


def _inside(edges: tuple[int, int], ranges: list[tuple[int, int]]) -> bool:
    return any(start <= edges[0] and edges[1] <= end for start, end in ranges)
