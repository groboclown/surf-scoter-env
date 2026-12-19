#SPDX:MIT
"""Test the file VCS's clone, fetch, change report and diff."""
import os
import unittest

from surf_scoter_lib.file_vcs import manifest, ops, walk
from surf_scoter_lib.vcs_files import CHANGES_SCHEMA

from ...log_capture import capture_log
from .helper import POSIX_MODES, TmpCase

DENYLIST = [".git", ".env*", "*.pem"]


class OpsCase(TmpCase):
    """A project, a clone and a store."""

    def setUp(self) -> None:
        super().setUp()
        self.project = self.tmp / "project"
        self.clone_dir = self.tmp / "clone"
        self.state = self.tmp / "state"
        self.project.mkdir()

    def opts(self, limits: walk.Limits | None = None) -> ops.Options:
        """The options for the project, as the script builds them."""
        return ops.options(
            self.project, DENYLIST, ".scoterignore", limits or walk.Limits(), [self.clone_dir, self.state],
        )

    def store(self) -> manifest.Store:
        """The private store."""
        return manifest.Store(self.state)


class CloneTest(OpsCase):
    """Making the clone."""

    def test_copies_only_what_it_should(self) -> None:
        """Secrets, ignored files and links out of the project stay behind; the rest is copied, not linked."""
        self.write(self.project / "src" / "main.c", "int main;")
        self.write(self.project / "run.sh", "#!/bin/sh", 0o4755)
        self.write(self.project / ".env", "SECRET=1")
        self.write(self.project / "key.pem", "KEY")
        self.write(self.project / ".git" / "config", "[core]")
        self.write(self.project / ".scoterignore", "local/\n")
        self.write(self.project / "local" / "notes", "mine")
        os.symlink("src/main.c", self.project / "inside")
        os.symlink("../../etc/passwd", self.project / "src" / "out")
        os.symlink("/etc/passwd", self.project / "abs")
        record = ops.clone(self.project, self.clone_dir, self.opts())
        found = sorted(
            os.path.relpath(os.path.join(d, n), self.clone_dir).replace(os.sep, "/")
            for d, dirs, names in os.walk(self.clone_dir) for n in names + [x for x in dirs if os.path.islink(os.path.join(d, x))]
        )
        self.assertEqual([".scoterignore", "inside", "run.sh", "src/main.c"], found)
        self.assertEqual("src/main.c", os.readlink(self.clone_dir / "inside"))
        if POSIX_MODES:
            self.assertEqual(0o755, os.stat(self.clone_dir / "run.sh").st_mode & 0o7777)
        self.assertEqual(1, os.stat(self.clone_dir / "src" / "main.c").st_nlink)
        self.assertIn("leads out", record.skipped["src/out"])
        self.assertIn("leads out", record.skipped["abs"])

    def test_clone_inside_project(self) -> None:
        """A clone kept inside the project isn't copied into itself."""
        self.clone_dir = self.project / "state" / "clone"
        self.clone_dir.parent.mkdir()
        self.write(self.project / "a", "a")
        ops.clone(self.project, self.clone_dir, self.opts())
        # Only files are copied: `state` holds nothing but the clone.
        self.assertEqual(["a"], sorted(os.listdir(self.clone_dir)))

    def test_refusals(self) -> None:
        """An existing clone is refused, and a failed one is removed."""
        self.clone_dir.mkdir()
        with self.assertRaises(ops.FileVcsErr):
            ops.clone(self.project, self.clone_dir, self.opts())
        self.clone_dir.rmdir()
        for i in range(3):
            self.write(self.project / f"f{i}", "x")
        with self.assertRaises(walk.WalkErr):
            ops.clone(self.project, self.clone_dir, self.opts(walk.Limits(max_files=2)))
        self.assertFalse(self.clone_dir.exists())

    def test_ignore_file_must_be_plain(self) -> None:
        """The ignore file must be a regular UTF-8 file; its problems are warned about."""
        self.assertIsNone(ops.read_ignore_file(self.project, ""))
        self.write(self.project / ".scoterignore", b"\xff")
        with self.assertRaises(ops.FileVcsErr):
            self.opts()
        os.unlink(self.project / ".scoterignore")
        os.symlink("/etc/passwd", self.project / ".scoterignore")
        with self.assertRaises(ops.FileVcsErr):
            self.opts()
        os.unlink(self.project / ".scoterignore")
        self.write(self.project / ".scoterignore", "!keep\n")
        with capture_log() as (_, err):
            self.opts()
        self.assertIn("isn't supported", err.getvalue())

    def test_link_stays_inside(self) -> None:
        """Only relative links that stay in the tree."""
        self.assertTrue(ops.link_stays_inside("a/b", "../c"))
        for rel, target in (("a", "../b"), ("a/b", "../../c"), ("a", "/x"), ("a", ""), ("a", "c:x"), ("a", "..")):
            with self.subTest(rel=rel, target=target):
                self.assertFalse(ops.link_stays_inside(rel, target))


