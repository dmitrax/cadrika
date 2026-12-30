"""Everything around the recogniser. The recogniser is made up: its model is 900 MB, and what
it hears in real speech is measured on real calls, outside the repository."""

import hashlib
import io
import json
import random
import shlex
from pathlib import Path

import numpy as np
import pytest
from conftest import sound, write

from cadrika import app
from cadrika.adapters import cli
from cadrika.core import time, words
from cadrika.core.errors import CadrikaError
from cadrika.core.words import Word, Words
from cadrika.montage import fillers, pauses, phrases, reading
from cadrika.platform import models
from cadrika.render import page
from cadrika.speech import edges, gigaam, transcribe
from cadrika.store.folder import ProjectFolder


def at(seconds):
    return round(seconds * gigaam.RATE)


def said(*tokens):
    """One piece of speech: tokens with the second each is given out."""
    return gigaam.Heard(
        at(tokens[0][1]) - 1600,
        at(tokens[-1][1]) + 3200,
        [(text, at(second), at(second) + 640) for text, second in tokens],
    )


@pytest.fixture
def hear(monkeypatch, tmp_path):
    """What the recogniser will hear, and how many times it was asked."""
    asked = []
    monkeypatch.setattr(models, "find", lambda: tmp_path)

    def hear(*pieces):
        def recognise(_voice, _model):
            asked.append(1)
            yield from pieces

        monkeypatch.setattr(gigaam, "recognise", recognise)
        return asked

    return hear


# Speech, a pause, a lone filler, a pause, speech, a pause with a voice too quiet for the
# threshold, speech, a pause, two fillers in a row, a pause, speech.
CALL = (
    *((2, -20), (0.5, -70), (0.4, -20), (0.7, -70), (2, -20)),
    *((0.8, -70), (0.6, -50), (0.8, -70), (2, -20)),
    *((0.5, -70), (0.4, -20), (0.5, -70), (0.4, -20), (0.5, -70), (3, -20)),
)
HEARD = (
    said((" One", 0.3), (",", 0.5), (" t", 1.2), ("wo", 1.4), (".", 1.9)),
    said((" Mm", 2.6), ("-hmm", 2.7), (".", 2.8)),
    said((" Three", 3.9), (" mm", 4.5), (" four", 5.0)),
    said((" five", 6.65)),
    said((" Six", 8.0)),
    said((" Uh", 10.4), (",", 10.5)),
    said((" oh", 11.3)),
    said((" Seven", 12.5)),
)


def test_words_are_made_of_tokens(tmp_path):
    voice = write(tmp_path / "a.wav", sound(*CALL))
    found = transcribe.assemble([*HEARD, said((".", 13.0))], voice)
    assert [word.text for word in found.words][:4] == ["One,", "two.", "Mm-hmm.", "Three"]
    assert [(phrase.first, phrase.last) for phrase in found.phrases][:3] == [(0, 2), (2, 3), (3, 6)]
    # A mark has no sound: it does not make its word longer.
    assert found.words[1].raw_out == round(1.44 * time.TICKS)
    assert len(found.phrases) == len(HEARD)


def test_the_edges_go_to_the_silence_around_a_word(tmp_path):
    levels = edges.envelope(write(tmp_path / "a.wav", sound((1, -20), (0.3, -70), (1, -20))))
    raw = [(0.5, 0.6), (1.6, 1.7)]
    first, second = edges.heard([tuple(round(e * time.TICKS) for e in w) for w in raw], levels)
    assert abs(first[1] / time.TICKS - 1.0) < 0.03
    assert abs(second[0] / time.TICKS - 1.3) < 0.03
    # With no silence between them, both meet at the quietest place.
    flat = edges.envelope(
        write(tmp_path / "b.wav", sound((1, -70), (1, -20), (0.05, -30), (1, -20)))
    )
    first, second = edges.heard([(360_000, 370_000), (620_000, 640_000)], flat)
    assert first[1] == second[0]
    assert abs(first[1] / time.TICKS - 2.025) < 0.03
    assert edges.heard([], levels) == []
    assert len(edges.envelope(write(tmp_path / "c.wav", sound((0.01, -20))))) == 0


