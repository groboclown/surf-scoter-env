#SPDX:MIT
"""`build-scripts/update-version.py`, run on a copy of the repository's versioned files."""
import importlib.util
import io
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPT = REPO / "build-scripts" / "update-version.py"

_spec = importlib.util.spec_from_file_location("update_version", SCRIPT)
update_version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update_version)


class UpdateVersionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        paths = [update_version.VERSION_FILE, *update_version.LOCKS]
        paths += [path for path, _ in update_version.MANIFESTS]
        for path in paths:
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / path, self.root / path)
        self.original = (REPO / update_version.VERSION_FILE).read_text(encoding="utf-8").strip()

    def tearDown(self):
        self._tmp.cleanup()

    def run_script(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = update_version.run(self.root, list(argv), out, err)
        return code, out.getvalue(), err.getvalue()

    def read(self, path):
        return (self.root / path).read_text(encoding="utf-8")

    def test_repository_agrees(self):
        code, _, err = self.run_script("--check")
        self.assertEqual(code, 0, err)

    def test_bump_updates_every_copy(self):
        lock = "rust/host/Cargo.lock"
        before = self.read(lock)

        code, out, err = self.run_script("98.76.54-dev")
        self.assertEqual(code, 0, err)

        self.assertEqual(self.read(update_version.VERSION_FILE), "98.76.54-dev")
        for path, _ in update_version.MANIFESTS:
            self.assertIn('version = "98.76.54-dev"', self.read(path), path)
            self.assertIn(path, out)
        for path in update_version.LOCKS:
            self.assertIn('version = "98.76.54-dev"', self.read(path), path)
        # Only the local packages' lines change in a lock file.
        changed = [
            (a, b)
            for a, b in zip(before.splitlines(), self.read(lock).splitlines(), strict=True)
            if a != b
        ]
        self.assertEqual(len(changed), 4)
        for a, b in changed:
            self.assertEqual(a, f'version = "{self.original}"')
            self.assertEqual(b, 'version = "98.76.54-dev"')

        code, _, err = self.run_script("--check")
        self.assertEqual(code, 0, err)

    def test_dry_run_writes_nothing(self):
        code, out, _ = self.run_script("98.76.54", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("dry run", out)
        self.assertEqual(self.read(update_version.VERSION_FILE).strip(), self.original)
        self.assertNotIn("98.76.54", self.read("py/pyproject.toml"))

    def test_check_finds_a_stray_copy(self):
        path = "rust/container/comm/Cargo.toml"
        text = self.read(path).replace(f'version = "{self.original}"', 'version = "0.0.1"')
        (self.root / path).write_text(text, encoding="utf-8")

        code, _, err = self.run_script("--check")
        self.assertEqual(code, 1)
        self.assertIn(path, err)

        # Updating from version.txt repairs it.
        self.assertEqual(self.run_script()[0], 0)
        self.assertEqual(self.run_script("--check")[0], 0)

    def test_rejects_a_bad_version(self):
        for bad in ("1.2", "v1.2.3", "1.2.3 ", "1.2.3-", "x.y.z"):
            code, _, err = self.run_script(bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("isn't a version", err)
        self.assertEqual(self.read(update_version.VERSION_FILE).strip(), self.original)

    def test_missing_table_fails_and_writes_nothing(self):
        path = "py/pyproject.toml"
        (self.root / path).write_text(self.read(path).replace("[project]", "[projekt]"), encoding="utf-8")

        code, _, err = self.run_script("98.76.54")
        self.assertEqual(code, 2)
        self.assertIn("no [project] table", err)
        self.assertEqual(self.read(update_version.VERSION_FILE).strip(), self.original)
        self.assertNotIn("98.76.54", self.read("rust/host/Cargo.toml"))

    def test_manifest_keeps_comments_and_other_versions(self):
        text = (
            "# A comment.\n"
            "[workspace.package]\n"
            'version = "1.0.0"  # trailing\n'
            "[workspace.dependencies]\n"
            'serde = { version = "1" }\n'
        )
        update = update_version.update_manifest("x.toml", text, "workspace.package", "2.0.0")
        self.assertEqual(update.text, text.replace('"1.0.0"', '"2.0.0"'))


if __name__ == "__main__":
    unittest.main()
