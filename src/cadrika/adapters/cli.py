"""The command line: arguments in, one JSON document out."""

import argparse
import json
import sys
from pathlib import Path

from cadrika.service import CadrikaError, Service


def parser(service: Service) -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="cadrika")
    commands = top.add_subparsers(dest="tool", required=True, metavar="TOOL")
    for tool in service.tools.values():
        command = commands.add_parser(tool.name, help=tool.summary, allow_abbrev=False)
        if tool.kind != "system":
            command.add_argument("--project", type=Path, default=Path(), metavar="DIR")
        schema = tool.arguments.model_json_schema()
        for name in schema.get("properties", {}):
            command.add_argument(
                f"--{name.replace('_', '-')}", dest=f"argument.{name}", metavar="VALUE"
            )
    return top


def main(service: Service, argv: list[str]) -> int:
    parsed = vars(parser(service).parse_args(argv))
    arguments = {
        key.removeprefix("argument."): value
        for key, value in parsed.items()
        if key.startswith("argument.") and value is not None
    }
    try:
        answer = {
            "ok": True,
            **service.call(parsed["tool"], parsed.get("project", Path()), arguments),
        }
    except CadrikaError as error:
        answer = {"ok": False, "error": error.as_dict()}
    # ASCII only: a console on Windows may not be able to print the rest.
    json.dump(answer, sys.stdout, indent=1)
    print()
    return 0 if answer["ok"] else 1
