"""From an older schema to the current one, step by step, over plain dictionaries.

A step never imports the live models: they change, and a step must not. It writes out what it
means by hand. The number is set by the chain, not by the step, so no step runs twice.
"""

from collections.abc import Callable, Sequence

from cadrika.core.errors import CadrikaError

Step = Callable[[dict], dict]


def _masks_and_scenes(raw: dict) -> dict:
    """Version 2 can hide a part of a picture and show windows of it. Nothing had either."""
    return raw | {"masks": {}, "scenes": {}}


def _chapters_and_doubts(raw: dict) -> dict:
    """Version 3 has chapters, and a cut can say why its join may be heard."""
    cuts = {name: cut | {"doubt": ""} for name, cut in raw["cuts"].items()}
    return raw | {"chapters": {}, "cuts": cuts}


def _shorts(raw: dict) -> dict:
    """Version 4 has upright films with words on them, and evens out the skin in a window."""
    scenes = {
        name: scene | {"windows": [window | {"retouch": 0} for window in scene["windows"]]}
        for name, scene in raw["scenes"].items()
    }
    return raw | {"shorts": {}, "scenes": scenes}


# STEPS[0] turns version 1 into version 2.
STEPS: tuple[Step, ...] = (_masks_and_scenes, _chapters_and_doubts, _shorts)


def version_of(raw: object, current: int) -> int:
    """The number is read before anything else, and a newer file is not opened at all: an older
    program would drop what it does not know and write the rest back."""
    version = raw.get("schema_version") if isinstance(raw, dict) else None
    if type(version) is not int or version < 1:
        raise CadrikaError("not_a_project", "the file has no schema version")
    if version > current:
        raise CadrikaError(
            "newer_project",
            f"the project has schema version {version}, this program knows {current}",
            hint="update cadrika",
        )
    return version


def upgrade(raw: dict, steps: Sequence[Step] = STEPS) -> dict:
    current = len(steps) + 1
    for version in range(version_of(raw, current), current):
        raw = steps[version - 1](raw) | {"schema_version": version + 1}
    return raw
