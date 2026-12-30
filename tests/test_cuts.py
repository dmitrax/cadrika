"""Cuts by the hundred: the same as one by one, and never applied unseen."""

import json
import random

import pytest
import video_lab
from sample_project import sample

from cadrika.core import changes, checks, cuts, sheets
from cadrika.core.errors import CadrikaError
from cadrika.core.model import Member, Project, Recording, Sheet
from cadrika.store.folder import Call, ProjectFolder

FRAME = 8000


@pytest.fixture
def one(cadrika, films):
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films())
    cadrika("sheet.append")
    return cadrika


@pytest.fixture
def propose(one, tmp_path):
    def call(*ranges, **options):
        file = tmp_path / "cuts.json"
        file.write_text(
            json.dumps([{"src_in": a, "src_out": b, "reason": "a pause"} for a, b in ranges])
        )
        return one("cuts.propose", cuts=file, **options)

    return call


def pieces(one):
    return [(clip["src_in"] // FRAME, clip["out_frames"]) for clip in one("project.show")["clips"]]


def test_from_a_list_to_a_film(one, propose, tmp_path):
    folder = ProjectFolder(tmp_path / "project")
    whole = pieces(one)
    assert propose((1, 2), (3.55, "0:04"), (3.9, 4.5))["proposed"] == 3
    assert pieces(one) == whole
    proposed = folder.load()
    seen = one("cuts.preview")
    assert (seen["cuts"], seen["removed_frames"], seen["conflicts"]) == (3, 58, [])
    assert seen["reasons"] == {"a pause": {"cuts": 3, "seconds": 1.933}}
    assert seen["length"] == {"before": "0:00:06.000", "after": "0:00:04.067"}
    assert folder.load() == proposed
    answer = one("cuts.apply", seen=seen["seen"])
    assert (answer["applied"], answer["removed_frames"]) == (3, 58)
    assert pieces(one) == [(0, 30), (60, 47), (135, 45)]
    kept = [*range(30), *range(60, 107), *range(135, 180)]
    assert video_lab.numbers(one("render.start")["file"]) == kept
    one("sheet.undo")
    undone = folder.load()
    undone.revision = proposed.revision
    assert undone == proposed


def test_nothing_is_applied_unseen(one, propose):
    propose((1, 2))
    assert one("cuts.apply")["error"]["code"] == "bad_arguments"
    assert one("cuts.apply", seen="")["error"]["code"] == "not_seen"
    seen = one("cuts.preview")["seen"]
    assert one("cuts.preview")["seen"] == seen
    for later in (
        lambda: propose((3, 4)),
        lambda: one("sheet.cut", src_in=5, src_out=6, reason="by hand"),
        lambda: one("protect.add", src_in=2, src_out=3, reason="a silence that is meant"),
        lambda: one("cuts.reject", cuts=one("cuts.list")["cuts"][0]["id"]),
    ):
        assert later()["ok"]
        assert one("cuts.apply", seen=seen)["error"]["code"] == "not_seen"
        seen = one("cuts.preview")["seen"]
    assert one("cuts.apply", seen=seen)["removed_frames"] == 30
    assert one("cuts.preview")["error"]["code"] == "nothing_to_cut"
    assert one("cuts.apply", seen=seen)["error"]["code"] == "nothing_to_cut"


def test_a_protected_range_holds(one, propose):
    propose((1, 2), (3, 4), (4.5, 5))
    kept = one("protect.add", src_in=2, src_out="3.1", reason="meant")["protected"]
    seen = one("cuts.preview")
    # A cut may end where the protected range begins.
    assert [(item["src"], item["protected"]) for item in seen["conflicts"]] == [
        ("0:00:03.000 - 0:00:04.000", kept["id"])
    ]
    error = one("cuts.apply", seen=seen["seen"])["error"]
    assert (error["code"], error["details"]) == ("protected", seen["conflicts"])
    one("cuts.reject", cuts=seen["conflicts"][0]["id"])
    assert one("cuts.apply", seen=one("cuts.preview")["seen"])["applied"] == 2
    # One cut that is meant is not made in bulk.
    assert one("sheet.cut", src_in=3, src_out=4, reason="meant")["removed_frames"] == 30


def test_a_cut_and_a_protected_range_may_meet_between_two_frames(one, propose):
    """Both name 3.01 s, and the cut ends on the frame after it or before it."""
    for at, frame in (("3.01", 90), ("4.02", 121)):
        propose((float(at) - 0.5, float(at)))
        one("protect.add", src_in=at, src_out=float(at) + 0.3, reason="meant")
        seen = one("cuts.preview")
        assert seen["conflicts"] == []
        assert one("cuts.apply", seen=seen["seen"])["ok"]
        assert frame in [first for first, _length in pieces(one)]


def test_a_rejected_cut_does_not_come_back(one, propose):
    propose((1, 2), (3, 4))
    first, second = one("cuts.list")["cuts"]
    assert one("cuts.reject", cuts=f"{first['id']},{second['id']}")["rejected"] == 2
    again = propose((1, 2), (3, 4), (3, 4), (5, 6), (5, 6))
    assert (again["proposed"], again["known_before"]) == (1, {"rejected": 3, "proposed": 1})
    error = one("cuts.reject", cuts=f"{first['id']},cut_none")["error"]
    assert error["code"] == "not_proposed"
    assert [item["state"] for item in error["details"]] == ["rejected", None]
    assert one("cuts.list", state="rejected")["total"] == 2


def test_the_list_comes_in_pages(one, propose):
    propose((5, 6), (1, 2), (3, 4))
    first = one("cuts.list", limit=2)
    rest = one("cuts.list", limit=2, cursor=first["next"])
    assert (first["total"], rest["next"]) == (3, None)
    assert [cut["src"][:11] for cut in first["cuts"] + rest["cuts"]] == [
        *("0:00:01.000", "0:00:03.000", "0:00:05.000")
    ]


def test_the_preview_shows_what_is_worth_a_look(one, propose):
    one("sheet.cut", src_in=5, src_out=6, reason="x")
    propose((1, 2), (2.1, 4.5), (5.2, 5.8))
    seen = one("cuts.preview")
    assert seen["longest"][0]["seconds"] == 2.4
    assert seen["shortest_left"][0] == {"src_in": "0:00:02.000", "seconds": 0.1}
    assert [cut["src"] for cut in seen["not_on_the_sheet"]] == ["0:00:05.200 - 0:00:05.800"]


def test_every_wrong_cut_is_told_at_once(one, propose, tmp_path):
    error = propose((1, 2), (3, 3.001), (5, 4), (9, 10))["error"]
    assert (error["code"], [item["argument"] for item in error["details"]]) == (
        *("empty_range", ["cuts.1", "cuts.2", "cuts.3"]),
    )
    error = propose(("soon", 2), (1, True))["error"]
    assert [item["argument"] for item in error["details"]] == ["cuts.0.src_in", "cuts.1.src_out"]
    assert one("cuts.list")["total"] == 0
    assert one("cuts.propose", cuts=tmp_path / "none.json")["error"]["code"] == "no_file"
    (tmp_path / "cuts.json").write_text("[1,")
    assert one("cuts.propose", cuts=tmp_path / "cuts.json")["error"]["code"] == "bad_arguments"


def track(project):
    sheet = project.sheets["sheet_main"]
    clips = [project.clips[name] for name in sheet.main]
    return [(clip.recording_id, clip.src_in, clip.out_frames, clip.enabled) for clip in clips]


@pytest.mark.parametrize("seed", range(20))
def test_many_at_once_are_the_same_as_one_by_one(seed):
    """At 30000/1001, over clips that repeat a time of the recording and are out of order."""
    order = random.Random(seed)
    single = sample()
    for _ in range(4):
        start = order.randrange(0, 40)
        sheets.append(
            single,
            sheets.Append(
                src_in=start, src_out=start + 15, sheet="sheet_main", recording="rec_solo"
            ),
        )
    many = single.model_copy(deep=True)
    wanted = []
    for _ in range(order.randrange(1, 60)):
        start = order.uniform(0, 55)
        wanted.append({"src_in": start, "src_out": start + order.uniform(0.05, 2), "reason": "x"})
    where = {"sheet": "sheet_main", "recording": "rec_solo"}
    taken = 0
    for cut in wanted:
        try:
            taken += sheets.cut(single, sheets.CutOut(**cut, **where))["removed_frames"]
        except CadrikaError as error:
            assert error.code == "nothing_to_cut"
    many.protected.clear()
    cuts.propose(many, cuts.Propose(cuts=wanted, **where))
    for cut in many.cuts.values():
        if cut.state == "proposed":
            cut.edge = order.choice(("manual", "word", "pause"))
            cut.reason = f"{cut.edge}: {order.randrange(3)}"
    seen = cuts.preview(many, cuts.Preview(sheet="sheet_main"))
    made = cuts.apply(many, cuts.Apply(seen=seen["seen"], sheet="sheet_main"))
    assert track(many) == track(single)
    assert made["removed_frames"] == seen["removed_frames"] == taken
    # What two cuts both cover is told once.
    told = sum(reason["seconds"] for reason in seen["reasons"].values())
    assert abs(told - taken * 1001 / 30000) < 0.01
    assert sum(reason["cuts"] for reason in seen["reasons"].values()) == seen["cuts"]
    assert seen["shortest_left"] == cuts._shortest(many, many.sheets["sheet_main"])


def shown(project):
    """Every frame of the main track, by the recording it is of."""
    return [
        (recording, src_in + number * FRAME)
        for recording, src_in, length, _enabled in track(project)
        for number in range(length)
    ]


@pytest.mark.parametrize("seed", range(20))
def test_some_given_back_are_the_same_as_never_cut(seed):
    order = random.Random(seed)
    count = 1000
    whole = Project(id="p", name="p")
    whole.media["m"] = sample().media["media_screen"].model_copy(update={"id": "m"})
    whole.media["m"].grid.rate = (30, 1)
    whole.recordings["r"] = Recording(id="r", name="r", members=[Member(media_id="m")])
    whole.sheets["sheet_main"] = Sheet(id="sheet_main", name="s")
    sheets.append(whole, sheets.Append(src_out=f"{count * FRAME}t"))
    ranges = []
    for _ in range(order.randrange(2, 40)):
        start = order.randrange(0, count - 1)
        ranges.append((start, min(count, start + order.randrange(1, 80))))
    ranges = list(dict.fromkeys(ranges))

    def cut(project, chosen):
        wanted = [
            {"src_in": f"{a * FRAME}t", "src_out": f"{b * FRAME}t", "reason": "x"}
            for a, b in chosen
        ]
        cuts.propose(project, cuts.Propose(cuts=wanted))
        cuts.apply(project, cuts.Apply(seen=cuts.preview(project, cuts.Preview())["seen"]))
        return {
            (item.src_in // FRAME, item.src_out // FRAME): item.id for item in project.cuts.values()
        }

    back = set(order.sample(ranges, order.randrange(1, len(ranges))))
    rest = [pair for pair in ranges if pair not in back]
    many, few = whole.model_copy(deep=True), whole.model_copy(deep=True)
    names = cut(many, ranges)
    cut(few, rest)
    before = len(shown(many))
    if order.random() < 0.5:
        answer = cuts.restore(many, cuts.Restore(cuts=[names[pair] for pair in back]))
        assert answer["returned_frames"] == len(shown(few)) - before
    else:
        for pair in order.sample(sorted(back), len(back)):
            cuts.restore(many, cuts.Restore(cuts=[names[pair]]))
    # The same clips too: a join that is no longer a cut must not be left in the film.
    assert track(many) == track(few)
    assert checks.check(many).problems == [] and checks.check(many).warnings == []


def test_a_cut_comes_back_from_under_later_edits(one, propose):
    propose((1, 2), (3, 4))
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    one("sheet.cut", src_in="1.5", src_out="2.5", reason="by hand")
    first, second, by_hand = one("cuts.list", state="applied")["cuts"]
    assert first["src"].startswith("0:00:01.000") and by_hand["src"].startswith("0:00:03")
    # What another cut also takes stays out.
    assert one("cuts.restore", cuts=first["id"])["returned_frames"] == 15
    assert pieces(one) == [(0, 45), (75, 15), (120, 60)]
    assert propose((1, 2))["known_before"] == {"restored": 1}
    error = one("cuts.restore", cuts=f"{first['id']},cut_none")["error"]
    assert (error["code"], [item["state"] for item in error["details"]]) == (
        *("not_applied", ["restored", None]),
    )
    one("sheet.undo")
    assert pieces(one) == [(0, 30), (75, 15), (120, 60)]
    assert second


def test_a_recording_out_of_order_has_no_place_to_give_back_to(one, propose):
    propose((1, 2))
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    one("sheet.append", src_in=0, src_out=3)
    name = one("cuts.list", state="applied")["cuts"][0]["id"]
    assert one("cuts.restore", cuts=name)["error"]["code"] == "not_in_order"


def test_what_two_cuts_cover_goes_to_the_one_that_was_meant(one, propose, tmp_path):
    propose((1, 2), (1.5, 3))
    folder = ProjectFolder(tmp_path / "project")

    def name(project):
        first, second = sorted(project.cuts.values(), key=lambda cut: cut.src_in)
        first.edge = first.reason = "pause"
        second.reason = "said twice"
        return {}

    folder.commit(name, Call("test"))
    assert one("cuts.preview")["reasons"] == {
        "said twice": {"cuts": 1, "seconds": 1.5},
        "pause": {"cuts": 1, "seconds": 0.5},
    }


def test_a_thousand_names_are_not_an_answer(tmp_path):
    folder = ProjectFolder(tmp_path / "project")
    folder.create(sample())
    wanted = [
        {"src_in": number / 5, "src_out": number / 5 + 0.1, "reason": "x"} for number in range(250)
    ]
    where = {"sheet": "sheet_main", "recording": "rec_solo"}
    answer = folder.commit(
        lambda project: cuts.propose(project, cuts.Propose(cuts=wanted, **where)), Call("test")
    )
    assert len(answer["touched"]["added"]) == changes.NAMED
    assert answer["touched"]["not_named"] == {"added": 250 - changes.NAMED}