def test_a_transcript_is_a_file_with_a_sum(talk, hear, tmp_path):
    one = talk(*CALL)
    asked = hear(*HEARD)
    answer = one("speech.transcribe")
    assert (answer["words"], answer["phrases"]) == (11, 8)
    folder = ProjectFolder(tmp_path / "project")
    transcript = folder.load().transcripts[answer["transcript"]]
    file = folder.path / transcript.path
    assert hashlib.sha256(file.read_bytes()).hexdigest() == transcript.sha256
    assert words.load(folder.path, transcript).engine == gigaam.ENGINE
    # Asked again, nothing is recognised twice, unless the file is not what it was.
    assert one("speech.transcribe")["changed"] is False
    assert len(asked) == 1
    file.write_bytes(file.read_bytes() + b" ")
    assert one("cuts.find_fillers")["error"]["code"] == "words_missing"
    again = one("speech.transcribe")
    assert (again["changed"], len(asked)) == (True, 2)
    assert words.of_media(folder.load(), transcript.media_id).id == again["transcript"]
    assert one("cuts.find_fillers")["ok"]


def test_a_dry_run_leaves_no_file(talk, hear, tmp_path):
    one = talk(*CALL)
    hear(*HEARD)
    assert one("speech.transcribe", dry_run=True)["changed"] is False
    assert list((tmp_path / "project" / "transcripts").iterdir()) == []


def test_it_stops_between_two_pieces(talk, hear, monkeypatch):
    from cadrika import service

    one = talk(*CALL)
    hear(*HEARD)
    monkeypatch.setattr(service.Handle, "cancelled", lambda _handle: True)
    assert one("speech.transcribe")["error"]["code"] == "cancelled"


def test_without_the_model_it_says_what_to_do(talk):
    error = talk(*CALL)("speech.transcribe")["error"]
    assert (error["code"], error["hint"]) == ("model_missing", "speech.install")


def test_a_pause_with_a_quiet_word_is_not_proposed(talk, hear):
    one = talk(*CALL)
    blind = one("cuts.find_pauses")
    assert "no transcript" in blind["notice"]
    hear(*HEARD)
    one("speech.transcribe")
    seeing = one("cuts.find_pauses")
    assert blind["proposed"] - seeing["proposed"] == len(seeing["listen"]) == 1
    assert seeing["listen"][0]["heard"] == "five"
    assert seeing["heard_share"] > 0.3


def test_little_understood_is_told(talk, hear):
    one = talk(*CALL)
    hear(HEARD[0])
    one("speech.transcribe")
    answer = one("cuts.find_pauses")
    assert answer["heard_share"] < 0.4
    assert "not understood" in answer["notice"]


def test_only_a_filler_that_stands_alone_is_cut(talk, hear, tmp_path):
    one = talk(*CALL)
    assert one("cuts.find_fillers")["error"]["code"] == "no_words"
    hear(*HEARD)
    transcript = one("speech.transcribe")["transcript"]
    answer = one("cuts.find_fillers")
    # The one inside a phrase stays: there is no silence around it.
    assert (answer["found"], answer["proposed"]) == (2, 2)
    project = ProjectFolder(tmp_path / "project").load()
    first, second = sorted(project.cuts.values(), key=lambda cut: cut.src_in)
    assert (first.reason, first.edge) == ("filler: Mm-hmm.", "word")
    assert (first.words.transcript_id, first.words.first, first.words.last) == (transcript, 2, 2)
    # Silence, filler, silence: what is left of them is one short pause.
    assert abs(first.src_in / time.TICKS - 2.18) < 0.05
    assert abs(first.src_out / time.TICKS - 3.38) < 0.05
    # Two in a row go together with the silence between them.
    assert second.reason == "filler: Uh, oh"
    assert abs(second.src_in / time.TICKS - 9.98) < 0.05
    assert abs(second.src_out / time.TICKS - 11.88) < 0.05


def test_a_sound_with_no_words_is_not_a_filler(tmp_path):
    """A laugh, a bell, a word the recogniser missed: nobody knows what it is."""
    levels = pauses.loudness(write(tmp_path / "a.wav", sound(*CALL)))
    silent = pauses.silences(levels, -45)
    heard = transcribe.assemble([HEARD[0], HEARD[2]], tmp_path / "a.wav")
    assert fillers.islands(silent, heard, fillers.known_fillers()) == []


