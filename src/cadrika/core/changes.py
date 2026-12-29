"""What an edit did, as the state of every touched entity before and after it.

Undoing is putting the old state back, so there is no inverse of every operation to write and
to get wrong. The order of the main track is kept apart, and only the piece of it that
changed: a whole list of clips twice in every entry would outweigh the edit itself.

Works on plain dictionaries, the project as it is in the file.
"""

from cadrika.core.errors import CadrikaError
from cadrika.core.model import EDITED, SECTIONS

Change = dict

# Names of one kind in an answer: a batch touches thousands, and nobody reads them.
NAMED = 100


def _entities(raw: dict, sections: tuple[str, ...]) -> dict[str, dict]:
    flat = {
        f"{section}/{key}": entity
        for section in sections
        for key, entity in raw.get(section, {}).items()
    }
    for key, sheet in raw["sheets"].items():
        flat[f"sheets/{key}"] = {name: value for name, value in sheet.items() if name != "main"}
    return flat


def _piece(before: list[str], after: list[str]) -> dict:
    """The changed middle of a list, and its neighbours to find the place again."""
    start = 0
    while start < min(len(before), len(after)) and before[start] == after[start]:
        start += 1
    end = 0
    while end < min(len(before), len(after)) - start and before[-1 - end] == after[-1 - end]:
        end += 1
    return {
        "left": before[start - 1] if start else None,
        "right": before[len(before) - end] if end else None,
        "before": before[start : len(before) - end],
        "after": after[start : len(after) - end],
    }


def difference(before: dict, after: dict) -> Change:
    for name in before.keys() | after.keys():
        if name not in SECTIONS and name != "revision" and before.get(name) != after.get(name):
            raise ValueError(f"an edit may not change {name}")
    old, new = _entities(before, SECTIONS), _entities(after, SECTIONS)
    entities = {
        key: [old.get(key), new.get(key)]
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    }
    order = {}
    for key in sorted(before["sheets"].keys() | after["sheets"].keys()):
        lists = [raw["sheets"].get(key, {}).get("main", []) for raw in (before, after)]
        if lists[0] != lists[1]:
            order[key] = _piece(*lists)
    return {"entities": entities, "order": order}


def is_empty(change: Change) -> bool:
    return not change["entities"] and not change["order"]


def touched(change: Change) -> dict:
    """For the answer to an edit: which entities, not their contents. `not_named` counts the
    rest when there are too many."""
    found: dict = {"added": [], "changed": [], "removed": []}
    for key, (before, after) in change["entities"].items():
        found["added" if before is None else "removed" if after is None else "changed"].append(key)
    found["reordered"] = [f"sheets/{key}" for key in change["order"]]
    rest = {kind: len(names) - NAMED for kind, names in found.items() if len(names) > NAMED}
    found = {kind: names[:NAMED] for kind, names in found.items()}
    return found | ({"not_named": rest} if rest else {})


def undoable(change: Change) -> bool:
    """Comments and approvals are what people said. Undoing an edit does not unsay them."""
    return all(key.split("/")[0] in EDITED for key in change["entities"])


def reverse(change: Change) -> Change:
    return {
        "entities": {key: [after, before] for key, (before, after) in change["entities"].items()},
        "order": {
            key: piece | {"before": piece["after"], "after": piece["before"]}
            for key, piece in change["order"].items()
        },
    }


def _conflict(where: str) -> CadrikaError:
    return CadrikaError(
        "changed_since",
        f"{where} was changed by a later edit",
        hint="undo the later edits first",
        details=[{"where": where}],
    )


def apply(raw: dict, change: Change) -> dict:
    """A new project with the change made, or a refusal that names what is in the way."""
    # An old file may lack the sections of later versions, and it is not for us to add them.
    result = raw | {section: dict(raw[section]) for section in SECTIONS if section in raw}
    current = _entities(raw, SECTIONS)
    for key, (before, _after) in change["entities"].items():
        if current.get(key) != before:
            raise _conflict(key)
    orders = {key: _replace(raw, key, piece) for key, piece in change["order"].items()}
    for key, (_before, after) in change["entities"].items():
        section, name = key.split("/", 1)
        if after is None:
            del result[section][name]
        elif section == "sheets":
            main = raw["sheets"].get(name, {}).get("main", [])
            result[section][name] = {**after, "main": main}
        else:
            result[section][name] = after
    for key, main in orders.items():
        if key in result["sheets"]:
            result["sheets"][key] = {**result["sheets"][key], "main": main}
    return result


def _replace(raw: dict, sheet: str, piece: dict) -> list[str]:
    main = list(raw["sheets"].get(sheet, {}).get("main", []))
    old = piece["before"]
    if old:
        if old[0] not in main:
            raise _conflict(f"sheets/{sheet}")
        start = main.index(old[0])
        if main[start : start + len(old)] != old:
            raise _conflict(f"sheets/{sheet}")
    elif piece["left"] in main:
        start = main.index(piece["left"]) + 1
    elif piece["right"] in main:
        start = main.index(piece["right"])
    elif main:
        raise _conflict(f"sheets/{sheet}")
    else:
        start = 0
    main[start : start + len(old)] = piece["after"]
    return main
