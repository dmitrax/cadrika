"""The command line: arguments in, one JSON document out.

It knows no tool by name: the commands and their options are made from the menu of the service.
"""

import argparse
import json
import sys
import traceback
from pathlib import Path

from cadrika.service import CadrikaError, Service

CHANNEL = "cli"


def _kind(schema: dict) -> str:
    """`string`, `integer` or `boolean`, also when the value may be left out."""
    return schema.get("type") or next(
        item["type"] for item in schema["anyOf"] if item["type"] != "null"
    )


def _add(command: argparse.ArgumentParser, group: str, schema: dict) -> None:
    for name, field in schema.get("properties", {}).items():
        described = {"dest": f"{group}.{name}", "help": field.get("description")}
        if _kind(field) == "boolean":
            described |= {"action": "store_const", "const": True}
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
    return text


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
        _add(command, "argument", tool["arguments"])
        _add(command.add_argument_group("for every edit"), "option", tool["options"])
    return top


def main(service: Service, argv: list[str]) -> int:
    menu = service.menu()
    parsed = vars(parser(menu).parse_args(argv))
    tool = next(tool for tool in menu if tool["name"] == parsed["tool"])
    try:
        answer = service.call(
            tool["name"],
            _chosen(parsed, "argument", tool["arguments"]),
            channel=CHANNEL,
            folder=parsed.get("project"),
            options=_chosen(parsed, "option", tool["options"]),
        )
        answer = {"ok": True, **answer}
    except CadrikaError as error:
        answer = {"ok": False, "error": error.as_dict()}
    except Exception as error:
        # A mistake of ours: the answer keeps its form, the trace goes beside it.
        traceback.print_exc()
        unknown = CadrikaError("internal", f"{type(error).__name__}: {error}", applied=None)
        answer = {"ok": False, "error": unknown.as_dict()}
    # ASCII only: a console on Windows may not be able to print the rest.
    json.dump(answer, sys.stdout, indent=1)
    print()
    return 0 if answer["ok"] else 1
