#SPDX:MIT
"""Test the interactive shell's background jobs."""
import io
import os
import subprocess  # nosec: B404  # Only its exception, and Popen for a fake.
import sys
import time
import types
import unittest
from unittest import mock

from surf_scoter_lib.interactive import jobs
from surf_scoter_lib.interactive.cmdlets import Cmdlet, Kind, Mode
from surf_scoter_lib.interactive.jobs import JobTable, Output, exit_text, shell_code

POSIX = os.name == "posix"
# Says it's ready, then waits; SIGINT makes it tear down, and exit 0.
TEARS_DOWN = (
    "import signal, sys, time\n"
    "def down(*_):\n"
    "    print('tearing down', flush=True)\n"
    "    sys.exit(0)\n"
    "signal.signal(signal.SIGINT, down)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)
# Says it's ready, then waits, ignoring SIGTERM.
STUBBORN = (
    "import signal, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)
SLEEPS = "import time; print('ready', flush=True); time.sleep(60)"
WAIT_SECONDS = 10.0


def cmdlet(name: str = "job", *, stop_signal: str = "TERM", stop_timeout_seconds: int = 5) -> Cmdlet:
    """A background cmdlet."""
    return Cmdlet(
        name=name, section=f"{name}-cmdlet", kind=Kind.HOST_COMMAND, mode=Mode.BACKGROUND,
        description="", help="", arguments=(), placeholders=frozenset(), sub_command=None,
        stop_signal=stop_signal, stop_timeout_seconds=stop_timeout_seconds, has_kill=False,
    )


@unittest.skipUnless(POSIX, "process groups and signals are POSIX's")
class JobTableTest(unittest.TestCase):
    """Starting, telling of, and stopping jobs."""

    def setUp(self) -> None:
        self.out, self.err = io.StringIO(), io.StringIO()
        self.table = JobTable(Output(self.out, self.err))
        self.addCleanup(self.table.stop_all)

    def start(self, code: str, **kwargs: object) -> jobs.Job:
        return self.table.start(cmdlet(**kwargs), [sys.executable, "-c", code], dict(os.environ))  # type: ignore[arg-type]

    def until(self, text: str) -> None:
        """Wait for `text` in the output."""
        end_at = time.time() + WAIT_SECONDS
        while text not in self.out.getvalue() + self.err.getvalue():
            self.assertLess(time.time(), end_at, f"no {text!r} in {self.out.getvalue()!r}")
            time.sleep(0.02)

    def test_output_and_end(self) -> None:
        """Its output, marked with its id, and its end, told once."""
        job = self.start("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)")
        self.assertEqual(job.job_id, 1)
        job.proc.wait(timeout=WAIT_SECONDS)
        self.assertEqual([j.job_id for j in self.table.poll()], [1])
        self.assertEqual(self.table.poll(), [])
        self.assertIn(f"[1] started job (pid {job.pid})\n", self.out.getvalue())
        self.assertIn("[1] out\n", self.out.getvalue())
        self.assertIn("[1] exited 3  job\n", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "[1] err\n")
        self.assertEqual(job.describe(), "exited 3")
        self.table.prune()
        self.assertEqual(self.table.jobs, {})

    def test_stop_term(self) -> None:
        """Stopped with SIGTERM, by default."""
        job = self.start(SLEEPS)
        self.until("ready")
        self.assertEqual(job.describe(), "running")
        self.assertEqual(self.table.stop(job.job_id), -15)
        self.assertIn("[1] stopping job", self.out.getvalue())
        self.assertIn("[1] killed by SIGTERM  job", self.out.getvalue())
        self.assertIsNone(self.table.stop(job.job_id))

    def test_stop_int(self) -> None:
        """`stop-signal: INT`: its teardown's output is passed on as it stops."""
        job = self.start(TEARS_DOWN, stop_signal="INT")
        self.until("ready")
        self.assertEqual(self.table.stop(job.job_id), 0)
        self.assertIn("[1] tearing down\n", self.out.getvalue())

    def test_stop_kills(self) -> None:
        """A job that won't stop in its time is killed."""
        job = self.start(STUBBORN, stop_timeout_seconds=0)
        self.until("ready")
        self.assertEqual(self.table.stop(job.job_id), -9)
        self.assertIn("didn't stop in 0 seconds; killing it", self.err.getvalue())

    def test_stop_command(self) -> None:
        """A `runs: kill` stops it; one that fails is said, and one that can't run falls back to the signal."""
        job = self.start(SLEEPS)
        self.until("ready")
        job.stop_argv = [sys.executable, "-c", "import os, sys; os.kill(int(sys.argv[1]), 15); sys.exit(4)",
                         str(job.pid)]
        self.assertEqual(self.table.stop(job.job_id), -15)
        self.assertIn("its `runs: kill` exited 4", self.err.getvalue())

        job = self.start(SLEEPS)
        self.until("[2] ready")
        job.stop_argv = [str(os.path.join(os.sep, "no", "such", "program"))]
        self.assertEqual(self.table.stop(job.job_id), -15)
        self.assertIn("couldn't run its `runs: kill`", self.err.getvalue())

    def test_stop_all(self) -> None:
        """Every job, the last started first."""
        self.start(SLEEPS, name="env")
        self.start(SLEEPS, name="tunnel")
        self.until("[2] ready")
        self.until("[1] ready")
        self.table.stop_all()
        text = self.out.getvalue()
        self.assertLess(text.index("[2] stopping tunnel"), text.index("[1] stopping env"))
        self.assertEqual(self.table.jobs, {})


class WaitTest(unittest.TestCase):
    """Ctrl-C while waiting for a job to stop."""

    def job(self, waits: list[object]) -> jobs.Job:
        proc = mock.MagicMock(spec=subprocess.Popen)
        proc.wait.side_effect = waits
        proc.pid = 12345
        return jobs.Job(1, cmdlet(), ["x"], proc, {})

    def test_interrupted_once(self) -> None:
        """A first Ctrl-C goes on waiting."""
        warned: list[str] = []
        job = self.job([KeyboardInterrupt(), 0])
        with mock.patch.object(jobs, "_signal") as signalled:
            jobs._wait(job, 5, warned.append)
        signalled.assert_not_called()
        self.assertIn("press Ctrl-C again", warned[0])

    def test_interrupted_twice(self) -> None:
        """A second kills it."""
        warned: list[str] = []
        job = self.job([KeyboardInterrupt(), KeyboardInterrupt(), subprocess.TimeoutExpired("x", 5)])
        with mock.patch.object(jobs, "_signal") as signalled:
            jobs._wait(job, 5, warned.append)
        signalled.assert_called_once_with(job, "KILL")
        self.assertIn("killing it", warned[-1])

    def test_gone(self) -> None:
        """A process group that's gone already."""
        job = self.job([])
        # `create`: Windows' `os` has no `killpg`; this is the POSIX path, run anywhere.
        with mock.patch.object(jobs, "IS_POSIX", True), \
             mock.patch.object(jobs.os, "killpg", create=True, side_effect=ProcessLookupError()) as killpg:
            jobs._signal(job, "TERM")
        killpg.assert_called_once_with(12345, jobs.signal.SIGTERM)


class WindowsSignalTest(unittest.TestCase):
    """Stopping a job without process groups (Windows), on any platform."""

    def proc(self) -> mock.MagicMock:
        return mock.MagicMock(spec=subprocess.Popen)

    def test_signals(self) -> None:
        """KILL kills the process; every other signal ends it."""
        for name, killed in [("KILL", True), ("TERM", False), ("INT", False), ("HUP", False)]:
            with self.subTest(name=name), mock.patch.object(jobs, "IS_POSIX", False):
                proc = self.proc()
                jobs._signal(jobs.Job(1, cmdlet(), ["x"], proc, {}), name)
                self.assertEqual(proc.kill.called, killed)
                self.assertEqual(proc.terminate.called, not killed)

    def test_no_such_signal(self) -> None:
        """A signal this platform doesn't have (SIGHUP on Windows) ends the process too."""
        proc = self.proc()
        with mock.patch.object(jobs, "IS_POSIX", True), mock.patch.object(jobs, "signal", types.SimpleNamespace()), \
             mock.patch.object(jobs.os, "killpg", create=True) as killpg:
            jobs._signal(jobs.Job(1, cmdlet(), ["x"], proc, {}), "HUP")
        killpg.assert_not_called()
        proc.terminate.assert_called_once_with()

    def test_gone(self) -> None:
        """A process that's gone already."""
        proc = self.proc()
        proc.terminate.side_effect = OSError("gone")
        with mock.patch.object(jobs, "IS_POSIX", False):
            jobs._signal(jobs.Job(1, cmdlet(), ["x"], proc, {}), "TERM")


class TextTest(unittest.TestCase):
    """How exit codes are told."""

    def test_exit_text(self) -> None:
        self.assertEqual(exit_text(0), "exited 0")
        self.assertEqual(exit_text(-2), "killed by SIGINT")
        self.assertEqual(exit_text(-999), "killed by signal 999")

    def test_shell_code(self) -> None:
        self.assertEqual(shell_code(3), 3)
        self.assertEqual(shell_code(-15), 143)

    def test_output_gone(self) -> None:
        """A terminal that went away doesn't stop the shell."""
        closed = io.StringIO()
        closed.close()
        Output(closed, closed).say("lost")
