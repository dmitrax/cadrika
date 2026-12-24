"""The guard must refuse every sample that breaks a rule, and pass the clean ones.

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


class GuardCase(unittest.TestCase):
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
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.temp)
        self.git("config", "user.name", "tester")
        self.git("config", "user.email", "tester@example.com")
        self.python(SETUP, "--private-dir", str(self.private), check=True)
        self.git("config", "core.hooksPath", os.devnull)
        (self.repo / ".gitignore").write_text("CLAUDE.local.md\n")
        self.commit("chore: start")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        done = subprocess.run(
            ["git", *args], cwd=cwd or self.repo, env=self.env, capture_output=True, text=True
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def python(self, script: Path, *args: str, check: bool = False, stdin: str = "", env=None):
        return subprocess.run(
            [sys.executable, str(script), *args],
            cwd=self.repo,
            env=env or self.env,
            input=stdin,
            capture_output=True,
            text=True,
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


class Staged(GuardCase):
    def test_clean(self):
        self.staged("src/a.py", "print('dash \u2014 is fine')\n", 0)

    def test_cyrillic_text(self):
        self.staged("src/a.py", f"ok\n# {CYRILLIC}\n", 1, "src/a.py:2: Cyrillic")

    def test_cyrillic_file_name(self):
        self.staged(f"src/{CYRILLIC}.py", "x\n", 1, "the name is not ASCII")

    def test_cyrillic_directory_name(self):
        self.staged(f"src/{CYRILLIC}/a.py", "x\n", 1, "the name is not ASCII")

    def test_other_non_ascii_name(self):
        self.staged("src/caf\u00e9.py", "x\n", 1, "the name is not ASCII")

    def test_cyrillic_branch(self):
        self.git("switch", "-q", "-c", CYRILLIC)
        self.staged("src/a.py", "x\n", 1, "the name is not ASCII")

    def test_home_paths(self):
        for number, home in enumerate(HOMES):
            with self.subTest(number):
                self.staged("src/a.py", f"p = '{home}'\n", 1, "src/a.py:1: an absolute home path")

    def test_private_word_any_case(self):
        self.staged("src/a.py", f"# {WORD.upper()}\n", 1, "src/a.py:1: a private word")

    def test_private_word_in_name(self):
        self.staged(f"src/{WORD}.py", "x\n", 1, "a private word in the name")

    def test_products_are_refused_everywhere(self):
        products = """clip.mp4 src/clip.MP4 docs/cover.png tests/voice.wav src/talk.srt docs/post.txt
            src/project.json docs/post.html docs/deck.pdf src/description.md post.md work/a.py
            output/post.md clip"""
        for name in products.split():
            self.write(name, "plain english text\n")
        self.git("add", "-A")
        done = self.python(GUARD, "--staged")
        self.expect(done, 1)
        for name in products.split():
            with self.subTest(name):
                self.assertIn(f"guard: {name}: not code", done.stderr)

    def test_code_and_documentation_pass(self):
        names = """pyproject.toml uv.lock docs/a.md src/pkg/a.py tests/a.py tools/a.py
            .github/workflows/ci.yml .githooks/pre-commit"""
        for name in names.split():
            self.write(name, "x\n")
        self.git("add", "-A")
        self.expect(self.python(GUARD, "--staged"), 0)

    def test_binary_under_a_code_name(self):
        self.staged("src/a.py", b"\0\1", 1, "binary data")

    def test_large_file(self):
        self.staged("src/big.py", "x" * 1_000_001, 1, "larger than")

    def test_secret(self):
        self.staged("src/a.py", f"token = '{SECRET}'\n", 1, "a secret")

    def test_private_instructions_tracked(self):
        (self.repo / "CLAUDE.local.md").unlink()
        (self.repo / ".gitignore").unlink()
        self.staged("CLAUDE.local.md", "x\n", 1, "must never be tracked")

    def test_index_is_judged_not_the_working_tree(self):
        self.write("src/a.py", f"# {CYRILLIC}\n")
        self.git("add", "-A")
        self.write("src/a.py", "clean\n")
        self.expect(self.python(GUARD, "--staged"), 1, "Cyrillic")

    def test_data_file_may_hold_cyrillic_but_its_name_may_not(self):
        names = ["data/fillers.txt", f"data/{CYRILLIC}.txt"]
        source = GUARD.read_text(encoding="utf-8")
        empty = "CYRILLIC_DATA_FILES: frozenset[str] = frozenset()"
        self.assertIn(empty, source)
        patched = self.temp / "guard.py"
        no_files = "LISTED_FILES: frozenset[str] = frozenset()"
        self.assertIn(no_files, source)
        listed = f"frozenset({names!r})"
        source = source.replace(empty, f"CYRILLIC_DATA_FILES = {listed}")
        source = source.replace(no_files, f"LISTED_FILES = {listed}")
        patched.write_text(source, encoding="utf-8")
        self.write(names[0], CYRILLIC)
        self.git("add", "-A")
        self.expect(self.python(patched, "--staged"), 0)
        self.write(names[1], CYRILLIC)
        self.git("add", "-A")
        self.expect(self.python(patched, "--staged"), 1, "the name is not ASCII")


class CannotCheck(GuardCase):
    def test_no_gitleaks(self):
        # A folder with git alone: the two may be installed side by side.
        tools = self.temp / "bin"
        tools.mkdir()
        (tools / "git").symlink_to(shutil.which("git"))
        env = self.env | {"PATH": str(tools)}
        self.expect(self.python(GUARD, "--staged", env=env), 2, "gitleaks is missing")

    def test_dangling_word_list(self):
        (self.private / "private-words.txt").unlink()
        self.expect(self.python(GUARD, "--staged"), 2, "word list is missing")

    def test_empty_word_list(self):
        (self.private / "private-words.txt").write_text("# nothing\n")
        self.expect(self.python(GUARD, "--staged"), 2, "word list is empty")

    def test_dangling_private_instructions(self):
        (self.private / "claude-local.md").unlink()
        self.expect(self.python(GUARD, "--staged"), 2, "CLAUDE.local.md is missing")

    def test_clone_without_private_words_on_purpose(self):
        (self.repo / "CLAUDE.local.md").unlink()
        self.python(SETUP, "--no-private-words", check=True)
        self.expect(self.python(GUARD, "--staged"), 0, "private words are off")


class Message(GuardCase):
    def message(self, text: str, code: int, expected: str = "") -> None:
        self.write("../message", text)
        self.expect(self.python(GUARD, "--message", str(self.temp / "message")), code, expected)

    def test_clean_with_translated_comments(self):
        self.message(f"fix: a thing\n\n# {CYRILLIC}\n", 0)

    def test_cyrillic(self):
        self.message(f"fix: {CYRILLIC}\n", 1, "commit message:1: Cyrillic")

    def test_private_word(self):
        self.message(f"fix: a thing\n\nfor {WORD}\n", 1, "commit message:3: a private word")


class Push(GuardCase):
    def test_clean(self):
        self.expect(self.push(), 0)

    def test_text_removed_by_a_later_commit(self):
        self.write("src/a.py", f"# {CYRILLIC}\n")
        self.commit("feat: one")
        self.write("src/a.py", "clean\n")
        self.commit("feat: two")
        self.expect(self.push(), 1, "src/a.py:1: Cyrillic")

    def test_message(self):
        self.commit(f"feat: {CYRILLIC}")
        self.expect(self.push(), 1, "message:1: Cyrillic")

    def test_author(self):
        self.git("config", "user.name", WORD)
        self.commit("feat: one")
        self.expect(self.push(), 1, "author or committer")

    def test_secret_in_history(self):
        self.write("src/a.py", f"token = '{SECRET}'\n")
        self.commit("feat: one")
        self.write("src/a.py", "clean\n")
        self.commit("feat: two")
        self.expect(self.push(), 1, "a secret")

    def test_branch_name(self):
        self.expect(self.push(f"refs/heads/{CYRILLIC}"), 1, "the name is not ASCII")

    def test_tag_text(self):
        self.git("tag", "-a", "v1", "-m", CYRILLIC)
        done = self.push("refs/tags/v1", self.git("rev-parse", "v1"))
        self.expect(done, 1, "tag refs/tags/v1")

    def test_unreachable_remote(self):
        line = f"refs/heads/main {self.git('rev-parse', 'HEAD')} refs/heads/main {'0' * 40}\n"
        done = self.python(GUARD, "--push", "origin", str(self.temp / "nowhere"), stdin=line)
        self.expect(done, 2, "could not check")


class Everything(GuardCase):
    def test_clean(self):
        self.expect(self.python(GUARD, "--all"), 0)

    def test_refused(self):
        self.write("src/a.py", f"# {CYRILLIC}\n")
        self.commit("feat: one")
        self.expect(self.python(GUARD, "--all"), 1, "src/a.py:1: Cyrillic")


if __name__ == "__main__":
    unittest.main()
