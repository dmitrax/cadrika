"""The command line: arguments in, one JSON document out.

It knows no tool by name: the commands and their options are made from the menu of the service.
"""

import argparse
import json
import sys
import traceback
from pathlib import Path

from cadrika.service import CadrikaError, Desk, Service

CHANNEL = "cli"
WORKER, EDITOR = "worker", "editor"


def _kind(schema: dict) -> str:
    """`string`, `integer`, `boolean` or `array`, also when the value may be left out."""
    return schema.get("type") or next(
        item["type"] for item in schema["anyOf"] if item["type"] != "null"
    )


def _is_names(schema: dict) -> bool:
    return schema["items"].get("type") == "string"


def _help(field: dict) -> str | None:
    told = [field.get("description", "")]
    if "enum" in field:
        told.append(f"one of {', '.join(map(str, field['enum']))}")
    if field.get("default") not in (None, False):
        told.append(f"default: {field['default']}")
    # argparse reads a percent sign as the beginning of a name.
    return "; ".join(filter(None, told)).replace("%", "%%") or None


def _add(command: argparse.ArgumentParser, group: str, schema: dict) -> None:
    for name, field in schema.get("properties", {}).items():
        described = {"dest": f"{group}.{name}", "help": _help(field)}
        if _kind(field) == "boolean":
            described |= {"action": "store_const", "const": True}
        elif _kind(field) == "array":
            described |= {"metavar": "NAME,NAME" if _is_names(field) else "FILE.json"}
        else:
            described |= {"metavar": _kind(field).upper()}
        command.add_argument(f"--{name.replace('_', '-')}", **described)


def _value(schema: dict, text: str | bool) -> object:
    """A word that is not a number stays a word: the service names all mistakes at once."""
    if _kind(schema) == "integer":
        try:
            return int(text)
        except ValueError:
            return text
    if _kind(schema) == "array":
        return text.split(",") if _is_names(schema) else _list_in(Path(text))
    return text


def _list_in(path: Path) -> object:
    """A list of anything but names does not fit on a command line: it comes in a file."""
    try:
        return json.loads(path.read_bytes())
    except OSError as error:
        raise CadrikaError("no_file", f"{path}: {error.strerror}") from None
    except ValueError as error:
        raise CadrikaError("bad_arguments", f"{path} is not JSON: {error}") from None


def _chosen(parsed: dict, group: str, schema: dict) -> dict:
    return {
        name: _value(field, parsed[f"{group}.{name}"])
        for name, field in schema.get("properties", {}).items()
        if parsed[f"{group}.{name}"] is not None
    }


def parser(menu: list[dict]) -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="cadrika", allow_abbrev=False)
    commands = top.add_subparsers(dest="tool", required=True, metavar="TOOL")
    for tool in menu:
        command = commands.add_parser(tool["name"], help=tool["summary"], allow_abbrev=False)
        if tool["needs_project"]:
            command.add_argument(
                "--project", type=Path, default=Path(), metavar="DIR", help="default: here"
            )
        if tool["is_job"]:
            command.add_argument(
                "--wait", action="store_true", help="do it now and answer when it is done"
            )
        _add(command, "argument", tool["arguments"])
        _add(command.add_argument_group("for every edit"), "option", tool["options"])
    worker = commands.add_parser(WORKER, help="Do the jobs of the queue", allow_abbrev=False)
    worker.add_argument("--until-empty", action="store_true", help="end when nothing is left")
    editor = commands.add_parser(EDITOR, help="A window to change shorts in", allow_abbrev=False)
    editor.add_argument("--project", type=Path, default=Path(), metavar="DIR", help="default: here")
    editor.add_argument("--no-window", action="store_true", help="only tell the address")
    return top


def _print(answer: dict, indent: int | None) -> None:
    # Words of a call are six times longer as escapes, but not every console on Windows can
    # print them.
    plain = (sys.stdout.encoding or "").lower().replace("-", "") != "utf8"
    print(json.dumps(answer, indent=indent, ensure_ascii=plain), flush=True)


def _tell(answer: dict) -> None:
    _print({"ok": True, **answer}, None)


def main(service: Service, argv: list[str], desk: Desk | None = None) -> int:
    menu = service.menu()
    parsed = vars(parser(menu).parse_args(argv))
    try:
        if parsed["tool"] == WORKER:
            for job in service.work(until_empty=parsed["until_empty"]):
                _print(job, None)
            return 0
        if parsed["tool"] == EDITOR:
            # The web is heavy to import, and no other command needs it.
            from cadrika.adapters import web

            shown = None if parsed["no_window"] else desk
            web.serve(service, parsed["project"], shown, desk.theme if desk else None, _tell)
            return 0
        tool = next(tool for tool in menu if tool["name"] == parsed["tool"])
        answer = service.call(
            tool["name"],
            _chosen(parsed, "argument", tool["arguments"]),
            channel=CHANNEL,
            folder=parsed.get("project"),
            options=_chosen(parsed, "option", tool["options"]),
        )
        if parsed.get("wait"):
            # The answer comes when all is done: how far it is can be asked by this name.
            print(f"{answer['job']} is running", file=sys.stderr, flush=True)
            answer = service.finish(answer["job"])
        elif tool["is_job"]:
            # Nothing is done yet, and `ok` alone would be read as if it were.
            answer = {**answer, "hint": "waits for `cadrika worker`; with --wait it is done now"}
        answer = {"ok": True, **answer}
    except KeyboardInterrupt:
        answer = {"ok": False, "error": CadrikaError("cancelled", "stopped by hand").as_dict()}
    except CadrikaError as error:
        answer = {"ok": False, "error": error.as_dict()}
    except Exception as error:
        # A mistake of ours: the answer keeps its form, the trace goes beside it.
        traceback.print_exc()
        unknown = CadrikaError("internal", f"{type(error).__name__}: {error}", applied=None)
        answer = {"ok": False, "error": unknown.as_dict()}
    _print(answer, 1)
    return 0 if answer["ok"] else 1
