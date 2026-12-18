#SPDX:MIT
"""Test what the file VCS leaves out."""
import unittest

from surf_scoter_lib.file_vcs import ignore

DENYLIST = [".git", ".env*", "*.pem", ".ssh", "id_rsa*"]


class IgnoreRulesTest(unittest.TestCase):
    """The ignore file's subset of `.gitignore`."""

    def test_patterns(self) -> None:
        """Names anywhere, anchored paths, directories only, `**`, and case."""
        rules = ignore.IgnoreRules.parse(
            "# comment\n\nbuild/\n/top.txt\ndocs/*.html\n**/cache\nlogs/**\n*.LOG\n",
        )
        self.assertEqual([], rules.problems)
        cases = [
            ("build", True, True), ("src/build", True, True), ("build", False, False),
            ("top.txt", False, True), ("sub/top.txt", False, False),
            ("docs/a.html", False, True), ("x/docs/a.html", False, False),
            ("cache", True, True), ("a/b/cache", False, True),
            ("logs/a/b", False, True), ("logs", True, False),
            ("x/run.log", False, True), ("README", False, False),
        ]
        for path, is_dir, expected in cases:
            with self.subTest(path=path, is_dir=is_dir):
                self.assertEqual(expected, rules.matches(path, is_dir))

    def test_problems(self) -> None:
        """`!` isn't supported, and a pattern with `..` isn't taken."""
        rules = ignore.IgnoreRules.parse("!keep\na/../b\n/\n")
        self.assertEqual(2, len(rules.problems))
        self.assertEqual([], rules.patterns)


class ExclusionsTest(unittest.TestCase):
    """The denylist, the ignore file and the tools' own paths together."""

    def setUp(self) -> None:
        self.ex = ignore.load(DENYLIST + ["  "], ".scoterignore", "secrets.json\n", ["state/clone"])

    def test_reason(self) -> None:
        """Each source of exclusion says so."""
        self.assertIn("denylist", self.ex.reason("config/.env.local", False) or "")
        self.assertIn("denylist", self.ex.reason("keys/ID_RSA.pub", False) or "")
        self.assertIn("ignore file", self.ex.reason("a/secrets.json", False) or "")
        self.assertIn("own state", self.ex.reason("state/clone", True) or "")
        self.assertIsNone(self.ex.reason("src/main.c", False))

    def test_excluded_checks_directories(self) -> None:
        """A path inside an excluded directory is excluded."""
        self.assertIsNotNone(self.ex.excluded(".ssh/config", False))
        self.assertIsNotNone(self.ex.excluded("state/clone/x", False))
        self.assertIsNone(self.ex.excluded("src/env/x", False))

    def test_protected(self) -> None:
        """The ignore file and the VCS directories are never written, whatever the denylist says."""
        loose = ignore.load([], ".scoterignore", None)
        self.assertIn("ignore file", loose.is_protected(".SCOTERIGNORE") or "")
        self.assertIn("VCS directory", loose.is_protected("a/.hg/hgrc") or "")
        self.assertIsNone(loose.is_protected("src/.scoterignore"))
        self.assertIsNotNone(self.ex.is_protected("x.pem"))


if __name__ == "__main__":
    unittest.main()