def test_a_word_beside_a_filler_saves_both():
    silent, at = [(0, 50), (90, 140)], 60 * pauses.WINDOW

    def island(*texts):
        spoken = [
            Word(
                text=text,
                **dict.fromkeys(("src_in", "raw_in"), at + n),
                src_out=at + n + 1,
                raw_out=at + n + 1,
            )
            for n, text in enumerate(texts)
        ]
        return fillers.islands(silent, Words(engine="x", words=spoken), fillers.known_fillers())

    assert len(island("Mm,", "UH")) == 1
    assert island("mm", "yes") == []


def test_the_same_filler_however_it_is_written():
    assert fillers.plain("Mm-hmm.") == fillers.plain("mmm hm") == "mhm"
    known = fillers.known_fillers()
    assert {"uh", "oh", "mhm"} <= known
    # Every line of the list is a word, and none of them is empty after the marks are gone.
    assert all(known)
    assert len(known) == 12


def test_what_was_said_is_read_by_numbers(talk, hear):
    one = talk(*CALL)
    assert one("words.read")["error"]["code"] == "no_words"
    hear(*HEARD)
    transcript = one("speech.transcribe")["transcript"]
    answer = one("words.read")
    assert (answer["transcript"], answer["words"], answer["next"]) == (transcript, 11, None)
    first = answer["lines"][0].split("  ")
    assert (first[0], first[2]) == ("0-1", "One, two.")
    assert answer["lines"][1].endswith("  Mm-hmm.  (0.7)")
    # On the sheet as it is now, what was cut is one mark, whatever was said there.
    one("sheet.cut", src_in="2.2", src_out=6, reason="x")
    film = one("words.read", film=True)["lines"]
    assert film[0].startswith("0-1  ") and film[1] == "2-5  cut: Mm-hmm. Three mm four"
    assert film[2].split("  ")[2] == "five"


@pytest.mark.parametrize("seed", range(10))
def test_every_word_is_read_once(seed):
    order = random.Random(seed)
    spoken, at = [], 0
    for number in range(400):
        at += order.choice((0, 0, 10, 100, 900)) * 240
        end = at + order.randrange(1, 500) * 240
        text = f"w{number}{order.choice(('', '', '', '.', '?', ','))}"
        spoken.append(Word(text=text, src_in=at, src_out=end, raw_in=at, raw_out=end))
        at = end
    left = [order.random() < 0.9 for _ in spoken]
    found = reading.lines(spoken, left)
    assert [n for first, last, _ in found for n in range(first, last + 1)] == list(range(400))
    for first, last, text in found:
        if left[first]:
            assert all(left[first : last + 1])
            assert text.split("  ")[2].split() == [word.text for word in spoken[first : last + 1]]
        else:
            assert not any(left[first : last + 1]) and text.startswith(
                f"{first}-{last}  cut: w{first}"
            )


def test_a_page_begins_where_the_last_one_ended(talk, hear):
    one = talk(*CALL)
    hear(*[said((f" word{n}.", 0.1 + n / 50)) for n in range(60)])
    one("speech.transcribe")
    whole, pages, first = one("words.read")["lines"], [], 0
    while first is not None:
        page = one("words.read", first=first, characters=200)
        pages += page["lines"]
        first = page["next"]
    assert pages == whole and len(whole) == 60


def test_words_are_printed_as_they_are_where_they_can_be(monkeypatch):
    for encoding, shown in (("utf-8", "\u00e9"), ("cp1252", "\\u00e9")):
        out = io.TextIOWrapper(io.BytesIO(), encoding=encoding)
        monkeypatch.setattr("sys.stdout", out)
        cli._print({"text": "\u00e9"}, None)
        assert shown in out.buffer.getvalue().decode(encoding)


@pytest.fixture
def quote(talk, hear, tmp_path):
    one = talk(*CALL)
    hear(*HEARD)
    transcript = one("speech.transcribe")["transcript"]

    def call(*asked, transcript=transcript, **options):
        file = tmp_path / "words.json"
        names = ("first", "last", "text")
        file.write_text(
            json.dumps([dict(zip(names, item, strict=True), reason="said twice") for item in asked])
        )
        return one("cuts.propose_words", transcript=transcript, words=file, **options)

    return one, call


