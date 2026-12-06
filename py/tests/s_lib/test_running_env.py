#SPDX:MIT
"""Test choosing a running environment, and waiting for its container."""
import contextlib
import io
import json
import os
import shutil
import subprocess  # nosec: B404  # Only its exception.
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from surf_scoter_lib import running_env
from surf_scoter_lib.active_env import ActiveEnvironmentSet, EnvironmentDesc
from surf_scoter_lib.running_env import choose_environment, wait_for_container
from surf_scoter_lib.user_config import Echo, UserConfig

# `docker inspect-container`, played from a script: each call takes the next
# `[exit code, output]` from the file named by STEPS, recording the call.
INSPECTOR = (
    "import json, os, sys; "
    "steps = json.load(open(os.environ['STEPS'])); "
    "n = len(open(os.environ['CALLS']).read()) if os.path.exists(os.environ['CALLS']) else 0; "
    "open(os.environ['CALLS'], 'a').write('.'); "
    "code, out = steps[min(n, len(steps) - 1)]; "
    "sys.stdout.write(out); sys.exit(code)"
)


class ChooseTest(unittest.TestCase):
    """`choose_environment`."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(os.path.realpath(directory))
        self.project = self.tmp / "proj"
        self.project.mkdir()

    def config(self, *, project: bool = True) -> UserConfig:
        return UserConfig({"found-project": {
            "project-dir": str(self.project), "vcs-root": None, "vcs": None, "project-branch": None,
            "found-by": "files" if project else "start",
        }})

    def envs(self, *hosts: tuple[str, str]) -> ActiveEnvironmentSet:
        return ActiveEnvironmentSet(file=self.tmp / "envs.json", environs=[
            EnvironmentDesc(
                host=host, dev_env_name=host, firewall_router_name="", network_gateway_name="",
                project_dir=project, resources_dir="", project_clone_dir="", setup_dir="", compose_file="",
                dev_env_ssh_port="1", dev_env_ssh_user="me", created_at="now", suc={"x": 1} if host != "r" else {},
            )
            for host, project in hosts
        ])

    def choose(self, envs: ActiveEnvironmentSet, host: str | None = None, *,
               project: bool = True) -> tuple[str | None, str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            env = choose_environment(self.config(project=project), envs, host)
        return (None if env is None else env.host), err.getvalue()

    def test_choose(self) -> None:
        """By host, or the project's only one; otherwise None, having said why."""
        mine, other = str(self.project), str(self.tmp / "other")
        for envs, host, project, chosen, message in [
            (self.envs(("a", mine)), None, True, "a", ""),
            (self.envs(("a", mine), ("b", other)), None, True, "a", ""),
            (self.envs(("b", other)), "b", False, "b", ""),
            (self.envs(("a", mine)), "nope", True, None, "No environment `nope` is running."),
            (self.envs(("a", mine)), None, False, None, "There's no project here"),
            (self.envs(("b", other)), None, True, None, "No environment is running for this project."),
            (self.envs(("a", mine), ("r", mine)), None, True, None, "More than one environment"),
        ]:
            with self.subTest(host=host, chosen=chosen, message=message):
                found, text = self.choose(envs, host, project=project)
                self.assertEqual(found, chosen)
                self.assertIn(message, text)

    def test_listing(self) -> None:
        """The environments listed when none is chosen, running or only reserved."""
        _, text = self.choose(self.envs(("a", str(self.project)), ("r", str(self.project))))
        self.assertIn("Running environments:", text)
        self.assertIn("  a  running  ", text)
        self.assertIn("  r  reserved  ", text)


class WaitTest(unittest.TestCase):
    """`wait_for_container`."""

    def setUp(self) -> None:
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.tmp = Path(directory)
        for name in ("STEPS", "CALLS"):
            os.environ[name] = str(self.tmp / name.lower())
            self.addCleanup(os.environ.pop, name, None)
        sleep = mock.patch.object(running_env.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def wait(self, steps: list[list[Any]], *, echo: Echo = Echo.QUIET) -> tuple[bool, str]:
        Path(os.environ["STEPS"]).write_text(json.dumps(steps), encoding="utf-8")
        inspector = [sys.executable, "-c", INSPECTOR]
        config = UserConfig({"resolved": {"docker": {"runs": {
            "inspect-container": [*inspector, "{x:name}"],
            "image-logs": [sys.executable, "-c", "print('the log')"],
        }}}})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = wait_for_container(config, "host", 30, echo=echo)
        return ok, out.getvalue()

    def calls(self) -> int:
        return len(Path(os.environ["CALLS"]).read_text(encoding="utf-8"))

    def test_runs(self) -> None:
        """Not there, then not a dict, then not running, then running."""
        ok, text = self.wait([
            [125, ""], [0, "not json"], [0, "[1]"], [0, '[{"State": "odd"}]'],
            [0, '[{"State": {"Running": false}}]'], [0, '{"State": {"Running": true}}'],
        ])
        self.assertTrue(ok)
        self.assertEqual(self.calls(), 6)
        self.assertEqual(text, "")

    def test_shows(self) -> None:
        """`Echo.SHOW` says what it runs, and the state it found."""
        ok, text = self.wait([[0, '[{"State": {"Running": true}}]']], echo=Echo.SHOW)
        self.assertTrue(ok)
        self.assertIn("host image state: {'Running': True}", text)

    def test_exited(self) -> None:
        """A container that exited: its log is shown."""
        ok, text = self.wait([[0, '[{"State": {"Running": false, "Status": "exited", "ExitCode": 3}}]']])
        self.assertFalse(ok)
        self.assertIn("exit code 3", text)

    def test_fails(self) -> None:
        """`docker inspect` failing some other way."""
        with self.assertRaises(subprocess.CalledProcessError):
            self.wait([[1, ""]])

    def test_times_out(self) -> None:
        """No time at all: not running."""
        config = UserConfig({})
        self.assertFalse(wait_for_container(config, "host", 0))
