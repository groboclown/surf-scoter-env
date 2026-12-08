#SPDX:MIT
"""Test the main_interactive script, and the shell's sessions."""
import contextlib
import io
import json
import os
import signal
import sys
import time
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import main_interactive
from s_lib.interactive.helper import HOST, InteractiveCase
from surf_scoter_lib import log
from surf_scoter_lib.err import SurfScoterErr
from surf_scoter_lib.interactive import shell
from surf_scoter_lib.interactive.jobs import Output
from surf_scoter_lib.interactive.shell import Line, Session, prompt_lines, run_interactive, stream_lines

POSIX = os.name == "posix"
WAIT_SECONDS = 10.0


@contextlib.contextmanager
def _log_to(stream: io.StringIO) -> Iterator[None]:
    """The `log` output, standard and error, to `stream`."""
    old = log.set_streams(stream, stream)
    try:
        yield
    finally:
        log.set_streams(*old)


class SessionCase(InteractiveCase):
    """A session over a configuration with cmdlets, its output kept."""

    def cmdlets(self) -> dict[str, dict[str, Any]]:
        return {
            "listen": {
                "runs": {"exec": self.recorder("-L", "{x:host-port}:127.0.0.1:{x:container-port}",
                                               "{x:container-host}")},
                "values": {"description": "Forward a port.", "help": "Usage: listen HOST-PORT ENV-PORT\n"},
                "value-lists": {"arguments": ["host-port", "container-port"]},
            },
            "uni": {"runs": {"exec": self.recorder("{x:universal}")}},
            "bg": {
                "runs": {"exec": [sys.executable, "-c", "import time; print('up', flush=True); time.sleep(60)"],
                         "kill": self.recorder("kill", "{x:pid}", "{x:job-id}", "{x:tag}")},
                "values": {"mode": "background", "description": "Sleeps."},
                "value-lists": {"arguments": ["tag"]},
            },
            "echo": {"values": {"sub-command": "echo", "mode": "background"}},
            "echo-fg": {"runs": {"args": ["--project", "{x:project-dir}"]}, "values": {"sub-command": "echo"}},
            "nope": {"values": {"sub-command": "nope"}},
            "missing": {"runs": {"exec": [str(self.tmp / "no-such-program")]}},
            "missing-bg": {"runs": {"exec": [str(self.tmp / "no-such-program")]}, "values": {"mode": "background"}},
            "bad-kill": {"runs": {"exec": ["true"], "kill": ["kill", "{x:what}"]}, "values": {"mode": "background"}},
            "help": {"runs": {"exec": ["true"]}},
        }

    def session(self, *, host: str | None = None, project: bool = True) -> Session:
        self.out, self.err = io.StringIO(), io.StringIO()
        # The shell writes to its `Output`; the library, through `log`.
        self.addCleanup(log.set_streams, *log.set_streams(self.out, self.err))
        with contextlib.redirect_stderr(self.err):
            session = Session(
                self.config(self.cmdlets(), project=project), host=host,
                universal_file=str(self.tmp / "suc.json"), output=Output(self.out, self.err),
            )
        self.addCleanup(session.jobs.stop_all)
        return session

    def run_text(self, session: Session, text: str) -> str:
        """Run the lines; the standard output and error, together."""
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            session.run([stream_lines(io.StringIO(text))], catch_interrupt=False)
        return self.out.getvalue() + self.err.getvalue()

    def status(self, session: Session, line: str) -> str:
        """`$?` after the line."""
        self.run_text(session, line)
        return session.variables["?"]


