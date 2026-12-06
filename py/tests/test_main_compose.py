#SPDX:MIT
"""Test `scoter compose`: show, list, check, copy and diff."""
import contextlib
import io
import json
import unittest
from pathlib import Path

import main_compose
from surf_scoter_lib import compose
from surf_scoter_lib.user_config import UserConfig

from .dist_helper import HAVE_GENERATOR, NEEDS_GENERATOR, DistTest


@unittest.skipUnless(HAVE_GENERATOR, NEEDS_GENERATOR)
class ComposeCommandTest(DistTest):
    """The command, on the distribution's own files."""

    def setUp(self) -> None:
        super().setUp()
        self.user_compose = self.home / "compose"

    def run_compose(self, *args: str) -> tuple[int, str, str]:
        suc = self.tmp / "suc.json"
        suc.write_text(json.dumps(self.generate("--distribution-dir", str(self.dist))), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main_compose.main(["main_compose.py", str(suc), "compose", *args])
        return code, out.getvalue(), err.getvalue()

    def test_show(self) -> None:
        code, out, _ = self.run_compose("show")
        self.assertEqual(code, 0)
        self.assertIn("gateway: squid", out)
        self.assertIn("Findings: none", out)
        self.assertNotIn("${run:dev-image}", out)
        code, out, _ = self.run_compose("show", "--full", "--feature", "gpu-cdi")
        self.assertIn("${run:dev-image}", out)
        self.assertIn("[8.0 devices]", out)
        output = self.tmp / "compose.json"
        self.run_compose("show", "--output", str(output))
        self.assertIn("services", json.loads(output.read_text(encoding="utf-8")))

    def test_list(self) -> None:
        code, out, _ = self.run_compose("list")
        self.assertEqual(code, 0)
        self.assertIn("* squid", out)
        self.assertIn("  envoy", out)
        self.assertIn("gpu-nvidia", out)

    def test_check(self) -> None:
        self.assertEqual(self.run_compose("check")[0], 0)
        code, _, err = self.run_compose("check", "--feature", "gpu-cdi", "--policy-mode", "stop")
        self.assertEqual(code, 1)
        self.assertIn("devices", err)
        self.assertEqual(self.run_compose("check", "--feature", "gpu-cdi", "--policy-mode", "warn")[0], 0)

    def test_copy_and_diff(self) -> None:
        code, out, _ = self.run_compose("copy", "dev/default")
        self.assertEqual(code, 0, out)
        mine = self.user_compose / "dev" / "default.yaml"
        self.assertEqual(mine.read_bytes(), Path(str(mine) + ".base").read_bytes())
        # Copied once only.
        self.assertEqual(self.run_compose("copy", "dev/default")[0], 1)
        mine.write_text(mine.read_text(encoding="utf-8").replace("cpus: 4", "cpus: 6"), encoding="utf-8")
        code, out, _ = self.run_compose("show", "--full")
        self.assertIn('"cpus": 6', out)
        self.assertNotIn("stale", out)
        code, out, _ = self.run_compose("diff", "dev/default")
        self.assertEqual(code, 0)
        self.assertIn("+  cpus: 6", out)
        self.assertIn("hasn't changed", out)
        for bad in ["dev", "nothing/default", "dev/../x", "features/a.base"]:
            with self.subTest(bad=bad):
                self.assertEqual(self.run_compose("copy", bad)[0], 1)
        self.assertEqual(self.run_compose("copy", "features/missing")[0], 1)

    def test_own_files_reported(self) -> None:
        """`scoter user-setup` reports a changed copy, and a file of your own; not an unchanged copy."""
        def report() -> list[str]:
            return compose.own_files(UserConfig(self.generate("--distribution-dir", str(self.dist))))

        self.assertEqual(report(), [])
        self.run_compose("copy", "gateway/squid")
        self.assertEqual(report(), [])
        mine = self.user_compose / "gateway" / "squid.yaml"
        mine.write_text(mine.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
        self.assertEqual(len(report()), 1)
        self.assertIn("gateway/squid is your changed copy", report()[0])
        (self.user_compose / "features").mkdir()
        (self.user_compose / "features" / "mine.yaml").write_text("frame: 1\n", encoding="utf-8")
        self.assertIn("the feature mine is your own", "\n".join(report()))
