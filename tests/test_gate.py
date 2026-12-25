"""The gate must turn red for every kind of failure, and name the check that failed."""

import shutil

from sample_repo import ROOT, SampleRepo

CHECKS = {"committed", "lint", "format", "guard", "tests"}


class Gate(SampleRepo):
    def setUp(self) -> None:
        super().setUp()
        for name in ("tools/gate.py", "tools/guard.py", "pyproject.toml", ".gitignore"):
            (self.repo / name).parent.mkdir(exist_ok=True)
            shutil.copy(ROOT / name, self.repo / name)
        self.write("tests/test_sample.py", "def test_sample():\n    assert True\n")
        self.commit("chore: a small project")

    def gate(self, *failing: str, text: str = "", env=None) -> None:
        done = self.python(self.repo / "tools" / "gate.py", env=env)
        failed = {name for name in CHECKS if f"gate: {name}: FAILED" in done.stdout}
        passed = {name for name in CHECKS if f"gate: {name}: ok" in done.stdout}
        self.assertEqual(failed, set(failing), done.stdout + done.stderr)
        self.assertEqual(passed, CHECKS - set(failing), done.stdout + done.stderr)
        self.assertIn(text, done.stdout)
        self.assertEqual(done.returncode, 1 if failing else 0)

    def test_clean(self):
        self.gate()

    def test_failing_test(self):
        self.write("tests/test_sample.py", "def test_sample():\n    raise AssertionError\n")
        self.commit("test: break")
        self.gate("tests", text="1 failed")

    def test_no_tests_at_all(self):
        self.git("rm", "-q", "tests/test_sample.py")
        self.write("tests/helper.py", "")
        self.commit("test: remove")
        self.gate("tests", text="no tests ran")

    def test_lint(self):
        self.write("src/a.py", "import os\n")
        self.commit("feat: one")
        self.gate("lint", text="F401")

    def test_format(self):
        self.write("src/a.py", "x = {  }\n")
        self.commit("feat: one")
        self.gate("format", text="would be reformatted")

    def test_guard_refuses(self):
        self.write("docs/post.txt", "plain english text\n")
        self.commit("docs: one")
        self.gate("guard", text="docs/post.txt: not code")

    def test_guard_cannot_check(self):
        self.gate("guard", text="gitleaks is missing", env=self.without_gitleaks())

    def test_uncommitted_file(self):
        self.write("src/a.py", "x = 1\n")
        self.gate("committed", text="?? src/")
