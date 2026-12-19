#SPDX:MIT
"""Test the directory handle that never follows a symlink."""
import os
import unittest

from surf_scoter_lib.file_vcs import fsdir

from .helper import POSIX_MODES, TmpCase


class FsDirTest(TmpCase):
    """Through directory file descriptors (where the platform has them)."""

    def test_open_root_refuses(self) -> None:
        """A symlink, or a file, isn't a root."""
        (self.tmp / "real").mkdir()
        os.symlink(self.tmp / "real", self.tmp / "link")
        self.write(self.tmp / "file")
        for name in ("link", "file"):
            with self.subTest(name=name), self.assertRaises(fsdir.FsDirErr):
                fsdir.open_root(self.tmp / name)

    def test_read_and_names(self) -> None:
        """Entries are listed sorted, and a file read with its status."""
        self.write(self.tmp / "b", "bee")
        self.write(self.tmp / "a", "ay")
        with fsdir.open_root(self.tmp) as top:
            self.assertEqual(["a", "b"], top.names())
            data, st = top.read("b", 10)
            self.assertEqual(b"bee", data)
            self.assertEqual(3, st.st_size)
            with self.assertRaises(fsdir.FsDirErr):
                top.read("b", 2)
            self.assertIsNone(top.lstat("missing"))

    def test_refuses_links_and_specials(self) -> None:
        """Neither a symlink nor a named pipe is read, and a symlink isn't a directory."""
        self.write(self.tmp / "secret", "secret")
        (self.tmp / "dir").mkdir()
        os.symlink(self.tmp / "secret", self.tmp / "file-link")
        os.symlink(self.tmp / "dir", self.tmp / "dir-link")
        unreadable = ["file-link", "dir"]
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.tmp / "pipe")
            unreadable.append("pipe")
        with fsdir.open_root(self.tmp) as top:
            for name in unreadable:
                with self.subTest(name=name), self.assertRaises(fsdir.FsDirErr):
                    top.read(name, 100)
            for name in ("dir-link", "secret"):
                with self.subTest(name=name), self.assertRaises(fsdir.FsDirErr):
                    top.open_dir(name)
            # The target as the platform keeps it (Windows writes an absolute one as `\\?\C:\...`).
            self.assertEqual(os.readlink(self.tmp / "file-link"), top.readlink("file-link"))

    def test_bad_names(self) -> None:
        """A name is one entry, never a path."""
        with fsdir.open_root(self.tmp) as top:
            for name in ("", ".", "..", "a/b", "a\\b", "a\0b"):
                with self.subTest(name=name), self.assertRaises(fsdir.FsDirErr):
                    top.lstat(name)

    def test_swapped_directory(self) -> None:
        """A directory swapped for a symlink after it's opened is never followed."""
        self.write(self.tmp / "tree" / "a" / "f", "inside")
        self.write(self.tmp / "outside" / "f", "outside")
        with fsdir.open_root(self.tmp / "tree") as top, top.open_dir("a") as held:
            os.rename(self.tmp / "tree" / "a", self.tmp / "tree" / "a2")
            os.symlink(self.tmp / "outside", self.tmp / "tree" / "a")
            if self.FORCE_PATHS or not fsdir.HAS_DIR_FD:
                with self.assertRaises(fsdir.FsDirErr):
                    held.read("f", 100)
            else:
                self.assertEqual(b"inside", held.read("f", 100)[0])
            with self.assertRaises(fsdir.FsDirErr):
                top.open_dir("a")

    def test_writing(self) -> None:
        """Create, rename, symlink, unlink and remove, all within the directory."""
        with fsdir.open_root(self.tmp) as top:
            top.create("new", b"data", 0o640, exact=True)
            if POSIX_MODES:
                self.assertEqual(0o640, os.stat(self.tmp / "new").st_mode & 0o777)
            with self.assertRaises(FileExistsError):
                top.create("new", b"again", 0o644)
            top.replace("new", "moved")
            top.symlink("moved", "link")
            self.assertEqual("moved", os.readlink(self.tmp / "link"))
            top.unlink("link")
            parent, name = fsdir.open_parent(top, "x/y/z", create=True)
            with parent:
                self.assertEqual("z", name)
                parent.create(name, b"deep", 0o644)
            self.assertEqual(b"deep", (self.tmp / "x" / "y" / "z").read_bytes())
            fsdir.remove_tree(top, "x")
            fsdir.remove_tree(top, "missing")
            self.assertFalse((self.tmp / "x").exists())

    def test_open_parent_refuses_symlinks(self) -> None:
        """A symlink on the way is refused, even with `create`."""
        (self.tmp / "outside").mkdir()
        (self.tmp / "tree").mkdir()
        os.symlink(self.tmp / "outside", self.tmp / "tree" / "sub")
        with fsdir.open_root(self.tmp / "tree") as top, self.assertRaises(fsdir.FsDirErr):
            fsdir.open_parent(top, "sub/evil", create=True)
        self.assertEqual([], os.listdir(self.tmp / "outside"))

    def test_remove_tree_keeps_link_targets(self) -> None:
        """Removing a tree removes a symlink in it, never what it points at."""
        self.write(self.tmp / "keep" / "f", "keep")
        self.write(self.tmp / "tree" / "f")
        os.symlink(self.tmp / "keep", self.tmp / "tree" / "link")
        with fsdir.open_root(self.tmp) as top:
            fsdir.remove_tree(top, "tree")
        self.assertFalse((self.tmp / "tree").exists())
        self.assertEqual("keep", (self.tmp / "keep" / "f").read_text())

    def test_path_dir_changed(self) -> None:
        """By path, a directory replaced since it was opened is refused."""
        fsdir.FORCE_PATHS[0] = True
        (self.tmp / "d").mkdir()
        with fsdir.open_root(self.tmp / "d") as held:
            # Moved aside, not removed: `old` keeps its inode, so the new `d`
            # can't be given the same one (as Linux would after an rmdir).
            os.rename(self.tmp / "d", self.tmp / "old")
            with self.assertRaises(fsdir.FsDirErr):
                held.names()
            (self.tmp / "d").mkdir()
            with self.assertRaises(fsdir.FsDirErr):
                held.names()


class FsDirPathTest(FsDirTest):
    """By path, as on a platform without directory file descriptors."""

    FORCE_PATHS = True


if __name__ == "__main__":
    unittest.main()
