#SPDX:MIT
"""Test the vcs_file.py handler's command line."""
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import vcs_file
from surf_scoter_lib import fileutil

from .log_capture import capture_log


class ParseTest(unittest.TestCase):
    """What the command line takes."""

    def test_options(self) -> None:
        """Values, flags, `--own`, and the denylist up to `--`."""
        args = vcs_file.parse([
            "merge-setup", "/p", "--ignore-file", ".i", "--own", "/o", "/s", "lbl",
            "--exclude", "-weird", ".git", "--", "--delete", "--max-files", "9",
        ])
        self.assertEqual({"project": "/p", "state": "/s", "label": "lbl"}, args.positional)
        self.assertEqual(["-weird", ".git"], args.exclude)
        self.assertEqual({"--delete"}, args.flags)
        self.assertEqual([Path("/o")], args.own)
        self.assertEqual(9, args.limits().max_files)
        self.assertEqual([".git"], vcs_file.parse(["show", "/p", "/s", "l", "--exclude", ".git"]).exclude)

    def test_refused(self) -> None:
        """Unknown actions, options and counts, bad labels and limits, relative paths."""
        for argv in (
            [], ["nope"], ["show", "/p", "/s"], ["show", "/p", "/s", "l", "--delete"],
            ["show", "/p", "/s", "a..b"], ["show", "/p", "/s", "-l"],
        ):
            with self.subTest(argv=argv), self.assertRaises(vcs_file.UsageErr):
                vcs_file.parse(argv)
        with self.assertRaises(vcs_file.UsageErr):
            vcs_file.parse(["show", "/p", "/s", "l", "--max-files", "x"]).limits()
        with self.assertRaises(vcs_file.UsageErr):
            vcs_file.parse(["show", "p", "/s", "l"]).path("project")


class MainTest(unittest.TestCase):
    """Each action, through `main`."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(os.path.realpath(directory))
        self.project = self.tmp / "p"
        self.project.mkdir()
        (self.project / "f").write_text("one\n")
        self.clone = self.tmp / "c"
        self.state = self.tmp / "s"

    def main(self, *argv: str) -> tuple[int, str, str]:
        with capture_log() as (out, err):
            code = vcs_file.main(["vcs_file.py", *argv, "--exclude", ".env", "--"])
        return code, out.getvalue(), err.getvalue()

    def test_round_trip(self) -> None:
        """Clone, fetch, report, show, set up, merge and commit."""
        p, c, s = str(self.project), str(self.clone), str(self.state)
        self.assertEqual(0, self.main("clone", p, c, s)[0])
        (self.clone / "f").write_text("two\n")
        (self.clone / "special").write_text("x")
        os.chmod(self.clone / "special", 0o4644)
        code, _, err = self.main("fetch", p, c, s, "clone")
        self.assertEqual(0, code, err)
        if not fileutil.is_windows():
            self.assertIn("setuid", err)
        code, out, _ = self.main("changed-files", p, s, "clone")
        self.assertEqual("modified", json.loads(out)["files"]["f"]["change"])
        self.assertIn("+two", self.main("show", p, s, "clone")[1])
        code, out, err = self.main("merge-setup", p, s, "clone")
        self.assertEqual(0, code, err)
        self.assertIn("modify   f", err)
        workspace = json.loads(out)["workspace"]
        self.assertEqual(0, self.main("tool-two-way", workspace)[0])
        self.assertEqual(0, self.main("merge-commit", p, s, "clone", "--dry-run")[0])
        self.assertEqual(0, self.main("merge-commit", p, s, "clone")[0])
        self.assertEqual("two\n", (self.project / "f").read_text())
        self.assertEqual("x", (self.project / "special").read_text())
        self.assertEqual(0, os.stat(self.project / "special").st_mode & 0o7000)
        self.assertIn("no merge in progress", self.main("merge-abort", s, "clone")[2])

    def test_failures(self) -> None:
        """A usage error is 2; a failure, 1."""
        self.assertEqual(2, self.main("nope")[0])
        code, _, err = self.main("merge-setup", str(self.project), str(self.state), "clone")
        self.assertEqual(1, code)
        self.assertIn("scoter fetch clone", err)
        self.assertEqual(2, self.main("tool-interactive", str(self.tmp))[0])


if __name__ == "__main__":
    unittest.main()
