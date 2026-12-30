"""The guard must refuse every sample that breaks a rule, and pass the clean ones."""

import unittest

from sample_repo import CYRILLIC, GUARD, HOMES, SECRET, SETUP, WORD, SampleRepo


class Staged(SampleRepo):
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
        products = """clip.mp4 src/clip.MP4 docs/cover.png tests/voice.wav src/talk.srt
            docs/post.txt src/project.json docs/post.html docs/deck.pdf src/description.md
            post.md work/a.py output/post.md clip"""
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

    def test_a_listed_file_opens_no_door_for_its_neighbours(self):
        listed = "tests/data/project_v1.json"
        neighbours = """tests/data/project.json tests/data/project_v9.json tests/project_v1.json
            tests/data/project_v1.json.bak data/tests/project_v1.json project_v1.json"""
        for name in (listed, *neighbours.split()):
            self.write(name, "{}\n")
        self.git("add", "-A")
        done = self.python(GUARD, "--staged")
        self.expect(done, 1)
        self.assertNotIn(f"guard: {listed}:", done.stderr)
        for name in neighbours.split():
            with self.subTest(name):
                self.assertIn(f"guard: {name}: not code", done.stderr)

    def test_labels_of_one_language_let_no_other_text_in(self):
        listed = "src/cadrika/render/page_ru.json"
        self.write(listed, f'{{"a": "{CYRILLIC}"}}\n')
        self.git("add", "-A")
        self.expect(self.python(GUARD, "--staged"), 0)
        neighbours = ("src/cadrika/render/film_ru.json", "src/cadrika/page_ru.json")
        for name in neighbours:
            self.write(name, f'{{"a": "{CYRILLIC}"}}\n')
        self.git("add", "-A")
        done = self.python(GUARD, "--staged")
        self.expect(done, 1)
        self.assertNotIn(f"guard: {listed}:", done.stderr)
        for name in neighbours:
            self.assertIn(f"guard: {name}: not code", done.stderr)
            self.assertIn(f"guard: {name}:1: Cyrillic", done.stderr)

    def test_the_page_of_the_editor_lets_no_other_page_in(self):
        place = "src/cadrika/adapters/web"
        for name in ("editor.html", "editor.css", "editor.js"):
            self.write(f"{place}/{name}", "plain\n")
        self.git("add", "-A")
        self.expect(self.python(GUARD, "--staged"), 0)
        neighbours = (f"{place}/other.js", f"{place}/film.html", "src/cadrika/editor.js")
        for name in neighbours:
            self.write(name, "plain\n")
        self.write(f"{place}/editor.js", f"// {CYRILLIC}\n")
        self.git("add", "-A")
        done = self.python(GUARD, "--staged")
        self.expect(done, 1)
        for name in neighbours:
            self.assertIn(f"guard: {name}: not code", done.stderr)
        self.assertIn(f"guard: {place}/editor.js:1: Cyrillic", done.stderr)

    def test_a_listed_font_opens_no_door_for_another(self):
        place = self.repo / "src/cadrika/core/fonts"
        place.mkdir(parents=True)
        for name in ("Unbounded-Bold.ttf", "Unbounded-Black.ttf"):
            (place / name).write_bytes(b"\0\1\0\0 letters")
        self.git("add", "-A")
        done = self.python(GUARD, "--staged")
        self.expect(done, 1)
        self.assertNotIn("Unbounded-Bold.ttf", done.stderr)
        self.assertIn("fonts/Unbounded-Black.ttf: not code", done.stderr)
        self.assertIn("fonts/Unbounded-Black.ttf: binary data", done.stderr)

    def test_binary_under_a_code_name(self):
        self.staged("src/a.py", b"\0\1", 1, "binary data")

    def test_large_file(self):
        self.staged("src/big.py", "x" * 1_000_001, 1, "larger than")

    def test_secret(self):
        self.staged("src/a.py", f"token = '{SECRET}'\n", 1, "a secret")

    def test_private_instructions_tracked(self):
        (self.repo / "CLAUDE.md").unlink()
        (self.repo / ".gitignore").unlink()
        self.staged("CLAUDE.md", "x\n", 1, "must never be tracked")

    def test_index_is_judged_not_the_working_tree(self):
        self.write("src/a.py", f"# {CYRILLIC}\n")
        self.git("add", "-A")
        self.write("src/a.py", "clean\n")
        self.expect(self.python(GUARD, "--staged"), 1, "Cyrillic")

    def test_data_file_may_hold_cyrillic_but_its_name_may_not(self):
        names = ["data/fillers.txt", f"data/{CYRILLIC}.txt"]
        source = GUARD.read_text(encoding="utf-8")
        words = "CYRILLIC_DATA_FILES: frozenset[str] = frozenset(\n    ["
        self.assertIn(words, source)
        patched = self.temp / "guard.py"
        files = "LISTED_FILES: frozenset[str] = frozenset(\n    ["
        self.assertIn(files, source)
        source = source.replace(words, f"{words}\n        *{names!r},")
        source = source.replace(files, f"{files}\n        *{names!r},")
        patched.write_text(source, encoding="utf-8")
        self.write(names[0], CYRILLIC)
        self.git("add", "-A")
        self.expect(self.python(patched, "--staged"), 0)
        self.write(names[1], CYRILLIC)
        self.git("add", "-A")
        self.expect(self.python(patched, "--staged"), 1, "the name is not ASCII")


