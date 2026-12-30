"""Refuse what must not be published: the check behind the git hooks and CI.

Rules:
  1. names of files, directories, branches and tags are ASCII, with no exception;
  2. no Cyrillic in commit messages, nor in file contents outside CYRILLIC_DATA_FILES;
  3. no absolute home paths;
  4. none of the clone's private words. The list is local (`.git/info/private-words`, one
     word per line) and never committed: naming a word here would publish it. A finding
     prints the place, never the word;
  5. code and its documentation only: a file passes when its place and kind are listed below.
     What the engine makes (video, images, texts, subtitles, project files) is refused because
     it is not listed, so a new kind of product needs no new rule. No binary data, and no file
     over MAX_BYTES;
  6. no secrets (gitleaks).

Usage: guard.py --staged            what is staged, read from the index
       guard.py --message FILE      a commit message
       guard.py --push REMOTE URL   the commits a push publishes (refs on stdin, as git gives them)
       guard.py --all               every tracked file, and the history for secrets

Exit: 0 clean, 1 refused, 2 could not check. A check that could not run is never a pass: a
missing gitleaks or word list exits 2. A clone without a list on purpose says so with
`git config cadrika.privateWords none` (tools/setup_clone.py --no-private-words).
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

# Data files whose contents may hold Cyrillic. Their names are ASCII like any other.
CYRILLIC_DATA_FILES: frozenset[str] = frozenset(
    [
        "src/cadrika/adapters/web/editor_ru.json",
        "src/cadrika/montage/fillers_ru.txt",
        "src/cadrika/render/page_ru.json",
        "src/cadrika/render/shorts_ru.json",
    ]
)

# What the repository may hold. Everything else is refused.
ROOT_FILES = frozenset(
    [
        ".gitattributes",
        ".gitignore",
        ".python-version",
        "LICENSE",
        "README.md",
        "pyproject.toml",
        "uv.lock",
    ]
)
KINDS = {
    ".githooks": {""},
    ".github": {".yml"},
    "docs": {".md"},
    "src": {".py"},
    "tests": {".py"},
    "tools": {".py"},
}
# Single files of any other kind the engine itself needs, by full path: a font, a word list.
LISTED_FILES: frozenset[str] = frozenset(
    [
        # A project of schema version 1 as it was written then: synthetic, never regenerated.
        "tests/data/project_v1.json",
        # The same for version 2.
        "tests/data/project_v2.json",
        # The same for version 3.
        "tests/data/project_v3.json",
        # Words a speaker fills a pause with, one on a line.
        "src/cadrika/montage/fillers_ru.txt",
        # The same for version 4.
        "tests/data/project_v4.json",
        # Labels of the pages a person approves films by.
        "src/cadrika/render/page_ru.json",
        "src/cadrika/render/shorts_ru.json",
        # The page of the editor, and its labels in another language. Not the kinds: one more file
        # of a kind is one more question.
        "src/cadrika/adapters/web/editor.html",
        "src/cadrika/adapters/web/editor.css",
        "src/cadrika/adapters/web/editor.js",
        "src/cadrika/adapters/web/editor_ru.json",
        # The letters of hooks and captions, under the SIL Open Font License.
        "src/cadrika/core/fonts/Unbounded-Bold.ttf",
        "src/cadrika/core/fonts/Unbounded-OFL.txt",
        "src/cadrika/core/fonts/SofiaSansExtraCondensed-Black.ttf",
        "src/cadrika/core/fonts/SofiaSans-OFL.txt",
    ]
)

MAX_BYTES = 1_000_000
NEVER_TRACKED = frozenset({"CLAUDE.md", "CLAUDE.local.md"})

CYRILLIC = re.compile("[\u0400-\u052f\u1c80-\u1c8f\u2de0-\u2dff\ua640-\ua69f]")
HOME_PATH = re.compile(
    r"(?<![\w.])/(?:home|Users)/[A-Za-z0-9._-]+|\b[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9._-]+"
)
SCISSORS = "------------------------ >8 ------------------------"


class CannotCheck(Exception):
    """The check could not run, so nothing was certified."""


def git(*args: str) -> bytes:
    done = subprocess.run(["git", *args], capture_output=True)
    if done.returncode:
        reason = done.stderr.decode("utf-8", "replace").strip()
        raise CannotCheck(f"git {args[0]} failed: {reason}")
    return done.stdout


def git_text(*args: str) -> str:
    return git(*args).decode("utf-8", "replace")


def git_names(*args: str) -> list[str]:
    return [os.fsdecode(name) for name in git(*args).split(b"\0") if name]


def load_private_words() -> list[str]:
    setting = subprocess.run(
        ["git", "config", "--get", "cadrika.privateWords"], capture_output=True, encoding="utf-8"
    ).stdout.strip()
    if setting == "none":
        print("guard: private words are off in this clone", file=sys.stderr)
        return []
    hint = "run tools/setup_clone.py"
    if not Path("CLAUDE.md").exists():
        raise CannotCheck(f"CLAUDE.md is missing or a dangling link: {hint}")
    path = Path(git_text("rev-parse", "--git-path", "info/private-words").strip())
    if not path.exists():
        raise CannotCheck(f"the private word list is missing or a dangling link: {hint}")
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    words = [line.casefold() for line in lines if line and not line.startswith("#")]
    if not words:
        raise CannotCheck("the private word list is empty")
    return words


def belongs(path: str) -> bool:
    if path in ROOT_FILES or path in LISTED_FILES:
        return True
    parts = PurePosixPath(path)
    return parts.suffix in KINDS.get(parts.parts[0], ())


class Guard:
    def __init__(self) -> None:
        self.words = load_private_words()
        self.findings: list[str] = []
        self.seen: set[tuple[str, str]] = set()

    def refuse(self, place: str, rule: str) -> None:
        for word in self.words:
            place = re.sub(re.escape(word), "***", place, flags=re.IGNORECASE)
        # ascii() keeps a refused name readable in any terminal and log.
        finding = f"{place if place.isascii() else ascii(place)}: {rule}"
        if finding not in self.findings:
            self.findings.append(finding)

    def has_private_word(self, text: str) -> bool:
        folded = text.casefold()
        return any(word in folded for word in self.words)

    def name(self, kind: str, name: str) -> None:
        if not name.isascii():
            self.refuse(f"{kind} {name}", "the name is not ASCII")
        if self.has_private_word(name):
            self.refuse(f"{kind} {name}", "a private word in the name")

    def text(self, place: str, text: str, *, cyrillic_allowed: bool = False) -> None:
        for number, line in enumerate(text.splitlines(), 1):
            if not cyrillic_allowed and CYRILLIC.search(line):
                self.refuse(f"{place}:{number}", "Cyrillic")
            if HOME_PATH.search(line):
                self.refuse(f"{place}:{number}", "an absolute home path")
            if self.has_private_word(line):
                self.refuse(f"{place}:{number}", "a private word")

    def file(self, path: str, blob: str) -> None:
        """One file by its path and the id of its contents."""
        if (path, blob) in self.seen:
            return
        self.seen.add((path, blob))
        self.name("file", path)
        if path in NEVER_TRACKED:
            self.refuse(path, "must never be tracked")
        if not belongs(path):
            self.refuse(path, "not code or its documentation (see KINDS in tools/guard.py)")
        if int(git_text("cat-file", "-s", blob)) > MAX_BYTES:
            self.refuse(path, f"larger than {MAX_BYTES} bytes")
            return
        data = git("cat-file", "blob", blob)
        # In binary data the bytes of Cyrillic letters occur by chance; the other rules hold.
        binary = b"\0" in data
        if binary and path not in LISTED_FILES:
            self.refuse(path, "binary data")
        allowed = binary or path in CYRILLIC_DATA_FILES
        self.text(path, data.decode("utf-8", "replace"), cyrillic_allowed=allowed)

    def index(self, paths: list[str] | None = None) -> None:
        for entry in git_names("ls-files", "--stage", "-z"):
            meta, path = entry.split("\t", 1)
            mode, blob, _stage = meta.split()
            if paths is not None and path not in paths:
                continue
            if mode == "160000":
                self.refuse(path, "a submodule, which this check cannot read")
                continue
            self.file(path, blob)

    def commit(self, sha: str) -> None:
        place = f"commit {sha[:10]}"
        self.text(f"{place} message", git_text("log", "-1", "--format=%B", sha))
        people = git_text("log", "-1", "--format=%an <%ae>%n%cn <%ce>", sha)
        self.text(f"{place} author or committer", people)
        # -m lists a merge against each parent; --root lists the first commit whole.
        fields = git_names(
            "diff-tree", "-r", "-m", "--root", "--no-commit-id", "--no-renames", "-z", sha
        )
        for meta, path in zip(fields[::2], fields[1::2], strict=True):
            _old_mode, mode, _old_blob, blob, status = meta.split()
            if status == "D":
                continue
            if mode == "160000":
                self.refuse(path, "a submodule, which this check cannot read")
                continue
            self.file(path, blob)

    def secrets(self, *args: str) -> None:
        tool = shutil.which("gitleaks")
        if tool is None:
            raise CannotCheck("gitleaks is missing: nothing was scanned for secrets")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GITLEAKS_")}
        command = [tool, "git", "--redact", "--no-banner", "--exit-code", "42", *args, "."]
        done = subprocess.run(
            command, capture_output=True, encoding="utf-8", errors="replace", env=env
        )
        if done.returncode == 42:
            self.refuse("gitleaks", "a secret (gitleaks git --redact --verbose shows where)")
        elif done.returncode:
            raise CannotCheck(f"gitleaks failed: {done.stderr.strip()}")


def check_staged(guard: Guard) -> None:
    head = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], capture_output=True)
    guard.name("branch", os.fsdecode(head.stdout.strip()))
    changed = git_names("diff", "--cached", "--name-only", "--no-renames", "--diff-filter=d", "-z")
    guard.index(changed)
    guard.secrets("--pre-commit", "--staged")


def check_message(guard: Guard, path: str) -> None:
    # Lines of comments are git's own and may be translated; what stays in the message is
    # checked again before a push.
    text = Path(path).read_text(encoding="utf-8", errors="replace").split(SCISSORS)[0]
    lines = ["" if line.startswith("#") else line for line in text.splitlines()]
    guard.text("commit message", "\n".join(lines))


def check_push(guard: Guard, url: str, refs: list[str]) -> None:
    updates = [line.split() for line in refs if line.strip()]
    updates = [u for u in updates if set(u[1]) != {"0"}]
    if not updates:
        return
    # What the remote holds now: a remote-tracking ref may be stale or from another address.
    held = [line.split()[0] for line in git_text("ls-remote", "--", url).splitlines()]
    known = [
        f"^{sha}"
        for sha in sorted(set(held))
        if not subprocess.run(
            ["git", "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True
        ).returncode
    ]
    for _local_ref, sha, remote_ref, _remote_sha in updates:
        guard.name("ref", remote_ref)
        while (kind := git_text("cat-file", "-t", sha).strip()) == "tag":
            body = git_text("cat-file", "tag", sha)
            guard.text(f"tag {remote_ref}", body)
            sha = body.split(maxsplit=2)[1]
        if kind != "commit":
            raise CannotCheck(f"{remote_ref} points at a {kind}")
        commits = git_text("rev-list", sha, *known).split()
        for commit in commits:
            guard.commit(commit)
        if commits:
            guard.secrets("--log-opts", " ".join([sha, *known]))


def check_all(guard: Guard) -> None:
    if git_text("rev-parse", "--is-shallow-repository").strip() != "false":
        raise CannotCheck("the clone is shallow: most of the history would go unscanned")
    guard.index()
    guard.secrets()


def main() -> int:
    parser = argparse.ArgumentParser(description="Refuse what must not be published.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--message", metavar="FILE")
    mode.add_argument("--push", nargs=2, metavar=("REMOTE", "URL"))
    mode.add_argument("--all", action="store_true")
    args = parser.parse_args()
    try:
        message = args.message and os.path.abspath(args.message)
        os.chdir(git_text("rev-parse", "--show-toplevel").rstrip("\n"))
        guard = Guard()
        if args.staged:
            check_staged(guard)
        elif message:
            check_message(guard, message)
        elif args.push:
            # Bytes, because a ref name need not be valid UTF-8.
            refs = [os.fsdecode(line) for line in sys.stdin.buffer.read().splitlines()]
            check_push(guard, args.push[1], refs)
        else:
            check_all(guard)
    except (CannotCheck, OSError) as error:
        print(f"guard: could not check: {error}", file=sys.stderr)
        return 2
    for finding in guard.findings:
        print(f"guard: {finding}", file=sys.stderr)
    if guard.findings:
        print("guard: refused", file=sys.stderr)
    return 1 if guard.findings else 0


if __name__ == "__main__":
    sys.exit(main())
