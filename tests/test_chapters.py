"""Chapters stand on the recording and are told as times of the film."""

import json

import pytest


@pytest.fixture
def name(cadrika, films, tmp_path):
    cadrika("project.create", name="demo")
    cadrika("media.add", path=films())
    cadrika("sheet.append")

    def call(*chapters):
        file = tmp_path / "chapters.json"
        file.write_text(json.dumps([{"src_at": at, "title": title} for at, title in chapters]))
        return cadrika("chapters.set", chapters=file)

    return call


def test_a_cut_moves_a_chapter(cadrika, name):
    assert name((0.5, "One"), (2, "Two"), (4, "Three"))["ok"]
    # A film begins with its first chapter, whatever is said before it.
    assert cadrika("chapters.text")["lines"] == ["00:00 One", "00:02 Two", "00:04 Three"]
    cadrika("sheet.cut", src_in=1, src_out="2.5", reason="x")
    assert cadrika("chapters.text")["lines"] == ["00:00 One", "00:01 Two", "00:02 Three"]
    cadrika("sheet.cut", src_in="3.5", src_out=6, reason="x")
    error = cadrika("chapters.text")["error"]
    assert (error["code"], error["details"]) == ("chapter_cut", [{"title": "Three"}])


def test_all_chapters_are_named_at_once(cadrika, name):
    name((0, "One"), (2, "Two"))
    assert [item["title"] for item in name((1, "Other"))["chapters"]] == ["Other"]
    error = name((3, "a"), (2, "b"), (7, "c"))["error"]
    assert [item["argument"] for item in error["details"]] == [
        *("chapters.1.src_at", "chapters.2.src_at")
    ]
    assert name()["chapters"] == []


def test_a_yes_is_about_the_chapters_too(cadrika, name):
    name((0, "One"))
    cadrika("sheet.approve", seen=cadrika("render.start")["seen"])
    name((0, "Another"))
    assert cadrika("project.show")["sheets"][0]["approved"] is False
    assert cadrika("render.final")["error"]["code"] == "not_approved"
    cadrika("sheet.undo")
    assert cadrika("project.show")["sheets"][0]["approved"] is True
