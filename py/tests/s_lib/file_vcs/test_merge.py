#SPDX:MIT
"""Test the staged merge: setup, the merge tools, and commit."""
import os
import stat
import unittest

from surf_scoter_lib.file_vcs import difftext, ignore, merge, ops, workspace
from surf_scoter_lib.file_vcs.manifest import Entry, Manifest, ManifestErr
from surf_scoter_lib.file_vcs.workspace import Action
from surf_scoter_lib.vcs_files import Kind

from ...log_capture import capture_log
from .helper import POSIX_MODES
from .test_ops import OpsCase

A = "a" * 64
B = "b" * 64


class PlanTest(unittest.TestCase):
    """What the plan does with each kind of difference."""

    def test_actions(self) -> None:
        """Adds, changes, deletions, and every refusal."""
        mine = Manifest({
            "same": Entry(Kind.FILE, A, 1), "edit": Entry(Kind.FILE, A, 1), "gone": Entry(Kind.FILE, A, 1),
            "mylink": Entry(Kind.SYMLINK, A, 1, "x"), "file": Entry(Kind.FILE, A, 1),
            "dir/x": Entry(Kind.FILE, A, 1), "README": Entry(Kind.FILE, A, 1),
            ".scoterignore": Entry(Kind.FILE, A, 1),
        })
        fetched = Manifest({
            "same": Entry(Kind.FILE, A, 1), "edit": Entry(Kind.EXECUTABLE, A, 1), "new": Entry(Kind.FILE, B, 1),
            "mylink": Entry(Kind.FILE, B, 1), "link": Entry(Kind.SYMLINK, B, 1, "/etc"),
            "file/below": Entry(Kind.FILE, B, 1), "dir": Entry(Kind.FILE, B, 1), "readme": Entry(Kind.FILE, B, 1),
            "file": Entry(Kind.FILE, A, 1), "dir/x": Entry(Kind.FILE, A, 1), "README": Entry(Kind.FILE, A, 1),
            ".scoterignore": Entry(Kind.FILE, B, 1),
        })
        exclusions = ignore.load([], ".scoterignore", None)
        plan = merge.plan_merge("clone", mine, fetched, exclusions, False)
        actions = {rel: p.action for rel, p in plan.paths.items()}
        self.assertEqual({
            "edit": Action.MODIFY, "new": Action.ADD, "gone": Action.KEPT, "mylink": Action.REFUSED,
            "link": Action.REFUSED, "file/below": Action.REFUSED, "dir": Action.REFUSED,
            "readme": Action.REFUSED, ".scoterignore": Action.REFUSED,
        }, actions)
        self.assertIn("only in case", plan.paths["readme"].reason or "")
        self.assertEqual(Action.DELETE, merge.plan_merge("c", mine, fetched, exclusions, True).paths["gone"].action)
        text = "\n".join(merge.plan_lines(plan))
        self.assertIn("modify   edit (executable)", text)
        self.assertIn("refused  link: a symlink", text)
        self.assertIn("already matches", merge.plan_lines(merge.plan_merge("c", mine, mine, exclusions, False))[0])

    def test_plan_json(self) -> None:
        """A plan survives JSON, and bad plans are refused."""
        plan = workspace.Plan("x", A, True, {"f": workspace.Planned(Action.ADD, None, None, B, Kind.FILE, None)})
        self.assertEqual(plan, workspace.Plan.from_json(plan.to_json(), "t"))
        good = plan.to_json()
        entry = good["paths"]["f"]  # type: ignore[index]
        for bad in (
            {}, {**good, "label": 1}, {**good, "paths": []}, {**good, "paths": {"../f": entry}},
            {**good, "paths": {"f": {**entry, "action": "x"}}}, {**good, "paths": {"f": {**entry, "current": "z"}}},
            {**good, "paths": {"f": {**entry, "kind": "submodule"}}}, {**good, "paths": {"f": {**entry, "reason": 1}}},
            {**good, "paths": {"f": {"action": "add"}}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ManifestErr):
                workspace.Plan.from_json(bad, "t")


class MergeTest(OpsCase):
    """The stages, end to end, from a fetched clone."""

    def setUp(self) -> None:
        super().setUp()
        self.write(self.project / "edit", "one\n")
        self.write(self.project / "gone", "bye")
        self.write(self.project / "keep", "keep")
        self.write(self.project / ".scoterignore", "local/\n")
        ops.clone(self.project, self.clone_dir, self.opts())
        self.write(self.clone_dir / "edit", "two\n")
        os.unlink(self.clone_dir / "gone")
        self.write(self.clone_dir / "sub" / "new.sh", "run", 0o4755)
        self.write(self.clone_dir / ".scoterignore", "")
        self.write(self.clone_dir / "local" / "x", "x")
        os.symlink("/etc", self.clone_dir / "etc")
        self.store_ = self.store()
        ops.fetch(self.clone_dir, self.store_, "clone", self.opts())

    def setup_merge(self, delete: bool = False) -> workspace.Plan:
        """Run the setup stage."""
        plan, ws = merge.setup(self.project, self.store_, "clone", self.opts(), delete)
        self.ws = ws
        return plan

    def test_two_way(self) -> None:
        """Setup, the default tool and commit bring the clone's changes in, and nothing else."""
        plan = self.setup_merge()
        self.assertEqual({".scoterignore": Action.REFUSED, "edit": Action.MODIFY, "etc": Action.REFUSED,
                          "gone": Action.KEPT, "sub/new.sh": Action.ADD}, {r: p.action for r, p in plan.paths.items()})
        report = merge.setup_report(self.ws)
        self.assertEqual(str(self.ws / "result"), report["result"])
        self.assertEqual(b"one\n", (self.ws / "result" / "edit").read_bytes())
        self.assertEqual(0, merge.two_way(self.ws))
        self.assertEqual(b"two\n", (self.ws / "result" / "edit").read_bytes())
        with capture_log():
            self.assertEqual(0, merge.commit(self.project, self.store_, "clone", self.opts()))
        self.assertEqual("two\n", (self.project / "edit").read_text())
        mode = os.stat(self.project / "sub" / "new.sh").st_mode
        self.assertEqual(0, mode & 0o7000)
        if POSIX_MODES:
            self.assertTrue(mode & stat.S_IXUSR)
        self.assertEqual("bye", (self.project / "gone").read_text())
        self.assertEqual("local/\n", (self.project / ".scoterignore").read_text())
        self.assertFalse((self.project / "etc").exists() or os.path.islink(self.project / "etc"))
        self.assertFalse((self.project / "local").exists())
        self.assertFalse(self.ws.exists())
        saved = list((self.state / "replaced").iterdir())
        self.assertEqual(b"one\n", (saved[0] / "edit").read_bytes())

    def test_delete(self) -> None:
        """A file only in your project is deleted only when asked."""
        self.setup_merge(delete=True)
        merge.two_way(self.ws)
        with capture_log():
            self.assertEqual(0, merge.commit(self.project, self.store_, "clone", self.opts()))
        self.assertFalse((self.project / "gone").exists())

    def test_setup_refusals(self) -> None:
        """One merge at a time, and only from a fetch."""
        self.setup_merge()
        with self.assertRaises(ops.FileVcsErr):
            merge.setup(self.project, self.store_, "clone", self.opts(), False)
        with self.assertRaises(ops.FileVcsErr):
            merge.setup(self.project, self.store_, "other", self.opts(), False)
        self.assertTrue(merge.remove(self.store_, "clone"))
        self.assertFalse(merge.remove(self.store_, "clone"))
        with self.assertRaises(ops.FileVcsErr):
            merge.commit(self.project, self.store_, "clone", self.opts())

    def test_untrusted_result(self) -> None:
        """A tool's symlinks and unplanned files in result/ are ignored; the path stays unmerged, and the workspace kept."""
        self.setup_merge()
        merge.two_way(self.ws)
        os.unlink(self.ws / "result" / "edit")
        os.symlink("/etc/passwd", self.ws / "result" / "edit")
        self.write(self.ws / "result" / "keep", "tool wrote this")
        with capture_log() as (_, err):
            self.assertEqual(1, merge.commit(self.project, self.store_, "clone", self.opts()))
        self.assertIn("a symlink", err.getvalue())
        self.assertIn("not a path the plan merges", err.getvalue())
        self.assertEqual("one\n", (self.project / "edit").read_text())
        self.assertEqual("keep", (self.project / "keep").read_text())

    def test_missing_modify_refused(self) -> None:
        """A changed file the tool removed from result/ isn't deleted; the workspace is kept."""
        self.setup_merge()
        os.unlink(self.ws / "result" / "edit")
        with capture_log() as (_, err):
            self.assertEqual(1, merge.commit(self.project, self.store_, "clone", self.opts()))
        self.assertIn("only a planned deletion", err.getvalue())
        self.assertTrue((self.project / "edit").exists())
        self.assertTrue(self.ws.exists())

    def test_changed_since_setup(self) -> None:
        """A file you changed after setup is refused, and the workspace kept."""
        self.setup_merge()
        merge.two_way(self.ws)
        self.write(self.project / "edit", "mine now\n")
        with capture_log() as (_, err):
            self.assertEqual(1, merge.commit(self.project, self.store_, "clone", self.opts()))
        self.assertIn("changed in your project", err.getvalue())
        self.assertEqual("mine now\n", (self.project / "edit").read_text())
        self.assertTrue(self.ws.exists())

    def test_dry_run(self) -> None:
        """A dry run writes nothing, and keeps the workspace."""
        self.setup_merge()
        merge.two_way(self.ws)
        with capture_log() as (_, err):
            self.assertEqual(0, merge.commit(self.project, self.store_, "clone", self.opts(), dry_run=True))
        self.assertIn("would write", err.getvalue())
        self.assertEqual("one\n", (self.project / "edit").read_text())
        self.assertTrue(self.ws.exists())

    def test_interactive(self) -> None:
        """Take, keep, diff and quit; and no terminal, no questions."""
        self.setup_merge()
        with capture_log() as (_, err):
            self.assertEqual(2, merge.interactive(self.ws, is_tty=lambda: False))
        self.assertIn("terminal", err.getvalue())
        answers = iter(["d", "t", ""])
        with capture_log() as (out, _):
            self.assertEqual(0, merge.interactive(self.ws, ask=lambda _: next(answers), is_tty=lambda: True))
        self.assertIn("+two", out.getvalue())
        self.assertEqual(b"two\n", (self.ws / "result" / "edit").read_bytes())
        self.assertFalse((self.ws / "result" / "sub" / "new.sh").exists())
        with capture_log():
            self.assertEqual(1, merge.interactive(self.ws, ask=lambda _: "q", is_tty=lambda: True))


class DiffTextTest(unittest.TestCase):
    """Escaped diffs."""

    def test_shown(self) -> None:
        """Only printable ASCII and tabs show as they are."""
        self.assertEqual("a\tb\\x1b\\x7f\\u202e\\U0001f600", difftext.shown("a\tb\x1b\x7f\u202e\U0001f600"))

    def test_kinds(self) -> None:
        """Binary files and executable-bit changes are named, not shown."""
        binary = difftext.diff("f", b"\0", Kind.FILE, b"x", Kind.FILE, "a", "b")
        self.assertEqual("Binary files differ", binary[-1])
        mode = difftext.diff("f", b"x", Kind.FILE, b"x", Kind.EXECUTABLE, "a", "b")
        self.assertEqual("Only the executable bit differs", mode[-1])
        self.assertIn("(executable)", mode[1])
        added = difftext.diff("f", None, None, b"x\n", Kind.FILE, "a", "b")
        self.assertEqual("--- /dev/null", added[0])
        self.assertEqual("Binary files differ", difftext.diff("f", b"\xff", Kind.FILE, None, None, "a", "b")[-1])


if __name__ == "__main__":
    unittest.main()
