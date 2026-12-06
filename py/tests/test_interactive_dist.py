#SPDX:MIT
"""Test the distribution's own cmdlets, as the generator reads its setup."""
import unittest

from surf_scoter_lib.interactive.cmdlets import Kind, Mode, command_line, load_cmdlets
from surf_scoter_lib.interactive.lexer import split_line
from surf_scoter_lib.interactive.shell import BUILTINS
from surf_scoter_lib.user_config import UserConfig

from .dist_helper import HAVE_GENERATOR, NEEDS_GENERATOR, DistTest


@unittest.skipUnless(HAVE_GENERATOR, NEEDS_GENERATOR)
class DistCmdletsTest(DistTest):
    """`listen`, `run` and `kill-env`, from `dist-files/setup.yaml`."""

    def test_cmdlets(self) -> None:
        config = UserConfig(self.generate("--distribution-dir", str(self.dist)))
        cmdlets, warnings = load_cmdlets(config, BUILTINS)
        if not config.has_run("ssh", "tunnel-port"):
            self.skipTest("no ssh program here")
        self.assertEqual(warnings, [])
        # Every cmdlet loads (no warnings); these are the ones checked here.
        self.assertLessEqual({"kill-env", "listen", "run"}, set(cmdlets))

        listen = cmdlets["listen"]
        self.assertEqual((listen.kind, listen.mode), (Kind.HOST_COMMAND, Mode.BACKGROUND))
        argv = command_line(config, listen, [], {
            "host-port": "9091", "container-port": "9090", "container-host": "scoter-p-1",
        }, "/suc")
        self.assertTrue(argv[0].endswith("ssh"), argv)
        self.assertEqual(argv[1:], ["-N", "-L", "127.0.0.1:9091:127.0.0.1:9090", "scoter-p-1"])
        self.assertIn("Usage: listen LOCAL_PORT ENV_PORT", listen.help)

        run = cmdlets["run"]
        self.assertEqual((run.kind, run.sub_command, run.mode, run.stop_signal, run.stop_timeout_seconds),
                         (Kind.SUB_COMMAND, "run", Mode.BACKGROUND, "INT", 300))
        argv = command_line(config, run, split_line("--policy-mode warn", {}), {}, "/suc")
        self.assertEqual(argv[-5:], [str(self.dist / "bin" / "main_run.py"), "/suc", "run", "--policy-mode", "warn"])

        kill = cmdlets["kill-env"]
        self.assertEqual((kill.sub_command, kill.mode), ("kill", Mode.FOREGROUND))
