"""The hooks themselves, run by git: a rule is worth nothing if its hook does not start."""

import shutil

from sample_repo import CYRILLIC, ROOT, SampleRepo


class Hooks(SampleRepo):
    def setUp(self) -> None:
        super().setUp()
        shutil.copytree(ROOT / ".githooks", self.repo / ".githooks")
        (self.repo / "tools").mkdir()
        shutil.copy(ROOT / "tools" / "guard.py", self.repo / "tools")
        self.commit("chore: add the hooks")
        self.remote = self.temp / "remote.git"
        self.git("init", "-q", "--bare", str(self.remote), cwd=self.temp)
        self.without_hooks = self.git("config", "core.hooksPath")
        self.git("config", "core.hooksPath", ".githooks")

    def try_commit(self, message: str):
        self.git("add", "-A")
        return self.try_git("commit", "-q", "-m", message)

    def try_push(self):
        return self.try_git("push", "-q", str(self.remote), "HEAD:refs/heads/main")

    def test_clean_commit_and_push(self):
        self.write("src/a.py", "x = 1\n")
        self.expect(self.try_commit("feat: one"), 0)
        self.expect(self.try_push(), 0)
        self.assertEqual(
            self.git("rev-parse", "main", cwd=self.remote), self.git("rev-parse", "HEAD")
        )

    def test_pre_commit(self):
        self.write("docs/post.txt", "plain english text\n")
        self.expect(self.try_commit("docs: one"), 1, "docs/post.txt: not code")

    def test_commit_msg(self):
        self.write("src/a.py", "x = 1\n")
        self.expect(self.try_commit(f"feat: {CYRILLIC}"), 1, "commit message:1: Cyrillic")

    def test_pre_push(self):
        self.write("src/a.py", f"# {CYRILLIC}\n")
        self.git("config", "core.hooksPath", self.without_hooks)
        self.commit("feat: one")
        self.git("config", "core.hooksPath", ".githooks")
        self.expect(self.try_push(), 1, "src/a.py:1: Cyrillic")
        self.assertEqual(self.git("for-each-ref", cwd=self.remote), "")