def test_words_are_cut_by_the_silence_around_them(quote, tmp_path):
    one, call = quote
    assert call((0, 10, "five six"), (3, 5, "MM"))["doubtful"] == 1
    clean, inside = sorted(one("cuts.list")["cuts"], key=lambda cut: "doubt" in cut)
    # Silence from 6.0 to 6.8 and from 9.8 to 10.3: a short pause is left of them.
    # The voice under the threshold counts as silence, so it begins at 5.6.
    begin, end = (time.parse_clock(edge) / time.TICKS for edge in clean["src"].split(" - "))
    assert abs(begin - 5.78) < 0.05 and abs(end - 10.08) < 0.05
    assert inside["doubt"] == "no silence before 'mm'; no silence after 'mm'"
    cut = ProjectFolder(tmp_path / "project").load().cuts[clean["id"]]
    assert (cut.edge, cut.words.first, cut.words.last) == ("manual", 6, 7)
    # Another search takes back only what it had found itself.
    one("cuts.find_fillers")
    one("cuts.find_fillers")
    assert {clean["id"], inside["id"]} <= {cut["id"] for cut in one("cuts.list")["cuts"]}


def test_the_page_to_approve_by(quote, tmp_path, capsys):
    one, call = quote
    call((0, 10, "five six"), (3, 5, "mm"))
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    file = tmp_path / "chapters.json"
    file.write_text(json.dumps([{"src_at": 0, "title": "One & <two>"}]))
    one("chapters.set", chapters=file)
    assert one("review.page")["error"]["code"] == "no_draft"
    draft = one("render.start")
    answer = one("review.page")
    assert answer["seen"] == draft["seen"]
    assert (answer["doubtful"], answer["meant"], answer["chapters"]) == (1, 1, 1)
    file = Path(answer["page"])
    text = file.read_text(encoding="utf-8")
    film = text.split('src="')[1].split('"')[0]
    assert (file.parent / film).resolve() == Path(draft["file"]).resolve()
    assert "One &amp; &lt;two&gt;" in text and "five Six" in text
    assert "Listen to these joins" in text and answer["seen"] in text
    # What the machine thinks of a join is for an agent, not for whoever listens.
    assert "no silence before" not in text
    russian = Path(one("review.page", language="ru")["page"]).read_text(encoding="utf-8")
    assert '<html lang="ru">' in russian and "One &amp; &lt;two&gt;" in russian
    for name in ("listen", "meant", "chapters", "approve"):
        assert page.labels("ru")[name] in russian and page.ENGLISH[name] not in russian
    # The line on the page is the one that works.
    words = shlex.split(answer["to_approve"])[1:]
    assert cli.main(app.build(), words) == 0
    capsys.readouterr()
    one("sheet.cut", src_in=0, src_out=1, reason="later")
    assert one("review.page")["error"]["code"] == "no_draft"


def test_every_label_has_its_translation():
    russian = page.labels("ru")
    assert page.labels("en") == page.ENGLISH
    assert list(russian) == list(page.ENGLISH)
    for name, label in page.ENGLISH.items():
        assert russian[name].count("{}") == label.count("{}")
        assert not russian[name].isascii()


def test_a_wrong_quotation_is_refused(quote):
    one, call = quote
    error = call((0, 1, "one three"), (0, 40, "one"), (0, 5, "?"), (2, 4, "Mm-hmm"))["error"]
    assert error["code"] == "not_the_words"
    assert [item["argument"] for item in error["details"]] == ["words.0", "words.1", "words.2"]
    assert "One, two." in error["details"][0]["problem"]
    assert call((0, 1, "one"), transcript="text_other")["error"]["code"] == "other_words"
    assert one("cuts.list")["total"] == 0


def test_a_quotation_must_be_there_once():
    spoken = [
        Word(text=text, src_in=n, src_out=n + 1, raw_in=n, raw_out=n + 1)
        for n, text in enumerate(("Yes,", "-", "yes", "no.", "Yes"))
    ]

    def find(first, last, text):
        return phrases.find(spoken, phrases.Said(first=first, last=last, text=text, reason="x"))

    assert "2 times" in find(0, 2, "yes")
    assert find(1, 4, "yes no") == (2, 3)
    assert find(0, 2, "yes - yes") == (0, 2)


