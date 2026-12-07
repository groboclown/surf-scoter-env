#SPDX:MIT
"""Test the fetch_review module: which fetched changes are pointed out."""
import unittest

import yaml

from surf_scoter_lib import fetch_review
from surf_scoter_lib.vcs_files import Change, Changed, ChangeSet, Kind

from .. import REPO

ADDED = Changed(Change.ADDED, Kind.FILE, None)


def changes(**files: Changed) -> ChangeSet:
    return ChangeSet("a" * 40, "b" * 40, files)


class MatchTest(unittest.TestCase):
    """Patterns, as `fetch-review-paths` gives them."""

    def test_matches(self) -> None:
        cases = [
            ("Makefile", "Makefile", True),
            ("src/Makefile", "Makefile", True),
            ("src/Makefile.am", "Makefile", False),
            ("a/b/run.sh", "*.sh", True),
            (".vscode/settings.json", ".vscode", True),
            ("sub/.VSCode/tasks.json", ".vscode", True),
            (".github/workflows/ci.yml", ".github/workflows", True),
            ("x/.github/workflows/ci.yml", ".github/workflows", False),
            (".github/CODEOWNERS", ".github/workflows", False),
            (".github/workflows", ".github/workflows/", True),
            ("requirements-dev.txt", "requirements*.txt", True),
            ("a", "", False),
            ("a/b", "a//b", False),
        ]
        for path, pattern, expected in cases:
            with self.subTest(path=path, pattern=pattern):
                self.assertEqual(fetch_review.matches(path, pattern), expected)


class ReasonsTest(unittest.TestCase):
    """Why a changed file is pointed out."""

    def test_kinds(self) -> None:
        cases = [
            (Changed(Change.ADDED, Kind.SYMLINK, None), ("a symlink",)),
            (Changed(Change.MODIFIED, Kind.SYMLINK, Kind.FILE), ("a symlink",)),
            (Changed(Change.ADDED, Kind.SUBMODULE, None), ("a submodule",)),
            (Changed(Change.ADDED, Kind.EXECUTABLE, None), ("executable",)),
            (Changed(Change.MODIFIED, Kind.EXECUTABLE, Kind.EXECUTABLE), ("executable",)),
            (Changed(Change.MODIFIED, Kind.EXECUTABLE, Kind.FILE), ("made executable",)),
            (Changed(Change.MODIFIED, Kind.FILE, Kind.EXECUTABLE), ()),
            (Changed(Change.DELETED, None, Kind.SYMLINK), ()),
            (ADDED, ()),
        ]
        for changed, reasons in cases:
            with self.subTest(changed=changed):
                self.assertEqual(fetch_review.reasons_for("src/x", changed, []), reasons)

    def test_names_and_patterns(self) -> None:
        self.assertEqual(fetch_review.reasons_for("a\nb", ADDED, []), ("an unusual name",))
        self.assertEqual(fetch_review.reasons_for("café", ADDED, []), ("an unusual name",))
        deleted = Changed(Change.DELETED, None, Kind.FILE)
        self.assertEqual(
            fetch_review.reasons_for(".github/workflows/ci.sh", deleted, [".github", "*.sh", "*.py"]),
            ("matches `.github`", "matches `*.sh`"),
        )


class ReportTest(unittest.TestCase):
    """The report's lines."""

    def test_flagged(self) -> None:
        lines = fetch_review.report(changes(**{
            "src/main.c": ADDED,
            "Makefile": Changed(Change.MODIFIED, Kind.FILE, Kind.FILE),
            "evil\x1b]0;x\x07": ADDED,
        }), ["Makefile"], "feature")
        self.assertEqual(lines[0], "feature changes 3 files.")
        self.assertIn("these 2", lines[1])
        self.assertEqual(lines[2:], [
            "  modified  Makefile  (matches `Makefile`)",
            "  added     'evil\\x1b]0;x\\x07'  (an unusual name)",
        ])
        self.assertNotIn("\x1b", "".join(lines))

    def test_nothing_flagged(self) -> None:
        lines = fetch_review.report(changes(**{"src/main.c": ADDED}), [], "feature")
        self.assertEqual(lines[0], "feature changes 1 file.")
        self.assertIn("None of them", lines[1])

    def test_unrelated_and_capped(self) -> None:
        files = {f"bin/{i:03}": Changed(Change.ADDED, Kind.EXECUTABLE, None) for i in range(fetch_review.MAX_LISTED + 5)}
        lines = fetch_review.report(ChangeSet(None, "b" * 40, files), [], "feature")
        self.assertIn("shares no history", lines[0])
        self.assertEqual(len(lines), 2 + fetch_review.MAX_LISTED + 1)
        self.assertEqual(lines[-1], "  ... and 5 more.")


class DistributionTest(unittest.TestCase):
    """The distribution's list."""

    def test_setup_list(self) -> None:
        setup = yaml.safe_load((REPO / "dist-files" / "setup.yaml").read_text(encoding="utf-8"))
        patterns = setup["verification"]["value-lists"]["fetch-review-paths"]
        self.assertTrue(all(isinstance(p, str) and p for p in patterns))
        self.assertEqual(len(patterns), len(set(patterns)))
        for path in (
            ".surf-scoter.d/project.yaml", ".github/workflows/ci.yml", "package.json",
            "sub/Makefile", ".vscode/tasks.json", ".gitattributes", "scripts/build.sh",
        ):
            with self.subTest(path=path):
                self.assertTrue(any(fetch_review.matches(path, p) for p in patterns))
        self.assertFalse(any(fetch_review.matches("src/main.c", p) for p in patterns))
        guarded = setup["verification"]["value-lists"]["guarded-removals"]
        self.assertIn("verification:value-lists:fetch-review-paths", guarded)
        self.assertIn("git-vcs:runs:changed-files", setup["verification"]["value-lists"]["guarded"])


if __name__ == "__main__":
    unittest.main()
