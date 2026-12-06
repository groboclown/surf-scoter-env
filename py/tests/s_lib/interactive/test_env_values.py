#SPDX:MIT
"""Test the built-in values from the running environment, and waiting for it."""
import contextlib
import io
from pathlib import Path
from unittest import mock

from surf_scoter_lib.interactive import env_values
from surf_scoter_lib.interactive.env_values import RESERVED, EnvValueErr, wait_env

from .helper import HOST, InteractiveCase


class EnvValuesTest(InteractiveCase):
    """`env_values`."""

    def values(self, names: set[str], *, host: str | None = None) -> tuple[dict[str, str] | None, str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                found: dict[str, str] | None = env_values.env_values(self.config(), host, names)
            except EnvValueErr as caught:
                return None, str(caught) + err.getvalue()
        return found, err.getvalue()

    def test_full_record(self) -> None:
        """A running environment gives every value from its record."""
        self.start_env()
        found, _ = self.values(set(env_values.FROM_ENV) | {"host-port"})
        self.assertEqual(found, {
            "container-host": HOST, "ssh-port": "2222", "ssh-user": "me", "project-dir": str(self.project),
            "container": HOST, "firewall-container": f"{HOST}-fr", "gateway-container": f"{HOST}-ng",
            "project-clone-dir": str(self.tmp / "clone"), "resources-dir": str(self.tmp / "resources"),
            "compose-file": str(self.tmp / "resources" / "docker-compose.json"), "project-id": "proj-0123456789ab",
        })

    def test_no_names(self) -> None:
        """Nothing is looked up when no value from the record is needed."""
        self.assertEqual(self.values({"host-port", "universal"}), ({}, ""))

    def test_reservation(self) -> None:
        """A reservation gives what it has; the rest wait for `scoter run` to build it."""
        self.start_env(reserved=True)
        found, _ = self.values({"container-host", "ssh-port", "ssh-user", "project-dir"})
        self.assertEqual(found, {"container-host": HOST, "ssh-port": "2222", "ssh-user": "me",
                                 "project-dir": str(self.project)})
        for name in ("container", "compose-file", "project-id"):
            with self.subTest(name=name):
                found, text = self.values({name})
                self.assertIsNone(found)
                self.assertIn(f"`{{x:{name}}}`: {HOST} is still being built", text)

    def test_missing_from_record(self) -> None:
        """A whole record without the value."""
        env = self.start_env()
        env.suc.pop("active-config-locations")
        with mock.patch.object(env_values.ActiveEnvironmentSet, "read") as read:
            read.return_value.get_environ_by_host.return_value = env
            found, text = self.values({"project-id"}, host=HOST)
        self.assertIsNone(found)
        self.assertIn("record doesn't have it", text)

    def test_no_environment(self) -> None:
        """No environment: `choose_environment` says why."""
        found, text = self.values({"container-host"})
        self.assertIsNone(found)
        self.assertIn("No environment is running for this project.", text)

    def test_reserved(self) -> None:
        """The reserved names."""
        self.assertLessEqual({"universal", "pid", "job-id", "container-host"}, RESERVED)


class WaitEnvTest(InteractiveCase):
    """`wait_env`, with `wait_for_container` (tested with `running_env`) replaced."""

    def setUp(self) -> None:
        super().setUp()
        sleep = mock.patch.object(env_values.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def wait(self, timeout: float = 5.0, *, host: str | None = None, project: bool = True,
             running: bool = True) -> tuple[int, str, mock.MagicMock]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
             mock.patch.object(env_values, "wait_for_container", return_value=running) as waited:
            code = wait_env(self.config(project=project), host, timeout)
        return code, out.getvalue(), waited

    def test_running(self) -> None:
        """A whole record and a running container."""
        self.start_env()
        code, text, waited = self.wait()
        self.assertEqual(code, 0, text)
        self.assertIn(f"{HOST} is running.", text)
        self.assertEqual(waited.call_args.args[1], HOST)

    def test_waits_for_the_record(self) -> None:
        """No record yet, then a reservation, then the whole record."""
        reserved = self.start_env(reserved=True)
        whole = self.start_env()
        steps = iter([[], [reserved], [whole]])
        original = env_values.ActiveEnvironmentSet.read

        def read(file: Path) -> env_values.ActiveEnvironmentSet:
            return env_values.ActiveEnvironmentSet(file=file, environs=next(steps))

        with mock.patch.object(env_values.ActiveEnvironmentSet, "read", side_effect=read):
            code, text, _ = self.wait()
        self.assertIs(env_values.ActiveEnvironmentSet.read, original)
        self.assertEqual(code, 0, text)
        self.assertEqual(text.count("Waiting for the environment's `scoter run`"), 1)

    def test_container_doesnt_run(self) -> None:
        """The record is there, but the container doesn't run in time."""
        self.start_env()
        code, text, _ = self.wait(running=False)
        self.assertEqual(code, 1)
        self.assertIn("container didn't run in time", text)

    def test_timeout(self) -> None:
        """No environment in time."""
        code, text, _ = self.wait(timeout=0)
        self.assertEqual(code, 1)
        self.assertIn("didn't start in time", text)

    def test_by_host(self) -> None:
        """--host waits for that environment."""
        self.start_env()
        self.assertEqual(self.wait(timeout=0, host="other")[0], 1)
        self.assertEqual(self.wait(host=HOST)[0], 0)

    def test_settled(self) -> None:
        """No project, or several environments: waiting can't help."""
        code, text, _ = self.wait(project=False)
        self.assertEqual(code, 1)
        self.assertIn("There's no project here", text)
        self.start_env("-a")
        self.start_env("-b")
        code, text, _ = self.wait()
        self.assertEqual(code, 1)
        self.assertIn("More than one environment", text)