def test_a_cut_pause_takes_no_word_out_of_the_text(quote):
    """The times of words are off: one may seem to lie in the silence beside it."""
    one, call = quote
    one("cuts.find_pauses", longer_than=400, keep_after=0, keep_before=0)
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    assert one("words.read", film=True)["lines"] == one("words.read")["lines"]
    assert one("words.read", joins=True)["lines"] == []
    told = call((3, 5, "mm"), (0, 1, "one two"))
    assert [item["said"] for item in told["cuts"]] == ["mm", "One, two."]
    assert "doubt" in told["cuts"][0] and "doubt" not in told["cuts"][1]
    assert one("cuts.list", doubtful=True)["total"] == 1
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    marks = [line for line in one("words.read", film=True)["lines"] if "  cut: " in line]
    assert marks == ["0-1  cut: One, two.", "4-4  cut: mm"]
    beside = one("words.read", joins=True)["lines"]
    assert len(beside) < len(one("words.read", film=True)["lines"])
    assert set(marks) <= set(beside)


def test_a_cut_filler_is_not_a_join_to_read_again(quote):
    """No thought is broken by it, and the places where one may be are lost among them."""
    one, call = quote
    one("cuts.find_fillers")
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    marks = [line for line in one("words.read", film=True)["lines"] if "  cut: " in line]
    assert len(marks) == 2
    assert one("words.read", joins=True)["lines"] == []
    # Fillers and words that were meant, in one mark.
    call((6, 7, "five six"))
    one("cuts.apply", seen=one("cuts.preview")["seen"])
    assert any("cut: five Six Uh" in line for line in one("words.read", joins=True)["lines"])


def test_the_first_and_the_last_words_take_the_ends(quote):
    one, call = quote
    call((0, 1, "one two"), (10, 10, "seven"))
    first, last = [cut["src"] for cut in one("cuts.list")["cuts"]]
    assert first.startswith("0:00:00.000") and " - 0:00:15.1" in last


def test_times_of_the_film(cadrika, films):
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films())
    cadrika("sheet.append")
    cadrika("sheet.cut", src_in=1, src_out=3, reason="x")
    cadrika("sheet.cut", src_in=5, src_out=6, reason="x")
    answer = cadrika("sheet.times", at="0:00.5,2,3,4.25,5.5")["times"]
    assert [(item["film"], item["cut"]) for item in answer] == [
        ("0:00:00.500", False),
        ("0:00:01.000", True),
        ("0:00:01.000", False),
        ("0:00:02.250", False),
        (None, True),
    ]


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    kept = tmp_path / "kept" / "deeper"
    kept.mkdir(parents=True)
    rows = []
    for number, folder in enumerate(("asr", "vad")):
        data = f"weights {number}".encode()
        (kept / f"any-{number}").write_bytes(data)
        url = (kept / f"any-{number}").as_uri()
        rows.append(models.File(folder, url, len(data), hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(models, "FILES", tuple(rows))
    return tmp_path


@pytest.mark.parametrize("source", [True, False])
def test_the_model_is_installed_whole(pinned, source):
    for _twice in range(2):
        target = models.install(pinned / "kept" if source else None)
        assert models.find() == target
        found = sorted(path.relative_to(target).as_posix() for path in target.rglob("*.*"))
        assert found == [] and (target / "asr" / "any-0").read_bytes() == b"weights 0"
    assert [path.name for path in target.parent.iterdir()] == [models.NAME]


def test_a_model_with_a_wrong_sum_is_not_installed(pinned, monkeypatch):
    bad = models.File("asr", models.FILES[0].url, models.FILES[0].size, "0" * 64)
    monkeypatch.setattr(models, "FILES", (models.FILES[1], bad))
    with pytest.raises(CadrikaError) as caught:
        models.install()
    assert caught.value.code == "wrong_sum"
    with pytest.raises(CadrikaError) as caught:
        models.find()
    assert caught.value.code == "model_missing"


def test_the_runtime_is_there():
    """The wheels are for three systems: a missing one is found here and not by a user."""
    import onnx_asr
    import onnxruntime

    assert onnx_asr.load_vad and onnxruntime.get_available_providers()
    assert np.zeros(1).dtype == np.float64