class BuiltinsTest(SessionCase):
    """The built-in commands, and the line rules."""

    def test_skipped_cmdlet(self) -> None:
        """A cmdlet named like a built-in is skipped, saying so."""
        self.session()
        self.assertIn("`help-cmdlet`: `help` is a built-in command", self.err.getvalue())

    def test_variables(self) -> None:
        """`NAME=VALUE`, `$NAME`, and `list-vars`."""
        session = self.session()
        text = self.run_text(session, "A=1 B='x y'\nC=$A$A\nlist-vars\n")
        self.assertEqual(session.variables, {"?": "0", "A": "1", "B": "x y", "C": "11"})
        self.assertIn("?=0\nA=1\nB='x y'\nC=11\n", text)
        self.assertEqual(self.status(session, "list-vars x"), "2")

    def test_line_errors(self) -> None:
        """An assignment with a command, an unknown command, an unset variable."""
        session = self.session()
        for line, status, message in [
            ("A=1 list-vars", "2", "can't also run a command"),
            ("zzz", "127", "`zzz`: unknown command"),
            ("host-port=1", "127", "unknown command"),
            ("echo $UNSET", "2", "`$UNSET` isn't set"),
            ("", "2", ""),
            ("# a comment", "2", ""),
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.status(session, line), status)
                self.assertIn(message, self.err.getvalue())

    def test_help(self) -> None:
        """The command list, and each command's help."""
        session = self.session()
        text = self.run_text(session, "help\n")
        self.assertIn("  help [NAME]", text)
        self.assertIn("  NAME=VALUE ...", text)
        self.assertIn("  listen                       Forward a port.", text)
        for line, status, message in [
            ("help listen", "0", "Usage: listen HOST-PORT ENV-PORT\n(Runs in the foreground; arguments: host-port"),
            ("help bg", "0", "Sleeps.\n(Runs a background job; arguments: tag.)"),
            ("help uni", "0", "`uni` has no help.\n(Runs in the foreground; arguments: none.)"),
            ("help echo", "0", "(Runs `scoter echo` a background job, with the words given.)"),
            ("help kill", "0", "Usage: kill JOB-ID"),
            ("help other", "1", "`other`: unknown command"),
            ("help a b", "2", "usage: help [NAME]"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.status(session, line), status)
                self.assertIn(message, self.out.getvalue() + self.err.getvalue())

    def test_exit(self) -> None:
        """`exit` ends the session; nothing after it runs."""
        session = self.session()
        self.run_text(session, "A=1\nexit\nB=2\n")
        self.assertTrue(session.done)
        self.assertNotIn("B", session.variables)
        self.assertEqual(self.status(self.session(), "exit now"), "2")

    def test_if(self) -> None:
        """`ifz` and `ifn` run the command or not; skipped, `$?` is as it was."""
        session = self.session()
        self.run_text(session, "ifz 0 A=1\nifn 0 B=1\nifz 1 C=1\nifn x D=1\nifz 00 E=1\n")
        self.assertEqual(sorted(n for n in session.variables if n != "?"), ["A", "D", "E"])
        self.assertEqual(self.status(session, "zzz\nifn 0 F=1"), "127")
        self.assertEqual(self.status(session, "zzz\nifn $? ifz 0 F=1"), "0")
        self.assertEqual(session.variables["F"], "1")
        self.assertEqual(self.status(session, "ifz 0"), "2")

    def test_init_file_errors(self) -> None:
        """An init file's errors say where they are."""
        session = self.session()
        init = self.tmp / "init"
        init.write_text("A=1\n'bad\n", encoding="utf-8")
        with contextlib.redirect_stdout(self.out):
            session.run([shell.file_lines(init), stream_lines(io.StringIO("B=$A\n"))], catch_interrupt=False)
        self.assertIn(f"{init}:2: a `'` quote isn't closed", self.err.getvalue())
        self.assertEqual(session.variables["B"], "1")

    def test_interrupt(self) -> None:
        """Ctrl-C stops the line at a terminal, and the session otherwise."""
        session = self.session()
        with mock.patch.object(shell, "split_line", side_effect=KeyboardInterrupt()):
            session.run([stream_lines(io.StringIO("x\n"))], catch_interrupt=True)
            self.assertEqual(session.variables["?"], "130")
            with self.assertRaises(KeyboardInterrupt):
                session.run([stream_lines(io.StringIO("x\n"))], catch_interrupt=False)

    def test_prompt_lines(self) -> None:
        """The prompt's lines: Ctrl-C drops one, the end of the input ends them."""
        out = io.StringIO()
        with mock.patch("builtins.input", side_effect=["help", KeyboardInterrupt(), "exit", EOFError()]):
            lines = list(prompt_lines(Output(out, out)))
        self.assertEqual(lines, [Line("help"), Line("exit")])
        self.assertEqual(out.getvalue(), "\n\n")


class CmdletTest(SessionCase):
    """Running cmdlets."""

    def test_host_command(self) -> None:
        """Arguments and built-in values filled in; `$?` its exit code."""
        self.start_env()
        session = self.session()
        self.assertEqual(self.status(session, "listen 9091 9090"), "0")
        self.assertEqual(self.status(session, "listen container-port=2 host-port=1"), "0")
        os.environ["EXIT"] = "3"
        self.assertEqual(self.status(session, "listen 5 6"), "3")
        self.assertEqual(self.ran(), [
            ["-L", "9091:127.0.0.1:9090", HOST], ["-L", "1:127.0.0.1:2", HOST], ["-L", "5:127.0.0.1:6", HOST],
        ])
        self.assertEqual(self.status(session, "uni"), "3")
        self.assertEqual(self.ran()[-1], [str(self.tmp / "suc.json")])

    def test_host_command_errors(self) -> None:
        """Bad arguments, no environment, a program that isn't there."""
        session = self.session()
        for line, status, message in [
            ("listen 1", "2", "listen: no value for `{x:container-port}`"),
            ("listen 1 2 3", "2", "takes 2 argument(s)"),
            ("listen 1 2", "1", "No environment is running for this project."),
            ("missing", "126", "missing: couldn't start it"),
            ("missing-bg", "126", "missing-bg: couldn't start it"),
            ("bad-kill", "2", "its `runs: kill` has no value for `{x:what}`"),
            ("nope", "126", "no such sub-command"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.status(session, line), status)
                self.assertIn(message, self.err.getvalue())
        self.assertEqual(self.ran(), [])

    def test_reservation(self) -> None:
        """A value the reservation doesn't have yet."""
        self.start_env(reserved=True)
        session = self.session()
        self.assertEqual(self.status(session, "echo-fg"), "0")
        self.assertEqual(self.ran(), [["sub", False, "echo", "--project", str(self.project)]])

    def test_sub_command(self) -> None:
        """A sub-command, with the session's configuration file, and the words typed."""
        self.start_env()
        session = self.session()
        universal = self.tmp / "suc.json"
        universal.write_text("{}", encoding="utf-8")
        self.assertEqual(self.status(session, "echo-fg --flag 'a b' =c"), "0")
        self.assertEqual(self.ran(), [["sub", True, "echo", "--project", str(self.project), "--flag", "a b", "=c"]])

    @unittest.skipUnless(POSIX, "process groups and signals are POSIX's")
    def test_background(self) -> None:
        """A background job: `$!`, `list-jobs`, `kill`, and its `runs: kill`."""
        session = self.session()
        self.assertEqual(self.status(session, "bg first"), "0")
        self.assertEqual(session.variables["!"], "1")
        self.assertEqual(self.status(session, "bg second"), "0")
        self.assertEqual(session.variables["!"], "2")
        end_at = time.time() + WAIT_SECONDS
        while "[2] up" not in self.out.getvalue():
            self.assertLess(time.time(), end_at)
            time.sleep(0.02)
        self.run_text(session, "list-jobs\n")
        self.assertIn("[1] running ", self.out.getvalue())
        self.assertIn(" bg: ", self.out.getvalue())
        job = session.jobs.jobs[2]
        # Ended already: its `runs: kill` isn't run.
        job.proc.terminate()
        job.proc.wait(timeout=WAIT_SECONDS)
        self.assertEqual(self.status(session, "kill $!"), "0")
        self.assertEqual(self.ran(), [])
        for line, status, message in [
            ("kill 9", "1", "there's no job 9"),
            ("kill x", "2", "isn't a job id"),
            ("kill", "2", "usage: kill JOB-ID"),
            ("list-jobs x", "2", "usage: list-jobs"),
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.status(session, line), status)
                self.assertIn(message, self.err.getvalue())
        first = session.jobs.jobs[1]
        self.assertEqual(first.stop_argv, [*self.recorder("kill", str(first.pid), "1", "first")])
        first.stop_argv = None
        session.jobs.stop_all()
        self.run_text(session, "list-jobs\n")
        self.assertIn("No background jobs.", self.out.getvalue())

    @unittest.skipUnless(POSIX, "process groups and signals are POSIX's")
    def test_background_ends(self) -> None:
        """A job that ends is told of before the next line, and listed once."""
        session = self.session()
        universal = self.tmp / "suc.json"
        universal.write_text("{}", encoding="utf-8")
        self.run_text(session, "echo --x\n")
        session.jobs.jobs[1].proc.wait(timeout=WAIT_SECONDS)
        self.run_text(session, "list-jobs\nlist-jobs\n")
        self.assertIn("[1] exited 0  echo", self.out.getvalue())
        self.assertIn("No background jobs.", self.out.getvalue())
        self.assertEqual(self.ran(), [["sub", True, "echo", "--x"]])

    def test_foreground_interrupted(self) -> None:
        """Ctrl-C while a foreground command runs reaches it, not the shell; a signal ending the shell kills it."""
        session = self.session()
        proc = mock.MagicMock()
        proc.wait.side_effect = [KeyboardInterrupt(), -2]
        with mock.patch.object(shell.subprocess, "Popen", return_value=proc):
            self.assertEqual(self.status(session, "uni"), "130")
        proc = mock.MagicMock()
        proc.wait.side_effect = [SystemExit(143), 0]
        with mock.patch.object(shell.subprocess, "Popen", return_value=proc), self.assertRaises(SystemExit):
            self.status(session, "uni")
        proc.kill.assert_called_once_with()

    def test_wait_env(self) -> None:
        """`wait-env`, its arguments, and its ends."""
        session = self.session()
        for side_effect, line, status in [
            ([0], "wait-env", "0"),
            ([1], "wait-env 3", "1"),
            ([KeyboardInterrupt()], "wait-env", "130"),
            ([SurfScoterErr("broken")], "wait-env", "1"),
            ([0], "wait-env x", "2"),
            ([0], "wait-env 1 2", "2"),
        ]:
            with self.subTest(line=line), mock.patch.object(shell, "wait_env", side_effect=side_effect) as waited:
                self.assertEqual(self.status(session, line), status)
        waited.assert_not_called()
        self.assertIn("Stopped waiting.", self.out.getvalue())
        self.assertIn("wait-env: broken", self.err.getvalue())


class RunInteractiveTest(SessionCase):
    """`run_interactive` and `main`."""

    def run_session(self, text: str, init: Path | None = None) -> tuple[int, str]:
        out = io.StringIO()
        before = signal.getsignal(signal.SIGTERM) if POSIX else None
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), _log_to(out), \
             mock.patch.object(shell, "can_ask", return_value=False), \
             mock.patch.object(shell.sys, "stdin", io.StringIO(text)):
            code = run_interactive(self.config(self.cmdlets()), init=init, host=None)
        if POSIX:
            self.assertEqual(signal.getsignal(signal.SIGTERM), before)
        return code, out.getvalue()

    def test_session(self) -> None:
        """The init file, then the standard input; its configuration file is gone after."""
        init = self.tmp / "init"
        init.write_text("A=1\n", encoding="utf-8")
        code, text = self.run_session("uni\nB=$A\nlist-vars\n", init)
        self.assertEqual(code, 0, text)
        self.assertIn("B=1", text)
        universal = self.ran()[0][0]
        self.assertNotEqual(universal, str(self.tmp / "suc.json"))
        self.assertFalse(Path(universal).exists())

    @unittest.skipUnless(POSIX, "process groups and signals are POSIX's")
    def test_jobs_stopped(self) -> None:
        """Its jobs are stopped as it ends."""
        code, text = self.run_session("echo\nbg x\n")
        self.assertEqual(code, 0, text)
        self.assertIn("[2] stopping bg", text)
        self.assertIn("kill", [record[0] for record in self.ran()])

    def test_read_error(self) -> None:
        """An init file that can't be read."""
        code, text = self.run_session("", self.tmp)
        self.assertEqual(code, 1)
        self.assertIn("Couldn't read the commands", text)

    def test_interrupted(self) -> None:
        """Ctrl-C ends a session that isn't at a terminal."""
        with mock.patch.object(Session, "run", side_effect=KeyboardInterrupt()):
            self.assertEqual(self.run_session("")[0], 130)

    def test_signal_ends(self) -> None:
        """SIGTERM and SIGHUP end the session."""
        with self.assertRaises(SystemExit) as caught:
            shell._end_session(15, None)
        self.assertEqual(caught.exception.code, 143)

    def test_main(self) -> None:
        """The arguments."""
        universal = self.tmp / "universal.json"
        universal.write_text(json.dumps(self.suc()), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), _log_to(out):
            self.assertEqual(main_interactive.main(
                ["main_interactive.py", str(universal), "interactive", "--init", str(self.tmp / "none")]), 1)
            with mock.patch.object(main_interactive, "run_interactive", return_value=0) as ran:
                self.assertEqual(main_interactive.main(
                    ["main_interactive.py", str(universal), "interactive", "--host", "h"]), 0)
            self.assertEqual(main_interactive.main(["main_interactive.py"]), 124)
        self.assertIn("no such file", out.getvalue())
        self.assertEqual(ran.call_args.kwargs, {"init": None, "host": "h"})
