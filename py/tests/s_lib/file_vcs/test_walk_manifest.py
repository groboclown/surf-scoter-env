#SPDX:MIT
"""Test walking a tree as data, manifests, and the private store."""
import json
import os
import stat
import unittest
from pathlib import Path

from surf_scoter_lib import fileutil
from surf_scoter_lib.file_vcs import fsdir, ignore, manifest, walk
from surf_scoter_lib.vcs_files import Kind

from .helper import POSIX_MODES, TmpCase

SHA_X = "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"


class WalkTest(TmpCase):
    """What a walk gives, and what it skips."""

    def _walk(self, exclusions: ignore.Exclusions | None = None, limits: walk.Limits | None = None):
        record = walk.Walk()
        with fsdir.open_root(self.tmp / "tree") as top:
            items = {i.rel: i for i in walk.walk(top, exclusions, limits or walk.Limits(), record)}
        return items, record

    def test_kinds_and_skips(self) -> None:
        """Files, executables and symlinks come back; specials, odd names and big files don't."""
        tree = self.tmp / "tree"
        self.write(tree / "a.txt", "a")
        self.write(tree / "run.sh", "#!/bin/sh", 0o755)
        self.write(tree / "sub" / "suid", "s", 0o4755)
        self.write(tree / "big", "x" * 100)
        # Windows refuses the first name, and makes an alternate data stream of the second.
        odd = [] if fileutil.is_windows() else ["odd\x1bname", "colon:name"]
        for name in odd:
            self.write(tree / name, "x")
        os.symlink("/etc/passwd", tree / "link")
        has_pipe = hasattr(os, "mkfifo")
        if has_pipe:
            os.mkfifo(tree / "pipe")
        self.write(tree / ".env", "SECRET=1")
        items, record = self._walk(ignore.load([".env"], "", None), walk.Limits(max_file_bytes=50))
        self.assertEqual(Kind.FILE, items["a.txt"].kind)
        self.assertEqual(Kind.EXECUTABLE if POSIX_MODES else Kind.FILE, items["run.sh"].kind)
        self.assertEqual(POSIX_MODES, items["sub/suid"].special_bits)
        self.assertEqual(Kind.SYMLINK, items["link"].kind)
        self.assertEqual(b"/etc/passwd", items["link"].data)
        self.assertEqual({"a.txt", "run.sh", "sub/suid", "link"}, set(items))
        if has_pipe:
            self.assertIn("special file", record.skipped["pipe"])
        self.assertIn("larger", record.skipped["big"])
        for name in odd:
            self.assertIn("unusual name", record.skipped[name])
        self.assertIn("left out", record.skipped[".env"])

    def test_limits(self) -> None:
        """Too many files, or too much in all, stops the walk."""
        for i in range(3):
            self.write(self.tmp / "tree" / f"f{i}", "12345")
        for limits in (walk.Limits(max_files=2), walk.Limits(max_total_bytes=12)):
            with self.subTest(limits=limits), self.assertRaises(walk.WalkErr):
                self._walk(None, limits)

    def test_excluded_directory_not_entered(self) -> None:
        """An excluded directory is skipped whole."""
        self.write(self.tmp / "tree" / ".git" / "config", "x")
        items, record = self._walk(ignore.load([".git"], "", None))
        self.assertEqual({}, items)
        self.assertEqual([".git"], list(record.skipped))


class PathWalkTest(WalkTest):
    """The same, by path."""

    FORCE_PATHS = True