class FetchTest(OpsCase):
    """Fetching, the change report and the diff."""

    def setUp(self) -> None:
        super().setUp()
        self.write(self.project / "same", "same")
        self.write(self.project / "edit", "one\ntwo\n")
        self.write(self.project / "gone", "bye")
        self.write(self.project / ".env", "MINE=1")
        ops.clone(self.project, self.clone_dir, self.opts())
        os.chmod(self.clone_dir / "edit", 0o644)
        self.write(self.clone_dir / "edit", "one\n2\x1b[31m\n")
        os.unlink(self.clone_dir / "gone")
        self.write(self.clone_dir / "new", "new", 0o2755)
        self.write(self.clone_dir / ".env", "THEIRS=1")
        self.write(self.tmp / "secret", "TOP SECRET")
        os.symlink(self.tmp / "secret", self.clone_dir / "link")
        self.has_pipe = hasattr(os, "mkfifo")
        if self.has_pipe:
            os.mkfifo(self.clone_dir / "pipe")

    def test_fetch(self) -> None:
        """The clone's files go into the store as data; a symlink's target is never read."""
        store = self.store()
        found, record, special = ops.fetch(self.clone_dir, store, "clone", self.opts())
        self.assertEqual({"edit", "link", "new", "same"}, set(found.files))
        self.assertEqual(["new"] if POSIX_MODES else [], special)
        if self.has_pipe:
            self.assertIn("pipe", record.skipped)
        self.assertEqual(found, store.load_fetched("clone"))
        for name in os.listdir(self.state / "blobs"):
            self.assertNotIn(b"TOP SECRET", (self.state / "blobs" / name).read_bytes())
        with capture_log() as (_, err):
            ops.report_skipped(record, "the clone")
        if self.has_pipe:
            self.assertIn("pipe", err.getvalue())
        self.assertNotIn(".env", err.getvalue())

    def test_changed_files(self) -> None:
        """Added, modified and deleted, from your project to the snapshot; excluded paths not at all."""
        store = self.store()
        ops.fetch(self.clone_dir, store, "clone", self.opts())
        report = ops.changed_files(self.project, store, "clone", self.opts())
        self.assertEqual(CHANGES_SCHEMA, report["$schema"])
        self.assertEqual({
            "edit": {"change": "modified", "kind": "file", "was": "file"},
            "gone": {"change": "deleted", "kind": None, "was": "file"},
            "link": {"change": "added", "kind": "symlink", "was": None},
            "new": {"change": "added", "kind": "executable" if POSIX_MODES else "file", "was": None},
        }, report["files"])
        self.assertEqual(64, len(str(report["base"])))

    def test_show(self) -> None:
        """The diffs are escaped, and a symlink shows its target, never its target's contents."""
        store = self.store()
        ops.fetch(self.clone_dir, store, "clone", self.opts())
        text = "\n".join(ops.show(self.project, store, "clone", self.opts()))
        self.assertIn("+2\\x1b[31m", text)
        self.assertNotIn("\x1b", text)
        # The target as the platform keeps it (Windows writes an absolute one as `\\?\C:\...`).
        self.assertIn(f"symlink -> {os.readlink(self.clone_dir / 'link')}", text)
        self.assertNotIn("TOP SECRET", text)
        self.assertIn("--- yours/gone", text)

    def test_nothing_fetched(self) -> None:
        """Without a fetch, there's nothing to report."""
        with self.assertRaises(ops.FileVcsErr):
            ops.changed_files(self.project, self.store(), "other", self.opts())


if __name__ == "__main__":
    unittest.main()