class CannotCheck(SampleRepo):
    def test_no_gitleaks(self):
        env = self.without_gitleaks()
        self.expect(self.python(GUARD, "--staged", env=env), 2, "gitleaks is missing")

    def test_dangling_word_list(self):
        (self.private / "private-words.txt").unlink()
        self.expect(self.python(GUARD, "--staged"), 2, "word list is missing")

    def test_empty_word_list(self):
        (self.private / "private-words.txt").write_text("# nothing\n")
        self.expect(self.python(GUARD, "--staged"), 2, "word list is empty")

    def test_dangling_private_instructions(self):
        (self.private / "claude-local.md").unlink()
        self.expect(self.python(GUARD, "--staged"), 2, "CLAUDE.md is missing")

    def test_clone_without_private_words_on_purpose(self):
        (self.repo / "CLAUDE.md").unlink()
        self.python(SETUP, "--no-private-words", check=True)
        self.expect(self.python(GUARD, "--staged"), 0, "private words are off")


class Message(SampleRepo):
    def message(self, text: str, code: int, expected: str = "") -> None:
        self.write("../message", text)
        self.expect(self.python(GUARD, "--message", str(self.temp / "message")), code, expected)

    def test_clean_with_translated_comments(self):
        self.message(f"fix: a thing\n\n# {CYRILLIC}\n", 0)

    def test_cyrillic(self):
        self.message(f"fix: {CYRILLIC}\n", 1, "commit message:1: Cyrillic")

    def test_private_word(self):
        self.message(f"fix: a thing\n\nfor {WORD}\n", 1, "commit message:3: a private word")


class Push(SampleRepo):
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


class Everything(SampleRepo):
    def test_clean(self):
        self.expect(self.python(GUARD, "--all"), 0)

    def test_refused(self):
        self.write("src/a.py", f"# {CYRILLIC}\n")
        self.commit("feat: one")
        self.expect(self.python(GUARD, "--all"), 1, "src/a.py:1: Cyrillic")

    def test_shallow_clone(self):
        self.commit("feat: one")
        shallow = self.temp / "shallow"
        self.git("clone", "-q", "--depth", "1", self.repo.as_uri(), str(shallow), cwd=self.temp)
        self.git("config", "cadrika.privateWords", "none", cwd=shallow)
        self.repo = shallow
        self.expect(self.python(GUARD, "--all"), 2, "the clone is shallow")


if __name__ == "__main__":
    unittest.main()
