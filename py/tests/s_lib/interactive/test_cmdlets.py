#SPDX:MIT
"""Test loading cmdlets, binding their arguments, and their command lines."""
import sys

from surf_scoter_lib.err import ConfigErr
from surf_scoter_lib.interactive.cmdlets import (
    CmdletErr,
    Kind,
    Mode,
    bind_args,
    command_line,
    load_cmdlets,
    substitute,
)
from surf_scoter_lib.interactive.lexer import split_line

from .helper import InteractiveCase

LISTEN = {
    "runs": {"exec": ["ssh", "-L", "{x:host-port}:127.0.0.1:{x:container-port}", "{x:container-host}"]},
    "values": {"description": "Forward a port.", "help": "Usage: listen", "mode": "background"},
    "value-lists": {"arguments": ["host-port", "container-port"]},
}


class LoadTest(InteractiveCase):
    """`load_cmdlets`."""

    def test_host_command(self) -> None:
        """A `runs: exec` cmdlet, with its settings and defaults."""
        cmdlets, warnings = load_cmdlets(self.config({"listen": LISTEN, "fg": {"runs": {"exec": ["true"]}}}), ["help"])
        self.assertEqual(warnings, [])
        listen = cmdlets["listen"]
        self.assertEqual(listen.kind, Kind.HOST_COMMAND)
        self.assertEqual(listen.mode, Mode.BACKGROUND)
        self.assertEqual(listen.arguments, ("host-port", "container-port"))
        self.assertEqual(listen.placeholders, {"host-port", "container-port", "container-host"})
        self.assertEqual((listen.description, listen.help), ("Forward a port.", "Usage: listen"))
        self.assertEqual((listen.stop_signal, listen.stop_timeout_seconds, listen.has_kill), ("TERM", 5, False))
        self.assertEqual(cmdlets["fg"].mode, Mode.FOREGROUND)

    def test_sub_command(self) -> None:
        """A `values: sub-command` cmdlet."""
        cmdlets, warnings = load_cmdlets(self.config({"run": {
            "runs": {"args": ["--host", "{x:container-host}"]},
            "values": {"sub-command": "run", "mode": "background", "stop-signal": "int",
                       "stop-timeout-seconds": 300},
        }}), [])
        self.assertEqual(warnings, [])
        run = cmdlets["run"]
        self.assertEqual((run.kind, run.sub_command, run.stop_signal, run.stop_timeout_seconds),
                         (Kind.SUB_COMMAND, "run", "INT", 300))

    def test_skipped(self) -> None:
        """Sections that aren't cmdlets are skipped, each with why."""
        for section, message in [
            ({}, "one of `runs: exec` or `values: sub-command`"),
            ({"runs": {"exec": ["a"]}, "values": {"sub-command": "run"}}, "one of"),
            ({"runs": {"exec": None}}, "program wasn't found"),
            ({"values": {"sub-command": "../x"}}, "isn't a sub-command name"),
            ({"runs": {"exec": ["a"], "args": ["b"]}}, "only for a `values: sub-command`"),
            ({"runs": {"exec": ["a"]}, "values": {"mode": "later"}}, "isn't `foreground` or `background`"),
            ({"runs": {"exec": ["a"]}, "values": {"stop-signal": "USR1"}}, "isn't one of"),
            ({"runs": {"exec": ["a"]}, "values": {"stop-timeout-seconds": -1}}, "can't be negative"),
            ({"runs": {"exec": ["a"]}, "values": {"stop-timeout-seconds": "5"}}, "expected int"),
            ({"values": {"sub-command": "run"}, "value-lists": {"arguments": ["a"]}}, "only for a `runs: exec`"),
            ({"runs": {"exec": ["a"]}, "value-lists": {"arguments": ["container-host"]}}, "built-in value's name"),
            ({"runs": {"exec": ["a"]}, "value-lists": {"arguments": ["a b"]}}, "isn't an argument name"),
            ({"runs": {"exec": ["a"]}, "value-lists": {"arguments": ["a", "a"]}}, "twice"),
            ({"runs": {"exec": ["a", "{x:pid}"]}}, "only for `runs: kill`"),
        ]:
            with self.subTest(section=section):
                cmdlets, warnings = load_cmdlets(self.config({"bad": section}), [])
                self.assertEqual(cmdlets, {})
                self.assertEqual(len(warnings), 1)
                self.assertIn(message, warnings[0])
                self.assertIn("`bad-cmdlet`", warnings[0])

    def test_names(self) -> None:
        """A built-in's name, or none at all, is skipped; other sections are no cmdlets."""
        cmdlets, warnings = load_cmdlets(self.config({"kill": LISTEN, "": LISTEN}), ["kill"])
        self.assertEqual(cmdlets, {})
        self.assertEqual(len(warnings), 2)
        self.assertIn("`kill` is a built-in command", warnings[0] + warnings[1])
        self.assertIn("needs a name", warnings[0] + warnings[1])