class ManifestTest(TmpCase):
    """Manifests and their JSON."""

    def test_round_trip(self) -> None:
        """A manifest survives JSON, and its id is its content's."""
        found = manifest.Manifest({
            "a": manifest.Entry(Kind.FILE, SHA_X, 1),
            "l": manifest.Entry(Kind.SYMLINK, SHA_X, 1, "a"),
        })
        again = manifest.Manifest.from_json(json.loads(json.dumps(found.to_json())), "test")
        self.assertEqual(found, again)
        self.assertEqual(found.id, again.id)
        self.assertEqual(64, len(found.id))

    def test_refused(self) -> None:
        """Bad manifests are refused."""
        good = {"kind": "file", "sha256": SHA_X, "size": 1}
        bad = [
            {}, {"$schema": "x", "files": {}}, {"$schema": manifest.SCHEMA, "files": []},
            {"$schema": manifest.SCHEMA, "files": {"../x": good}},
            {"$schema": manifest.SCHEMA, "files": {"a": {**good, "kind": "submodule"}}},
            {"$schema": manifest.SCHEMA, "files": {"a": {**good, "sha256": "abc"}}},
            {"$schema": manifest.SCHEMA, "files": {"a": {**good, "size": -1}}},
            {"$schema": manifest.SCHEMA, "files": {"a": {**good, "size": True}}},
            {"$schema": manifest.SCHEMA, "files": {"a": {**good, "target": "x"}}},
            {"$schema": manifest.SCHEMA, "files": {"a": {**good, "kind": "symlink"}}},
            {"$schema": manifest.SCHEMA, "files": {"a": {"kind": "file"}}},
        ]
        for data in bad:
            with self.subTest(data=data), self.assertRaises(manifest.ManifestErr):
                manifest.Manifest.from_json(data, "test")

    def test_scan(self) -> None:
        """A scan hashes without keeping contents."""
        self.write(self.tmp / "p" / "x", "x")
        found = manifest.scan(self.tmp / "p", None, walk.Limits(), walk.Walk())
        self.assertEqual(SHA_X, found.files["x"].sha256)


class StoreTest(TmpCase):
    """The private store."""

    def setUp(self) -> None:
        super().setUp()
        self.store = manifest.Store(self.tmp / "state")

    def test_private(self) -> None:
        """The store and its directories are the user's alone."""
        if POSIX_MODES:
            for path in (self.tmp / "state", self.tmp / "state" / "blobs"):
                self.assertEqual(0o700, stat.S_IMODE(os.stat(path).st_mode))
        with self.assertRaises(manifest.ManifestErr):
            manifest.Store(Path("relative"))

    def test_blobs(self) -> None:
        """A blob comes back only as it went in."""
        sha = self.store.put(b"x")
        self.assertEqual(SHA_X, sha)
        self.assertEqual(sha, self.store.put(b"x"))
        entry = manifest.Entry(Kind.FILE, sha, 1)
        self.assertEqual(b"x", self.store.get(entry))
        path = self.tmp / "state" / "blobs" / sha
        os.chmod(path, 0o600)
        path.write_bytes(b"y")
        with self.assertRaises(manifest.ManifestErr):
            self.store.get(entry)
        with self.assertRaises(manifest.ManifestErr):
            self.store.get(manifest.Entry(Kind.FILE, "0" * 64, 1))

    def test_fetched_and_gc(self) -> None:
        """A label's manifest is kept, replaced, and only its blobs survive collection."""
        self.assertIsNone(self.store.load_fetched("feature/x"))
        keep, drop = self.store.put(b"keep"), self.store.put(b"drop")
        found = manifest.Manifest({"k": manifest.Entry(Kind.FILE, keep, 4)})
        self.store.save_fetched("feature/x", found)
        self.assertEqual(found, self.store.load_fetched("feature/x"))
        self.assertTrue(str(self.store.fetched_path("feature/x")).endswith("feature%x.json"))
        self.assertEqual(1, self.store.gc())
        self.assertTrue((self.tmp / "state" / "blobs" / keep).exists())
        self.assertFalse((self.tmp / "state" / "blobs" / drop).exists())
        self.store.fetched_path("bad").write_text("{not json")
        with self.assertRaises(manifest.ManifestErr):
            self.store.load_fetched("bad")

    def test_labels(self) -> None:
        """A label that can't be one file name is refused."""
        for label in ("", "a%b", ".x", "a\\b", "a\0b"):
            with self.subTest(label=label), self.assertRaises(manifest.ManifestErr):
                manifest.label_file_name(label)
        self.assertEqual(self.tmp / "state" / "merge" / "a%b", self.store.workspace("a/b"))
        with self.store.locked():
            pass


if __name__ == "__main__":
    unittest.main()
