#SPDX:MIT
"""Test the settings_file module: the settings file as text, and what the generator read of it."""
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, ClassVar

from surf_scoter_lib import fileutil, settings_file
from surf_scoter_lib.err import ConfigErr
from surf_scoter_lib.user_config import UserConfig


class SettingsFileTest(unittest.TestCase):
    """Reading and writing it, never parsing it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_round_trip(self) -> None:
        self.assertIsNone(settings_file.read(self.dir / settings_file.FILE_NAME))
        text = "# mine, comments and all\ncpus: 2\n"
        path = settings_file.write(self.dir, text)
        self.assertEqual(path, self.dir / settings_file.FILE_NAME)
        self.assertEqual(settings_file.read(path), text)
        if not fileutil.is_windows():
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(settings_file.generator_args(path), ["--settings-file", str(path)])
        self.assertEqual(settings_file.generator_args(self.dir / "none.yaml"), [])

    def test_digest(self) -> None:
        self.assertEqual(settings_file.digest(None), settings_file.digest(None))
        self.assertNotEqual(settings_file.digest(""), settings_file.digest(None))
        self.assertNotEqual(settings_file.digest("cpus: 2\n"), settings_file.digest("cpus: 3\n"))

    def test_refused(self) -> None:
        big = self.dir / "big.yaml"
        big.write_bytes(b"#" * (settings_file.MAX_FILE_BYTES + 1))
        with self.assertRaisesRegex(ConfigErr, "larger than"):
            settings_file.read(big)
        with self.assertRaisesRegex(ConfigErr, "larger than"):
            settings_file.write(self.dir, "#" * (settings_file.MAX_FILE_BYTES + 1))
        binary = self.dir / "binary.yaml"
        binary.write_bytes(b"\xff\xfe")
        with self.assertRaisesRegex(ConfigErr, "UTF-8"):
            settings_file.read(binary)

    @unittest.skipIf(fileutil.is_windows(), "symlinks")
    def test_no_symlink(self) -> None:
        target = self.dir / "elsewhere.yaml"
        target.write_text("cpus: 2\n", encoding="utf-8")
        link = self.dir / settings_file.FILE_NAME
        link.symlink_to(target)
        with self.assertRaisesRegex(ConfigErr, "symlink"):
            settings_file.read(link)

    def test_contents(self) -> None:
        self.assertEqual(settings_file.contents(UserConfig({})), {})
        self.assertIsNone(settings_file.file_of(UserConfig({})))
        config = UserConfig({"settings-file": {"file": "/s/settings.yaml", "contents": {"cpus": 2}}})
        self.assertEqual(settings_file.contents(config), {"cpus": 2})
        self.assertEqual(settings_file.file_of(config), "/s/settings.yaml")

    def test_starter_is_comments(self) -> None:
        """The starter `scoter unlock` writes sets nothing."""
        self.assertTrue(all(not line or line.startswith("#") for line in settings_file.STARTER.splitlines()))


if __name__ == "__main__":
    unittest.main()


class SuggestedBlockTest(unittest.TestCase):
    """The project's suggestions, below the marker line, as the tools write and read them."""

    SUGGESTED: ClassVar[dict[str, Any]] = {
        "cpus": 4, "environment": {"A": 'x$y "q" é'}, "tmpfs": [{"path": "/s", "size": "1g"}],
        "features": {"gpu": None, "fpga": "fpga-x"},
    }

    def test_written_and_read(self) -> None:
        own = "# mine\ncpus: 8"
        text = settings_file.with_suggested(own, self.SUGGESTED)
        assert text is not None  # nosec: B101
        mine, block = settings_file.split(text)
        self.assertEqual(mine, "# mine\ncpus: 8\n\n")
        assert block is not None  # nosec: B101
        self.assertTrue(block.startswith(settings_file.MARKER + "\n"))
        self.assertTrue(text.isascii())
        self.assertEqual(settings_file.suggested_in(text), self.SUGGESTED)
        # Written again, it's the same; without suggestions, only yours is left.
        self.assertEqual(settings_file.with_suggested(text, self.SUGGESTED), text)
        self.assertEqual(settings_file.with_suggested(text, {"cpus": 2}), settings_file.with_suggested(own, {"cpus": 2}))
        self.assertEqual(settings_file.with_suggested(text, None), "# mine\ncpus: 8\n")
        self.assertEqual(settings_file.with_suggested(text, {}), "# mine\ncpus: 8\n")

    def test_no_file(self) -> None:
        self.assertIsNone(settings_file.with_suggested(None, None))
        text = settings_file.with_suggested(None, {"cpus": 4})
        assert text is not None  # nosec: B101
        self.assertTrue(text.startswith(settings_file.STARTER))
        # Only the starter left is no file at all.
        self.assertIsNone(settings_file.with_suggested(text, None))
        self.assertIsNone(settings_file.with_suggested(settings_file.split(text)[1], None))

    def test_not_read_back(self) -> None:
        self.assertIsNone(settings_file.suggested_in(None))
        self.assertIsNone(settings_file.suggested_in("cpus: 2\n"))
        broken = f"cpus: 2\n{settings_file.MARKER}\nsuggested:\n  cpus: 4\n"
        self.assertIsNone(settings_file.suggested_in(broken))
        self.assertIsNone(settings_file.suggested_in(f"{settings_file.MARKER}\nsuggested: [1]\n"))
        # Below the marker is the tools': a hand edit there is replaced.
        self.assertEqual(settings_file.with_suggested(broken, {"cpus": 1}), settings_file.with_suggested("cpus: 2\n", {"cpus": 1}))

    def test_items(self) -> None:
        items = settings_file.suggestion_items({**self.SUGGESTED, "read-only-root": True})
        self.assertEqual(
            [(i.key, i.value) for i in items],
            [("cpus", 4), ("read-only-root", True), ("environment:A", 'x$y "q" é'), ("tmpfs:/s", "1g"),
             ("features:gpu", None), ("features:fpga", "fpga-x")],
        )
        by_key = {i.key: i for i in items}
        self.assertEqual(by_key["tmpfs:/s"].settings(), {"tmpfs": [{"path": "/s", "size": "1g"}]})
        self.assertEqual(by_key["environment:A"].settings(), {"environment": {"A": 'x$y "q" é'}})
        self.assertEqual(by_key["features:gpu"].settings(), {"features": []})
        own = {"cpus": 1, "environment": {"A": "mine"}, "tmpfs": [{"path": "/s", "size": "2g"}]}
        self.assertEqual(
            [i.key for i in items if i.yours(own)], ["cpus", "environment:A", "tmpfs:/s"],
        )
        self.assertEqual(settings_file.suggestion_items(None), [])
        self.assertEqual(settings_file.declined({"declined": ["cpus", "features:gpu"]}), {"cpus", "features:gpu"})
        self.assertEqual(settings_file.declined({}), set())
