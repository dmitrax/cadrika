"""A project that uses every entity and every kind of field of the schema. All of it invented."""

from cadrika.core import model
from cadrika.core.time import TICKS

SUM = "0123456789abcdef" * 4
HUMAN = {"kind": "human", "name": "editor"}
AGENT = {"kind": "agent", "name": "helper"}
AT = "2026-12-26T10:00:00Z"


def sample() -> model.Project:
    second = TICKS
    entities = {
        "media": [
            {
                "id": "media_screen",
                "files": [
                    {"sha256": SUM, "size": 1000, "name": "screen.mp4", "path": "raw/screen.mp4"},
                    {"role": "proxy", "sha256": SUM[::-1], "size": 10, "name": "screen-small.mp4"},
                ],
                "src_duration": 60 * second,
                "grid": {"rate": [30000, 1001], "chosen": "nearest", "conform": True},
                "video": {
                    **{"codec": "h264", "width": 1920, "height": 1080, "rate": [45457, 1978]},
                    **{"src_start": 8008, "src_duration": 59 * second, "src_longest_gap": 408000},
                },
                "audio": {
                    **{"codec": "aac", "sample_rate": 44100, "channels": 2},
                    **{"src_start": 0, "src_duration": 60 * second},
                },
                "meta": {"device": "synthetic"},
            },
            {
                "id": "media_guest",
                "files": [{"sha256": SUM, "size": 500, "name": "guest.mp4"}],
                "src_duration": 50 * second,
                "grid": {"rate": [30000, 1001], "chosen": "declared", "conform": False},
                "video": {"codec": "vp9", "width": 640, "height": 360, "src_duration": 50 * second},
            },
        ],
        "recordings": [
            {
                "id": "rec_call",
                "name": "call",
                "members": [
                    {"media_id": "media_screen"},
                    {"media_id": "media_guest", "src_offset": 2 * second},
                ],
            },
            {"id": "rec_solo", "name": "solo", "members": [{"media_id": "media_screen"}]},
        ],
        "sheets": [
            {
                "id": "sheet_main",
                "name": "main",
                "rate": [30000, 1001],
                "canvas": {"width": 1920, "height": 1080},
                "main": ["clip_b", "clip_a"],
                "tracks": [
                    {"id": "track_over", "kind": "overlay", "clips": ["clip_over"]},
                    {"id": "track_music", "kind": "audio", "enabled": False, "clips": ["clip_mus"]},
                ],
                "meta": {"note": "synthetic"},
            },
            {"id": "sheet_short", "name": "short"},
        ],
        "clips": [
            {"id": "clip_a", "recording_id": "rec_solo", "src_in": 0, "out_frames": 90},
            {
                "id": "clip_b",
                "recording_id": "rec_solo",
                "src_in": 1601600,
                "out_frames": 60,
                "enabled": False,
                "link_id": "link_1",
                "origin_id": "clip_a",
                "src_audio_shift": -35,
                "meta": {"take": 2},
            },
            {
                "id": "clip_over",
                "recording_id": "rec_call",
                "src_in": 8008,
                "out_frames": 30,
                "anchor": {"kind": "recording", "recording_id": "rec_solo", "src_at": 80080},
            },
            {
                "id": "clip_mus",
                "recording_id": "rec_call",
                "src_in": 0,
                "out_frames": 30,
                "anchor": {"kind": "clip", "clip_id": "clip_a", "out_offset": 15},
            },
        ],
        "cuts": [
            {
                "id": "cut_pause",
                "sheet_id": "sheet_main",
                "recording_id": "rec_solo",
                "src_in": 720720,
                "src_out": 1601600,
                "src_asked_in": 720000,
                "src_asked_out": 1600000,
                "edge": "pause",
                "words": {"transcript_id": "text_1", "first": 4, "last": 6},
                "reason": "a long pause",
            },
            {
                "id": "cut_mute",
                "sheet_id": "sheet_main",
                "recording_id": "rec_call",
                "kind": "mute_one",
                "media_id": "media_guest",
                "src_in": 480000,
                "src_out": 720000,
                "src_asked_in": 480000,
                "src_asked_out": 720000,
                "manual_edge": True,
                "reason": "a cough over the answer",
                "doubt": "no silence before it",
                "state": "proposed",
            },
        ],
        "protected": [
            {
                **{"id": "keep_1", "recording_id": "rec_solo", "src_in": 0, "src_out": 240000},
                "reason": "a silence that is meant",
            }
        ],
        "masks": [
            {
                **{"id": "mask_link", "recording_id": "rec_solo", "media_id": "media_screen"},
                **{"src_in": 80080, "src_out": 160160, "kind": "blur", "color": "#203040"},
                "box": {"x": 100, "y": 40, "width": 300, "height": 24},
                "reason": "an address that is not for everybody",
            }
        ],
        "scenes": [
            {
                **{"id": "scene_1", "sheet_id": "sheet_main", "recording_id": "rec_solo"},
                **{"src_in": 240240, "src_out": 480480, "background": "blurred", "dim": 40},
                **{"color": "#102030", "fade_frames": 5},
                "behind": {"x": 0, "y": 180, "width": 1920, "height": 540},
                "windows": [
                    {
                        "media_id": "media_screen",
                        "source": {"x": 0, "y": 180, "width": 960, "height": 540},
                        "place": {"x": 640, "y": 360, "width": 640, "height": 360},
                        "radius": 16,
                        "retouch": 40,
                    }
                ],
                "art": {"path": "art/title.png", "sha256": SUM},
            }
        ],
        "chapters": [
            {
                **{"id": "chapter_1", "sheet_id": "sheet_main", "recording_id": "rec_solo"},
                **{"src_at": 80080, "title": "The beginning"},
            }
        ],
        "transcripts": [
            {
                "id": "text_1",
                "media_id": "media_screen",
                "path": "transcripts/text_1.json",
                "sha256": SUM,
                "engine": "synthetic 1",
            }
        ],
        "shorts": [
            {
                **{"id": "short_1", "sheet_id": "sheet_short", "transcript_id": "text_1"},
                "reason": "a thought that stands alone",
                "hook": ["They paid,", "*we did not*"],
                "style": {
                    "hook": {"font": {"path": "fonts/one.ttf", "sha256": SUM}, "size": 88},
                    "captions": {
                        **{"font": {"path": "fonts/two.ttf", "sha256": SUM}, "size": 138},
                        "upper": True,
                    },
                    **{"color": "#fefefe", "accent": "#3fe0d0", "shade": 60},
                    **{"top": 200, "bottom": 330, "side": 100},
                },
                "screens": [
                    {"first": 2, "last": 4, "text": "for *every* lunch"},
                    {"first": 5, "last": 5, "text": ""},
                ],
            }
        ],
        "participants": [
            {"id": "person_1", "name": "Speaker one", "caption": "host", "state": "confirmed"},
            {"id": "person_2", "name": "Speaker two"},
        ],
        "comments": [
            {
                "id": "comment_1",
                "recording_id": "rec_solo",
                "src_in": 240000,
                "src_out": 480000,
                "text": "shorter here",
                "author": HUMAN,
                "channel": "cli",
                "at": AT,
                "state": "handed",
                "handed_until": "2026-12-26T11:00:00Z",
            },
            {
                "id": "comment_2",
                "recording_id": "rec_solo",
                "src_in": 960000,
                "text": "a better take",
                "author": AGENT,
                "channel": "cli",
                "at": AT,
                "state": "accepted",
                "accepted_by": HUMAN,
            },
        ],
        "approvals": [
            {
                "id": "approval_1",
                "subject_id": "person_1",
                "decision": "approved",
                "method": "v1",
                "sha256": SUM,
                "by": HUMAN,
                "channel": "cli",
                "at": AT,
                "revision": 6,
            }
        ],
    }
    return model.Project.model_validate(
        {
            "schema_version": 4,
            "id": "project_sample",
            "name": "sample",
            "revision": 7,
            **{name: {item["id"]: item for item in items} for name, items in entities.items()},
        }
    )
