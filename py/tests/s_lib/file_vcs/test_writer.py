#SPDX:MIT
"""Test the only code that writes your project."""
import hashlib
import os
import stat
import unittest

from surf_scoter_lib.file_vcs import ignore, writer

from .helper import POSIX_MODES, TmpCase


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class WriterTest(TmpCase):
    """Writes, deletes and refusals."""

    def setUp(self) -> None:
        super().setUp()
        self.project = self.tmp / "project"
        self.project.mkdir()
        self.replaced = self.tmp / "replaced"
        self.writer = writer.ProjectWriter(
            self.project, ignore.load([".env*"], ".scoterignore", None), self.replaced,
        )

    def test_new_file(self) -> None:
        """A new file, in new directories, gets the usual mode."""
        self.writer.write("a/b/new.sh", b"run", True, None)
        path = self.project / "a" / "b" / "new.sh"
        self.assertEqual(b"run", path.read_bytes())
        if POSIX_MODES:
            self.assertTrue(os.stat(path).st_mode & stat.S_IXUSR)
        self.assertEqual([], self.writer.saved)

    def test_replace_keeps_mode_and_old_copy(self) -> None:
        """A replaced file keeps its own read and write bits, never special ones, and is saved first."""
        path = self.write(self.project / "f", "old", 0o4640)
        self.writer.write("f", b"new", True, _sha(b"old"))
        self.assertEqual(b"new", path.read_bytes())
        if POSIX_MODES:
            self.assertEqual(0o750, stat.S_IMODE(os.stat(path).st_mode))
        self.assertEqual(b"old", (self.replaced / "f").read_bytes())
        self.assertEqual(["f"], self.writer.saved)
        self.assertEqual([], [n for n in os.listdir(self.project) if n.startswith(writer.TEMP_PREFIX)])

    def test_changed_since_setup(self) -> None:
        """A file that isn't what the plan saw is left alone."""
        self.write(self.project / "f", "yours")
        with self.assertRaises(writer.WriteErr):
            self.writer.write("f", b"new", False, _sha(b"old"))
        with self.assertRaises(writer.WriteErr):
            self.writer.write("f", b"new", False, None)
        with self.assertRaises(writer.WriteErr):
            self.writer.delete("f", _sha(b"old"))
        self.assertEqual("yours", (self.project / "f").read_text())

    def test_symlink_then_directory(self) -> None:
        """A symlinked directory in the project is never written through (FILE-3)."""
        outside = self.tmp / "outside"
        outside.mkdir()
        os.symlink(outside, self.project / "sub")
        with self.assertRaises(writer.WriteErr):
            self.writer.write("sub/evil", b"x", False, None)
        self.assertEqual([], os.listdir(outside))

    def test_not_a_regular_file(self) -> None:
        """A symlink or a directory in the target's place is refused."""
        self.write(self.tmp / "secret", "secret")
        os.symlink(self.tmp / "secret", self.project / "link")
        (self.project / "dir").mkdir()
        for rel in ("link", "dir"):
            with self.subTest(rel=rel), self.assertRaises(writer.WriteErr):
                self.writer.write(rel, b"x", False, None)
            with self.subTest(rel=rel), self.assertRaises(writer.WriteErr):
                self.writer.delete(rel, _sha(b"x"))
        self.assertEqual("secret", (self.tmp / "secret").read_text())

    def test_protected(self) -> None:
        """The ignore file, VCS directories and excluded paths are never written."""
        for rel in (".scoterignore", ".git/hooks/pre-commit", "a/.env"):
            with self.subTest(rel=rel), self.assertRaises(writer.WriteErr):
                self.writer.write(rel, b"x", False, None)
        self.assertEqual([], os.listdir(self.project))

    def test_delete(self) -> None:
        """A deletion saves the file first."""
        self.write(self.project / "d" / "gone", "bye")
        self.writer.delete("d/gone", _sha(b"bye"))
        self.assertFalse((self.project / "d" / "gone").exists())
        self.assertEqual(b"bye", (self.replaced / "d" / "gone").read_bytes())

    def test_current(self) -> None:
        """What's there now, if anything."""
        self.assertIsNone(self.writer.current("missing/deeper"))
        self.write(self.project / "f", "x", 0o755)
        sha, mode = self.writer.current("f") or ("", 0)
        self.assertEqual(_sha(b"x"), sha)
        if POSIX_MODES:
            self.assertTrue(mode & stat.S_IXUSR)
        self.write(self.project / "file", "x")
        with self.assertRaises(writer.WriteErr):
            self.writer.current("file/below")


class PathWriterTest(WriterTest):
    """The same, by path."""

    FORCE_PATHS = True


if __name__ == "__main__":
    unittest.main()
