"""Turn on the git hooks of a clone and connect its private files.

Usage: setup_clone.py --private-dir DIR     link DIR/claude-local.md and DIR/private-words.txt
       setup_clone.py --no-private-words    a clone without private files

Safe to run again. An existing regular file is never replaced.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path


def git(*args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", *args], check=check, stdout=subprocess.PIPE, encoding="utf-8"
    ).stdout.strip()


def link(source: Path, target: Path) -> None:
    if target.is_symlink():
        target.unlink()
    elif target.exists():
        sys.exit(f"setup: {target} is a regular file; move it away first")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(source)
    print(f"setup: linked {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Set up a clone.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--private-dir", type=Path, metavar="DIR")
    mode.add_argument("--no-private-words", action="store_true")
    args = parser.parse_args()
    private = args.private_dir and args.private_dir.expanduser().resolve()
    os.chdir(git("rev-parse", "--show-toplevel"))
    if private:
        words = Path(git("rev-parse", "--git-path", "info/private-words"))
        links = {
            private / "claude-local.md": Path("CLAUDE.md"),
            private / "private-words.txt": words,
        }
        missing = [str(source) for source in links if not source.is_file()]
        if missing:
            sys.exit(f"setup: not found: {', '.join(missing)}")
        for source, target in links.items():
            link(source, target)
        git("config", "--unset-all", "cadrika.privateWords", check=False)
    else:
        git("config", "cadrika.privateWords", "none")
    git("config", "core.hooksPath", ".githooks")
    print("setup: hooks are on")


if __name__ == "__main__":
    main()
