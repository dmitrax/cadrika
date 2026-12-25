"""A repository of its own for each test, and samples of what must be refused.

Forbidden samples are assembled at run time, so this file itself stays clean.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "tools" / "guard.py"
SETUP = ROOT / "tools" / "setup_clone.py"
CYRILLIC = "".join(map(chr, (0x43F, 0x440, 0x43E, 0x431, 0x430)))
WORD = "Zanzibarov"
HOMES = ["/" + "home/someone/x", "/" + "Users/someone/x", "C:" + "\\Users\\someone"]
SECRET = "ghp_" + "wWPw5k4aXcaT4fNP0UcnZwJUVFk6LO0pINUx"


class SampleRepo(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.repo = self.temp / "repo"
        self.private = self.temp / "private"
        self.private.mkdir()
        (self.private / "claude-local.md").write_text("private\n")
        (self.private / "private-words.txt").write_text(f"# people\n{WORD}\n")
        # A hook runs with git's variables set; the samples live in a repository of their own.
        # The same for the variables of an outer test run.
        outer = ("GIT_", "PYTEST_")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(outer)}
        no_config = self.temp / "gitconfig"
        no_config.touch()
        self.env |= {"GIT_CONFIG_GLOBAL": str(no_config), "GIT_CONFIG_NOSYSTEM": "1"}
        no_hooks = self.temp / "no-hooks"
        no_hooks.mkdir()
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.temp)
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.com")
        self.python(SETUP, "--private-dir", str(self.private), check=True)
        self.git("config", "core.hooksPath", str(no_hooks))
        (self.repo / ".gitignore").write_text("CLAUDE.md\n")
        self.commit("chore: start")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        done = self.try_git(*args, cwd=cwd)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def try_git(self, *args: str, cwd: Path | None = None):
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo,
            env=self.env,
            capture_output=True,
            encoding="utf-8",
        )

    def python(self, script: Path, *args: str, check: bool = False, stdin: str = "", env=None):
        return subprocess.run(
            [sys.executable, str(script), *args],
            cwd=self.repo,
            env=env or self.env,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            check=check,
        )

    def write(self, name: str, data: str | bytes) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def expect(self, done, code: int, text: str = "") -> None:
        self.assertEqual(done.returncode, code, done.stderr)
        self.assertIn(text, done.stderr)

    def staged(self, name: str, data: str | bytes, code: int, text: str = "") -> None:
        self.write(name, data)
        self.git("add", "-A")
        done = self.python(GUARD, "--staged")
        self.expect(done, code, text)
        self.assertNotIn(WORD.lower(), done.stderr.lower())

    def push(self, ref: str = "refs/heads/main", sha: str = ""):
        remote = self.temp / "remote.git"
        if not remote.exists():
            self.git("init", "-q", "--bare", str(remote), cwd=self.temp)
        sha = sha or self.git("rev-parse", "HEAD")
        line = f"{ref} {sha} {ref} {'0' * 40}\n"
        return self.python(GUARD, "--push", "origin", str(remote), stdin=line)

    def without_gitleaks(self) -> dict[str, str]:
        git = Path(shutil.which("git"))
        if os.name == "nt":
            # git.exe finds the rest of git next to itself, so a link to it does not work.
            tools = git.parent
            self.assertIsNone(shutil.which("gitleaks", path=str(tools)))
        else:
            # A folder with git alone: the two may be installed side by side.
            tools = self.temp / "bin"
            tools.mkdir()
            (tools / "git").symlink_to(git)
        return self.env | {"PATH": str(tools)}