class BindTest(InteractiveCase):
    """`bind_args`, `substitute`, and `command_line`."""

    def setUp(self) -> None:
        super().setUp()
        cmdlets, _ = load_cmdlets(self.config({"listen": LISTEN, "echo": {
            "runs": {"args": ["--project", "{x:project-dir}"]}, "values": {"sub-command": "echo"},
        }}), [])
        self.listen = cmdlets["listen"]
        self.echo = cmdlets["echo"]

    def bind(self, line: str) -> dict[str, str]:
        return bind_args(self.listen, split_line(line, {"V": "x=y"}))

    def test_bind(self) -> None:
        """Positional, named, and escaped arguments."""
        for line, bound in [
            ("", {}),
            ("1 2", {"host-port": "1", "container-port": "2"}),
            ("1", {"host-port": "1"}),
            ("host-port=1 container-port=2", {"host-port": "1", "container-port": "2"}),
            ("host-port=1 2", {"host-port": "1", "container-port": "2"}),
            ("2 host-port=1", {"host-port": "1", "container-port": "2"}),
            ("container-port=2 1", {"host-port": "1", "container-port": "2"}),
            ("=a=b c", {"host-port": "a=b", "container-port": "c"}),
            ("'a=b' $V", {"host-port": "a=b", "container-port": "x=y"}),
            ("--x=1", {"host-port": "--x=1"}),
            ("host-port=", {"host-port": ""}),
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.bind(line), bound)

    def test_bind_errors(self) -> None:
        """Too many, unknown, reserved, and repeated arguments."""
        for line, message in [
            ("1 2 3", "takes 2 argument(s)"),
            ("host-port=1 2 3", "takes 2 argument(s)"),
            ("other=1", "takes no `other`"),
            ("container-host=x", "is a built-in value"),
            ("host-port=1 host-port=2", "given twice"),
        ]:
            with self.subTest(line=line), self.assertRaises(CmdletErr) as caught:
                self.bind(line)
            self.assertIn(message, str(caught.exception))

    def test_substitute(self) -> None:
        """One pass, within arguments; a missing value is an error."""
        self.assertEqual(
            substitute(["{x:a}:{x:b}", "{x:a}", "plain"], {"a": "{x:b}", "b": "2"}),
            ["{x:b}:2", "{x:b}", "plain"],
        )
        with self.assertRaises(CmdletErr) as caught:
            substitute(["{x:a}", "{x:b}"], {})
        self.assertIn("`{x:a}`, `{x:b}`", str(caught.exception))

    def test_host_command_line(self) -> None:
        """A host command's `runs: exec`, filled in."""
        values = {"host-port": "1", "container-port": "2", "container-host": "h"}
        self.assertEqual(
            command_line(self.config({"listen": LISTEN}), self.listen, [], values, "/suc"),
            ["ssh", "-L", "1:127.0.0.1:2", "h"],
        )

    def test_sub_command_line(self) -> None:
        """The distribution's script and the SUC, then `runs: args`, then the words typed, as they are."""
        config = self.config({"echo": {"runs": {"args": ["--project", "{x:project-dir}"]},
                                       "values": {"sub-command": "echo"}}})
        words = split_line("--flag a=b =c", {})
        self.assertEqual(
            command_line(config, self.echo, words, {"project-dir": "/p"}, "/suc"),
            [sys.executable, str(self.bin / "main_echo.py"), "/suc", "echo", "--project", "/p",
             "--flag", "a=b", "=c"],
        )

    def test_no_such_sub_command(self) -> None:
        """A sub-command the distribution doesn't have."""
        cmdlets, _ = load_cmdlets(self.config({"nope": {"values": {"sub-command": "nope"}}}), [])
        with self.assertRaises(ConfigErr):
            command_line(self.config(), cmdlets["nope"], [], {}, "/suc")
