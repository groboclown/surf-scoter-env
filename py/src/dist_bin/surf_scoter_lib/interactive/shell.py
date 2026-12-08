#SPDX:MIT
"""The interactive shell: reading lines, and running built-ins and cmdlets.

Lines come from the `--init` file, if any, and then from the standard input:
with a prompt (and line editing) at a terminal, or read as they are from a
pipe or a file, which ends the session at its end.  Whichever way the session
ends (`exit`, the end of the input, SIGTERM or SIGHUP), its background jobs
are stopped first.
"""
import contextlib
import os
import shlex
import signal
import subprocess  # nosec: B404  # The user's own cmdlets, from their setup.
import sys
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from .. import log
from ..argutil import can_ask
from ..err import ConfigErr, SurfScoterErr
from ..subcommand import suc_file
from ..user_config import UserConfig
from .cmdlets import (
    ARGS_RUN,
    EXEC_RUN,
    KILL_RUN,
    Cmdlet,
    CmdletErr,
    Kind,
    Mode,
    bind_args,
    command_line,
    load_cmdlets,
    substitute,
)
from .cmdlets import placeholders as placeholders_in
from .env_values import JOB_ID, KILL_ONLY, PID, RESERVED, UNIVERSAL, EnvValueErr, env_values, wait_env
from .jobs import IS_POSIX, JobTable, Output, shell_code
from .lexer import VAR_NAME, LexErr, Word, split_line

PROMPT = "scoter> "
# Exit codes, as a shell gives them.
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_CANNOT_RUN = 126
EXIT_UNKNOWN = 127
EXIT_INTERRUPTED = 130
DEFAULT_WAIT_ENV_SECONDS = 300.0
# The signals that end the session (and so stop its jobs) rather than the process alone.
EXIT_SIGNALS = ("SIGTERM", "SIGHUP")

# The built-in commands: their usage, and what they do.
BUILTINS: dict[str, tuple[str, str]] = {
    "help": ("help [NAME]", "List the commands, or show one command's help."),
    "exit": ("exit", "Stop every background job, and end the session (as the end of the input does)."),
    "list-vars": ("list-vars", "List the variables that are set (`NAME=VALUE` sets one)."),
    "ifz": ("ifz VALUE COMMAND [ARG ...]", "Run the command when VALUE is 0, such as `ifz $? ...`."),
    "ifn": ("ifn VALUE COMMAND [ARG ...]", "Run the command when VALUE isn't 0."),
    "list-jobs": ("list-jobs", "List the background jobs."),
    "log-level": ("log-level error|warn|info|verbose|debug|trace", "Set the current logging level."),
    "kill": ("kill JOB-ID", "Stop a background job; `kill $!` stops the last one started."),
    "wait-env": (
        "wait-env [SECONDS]",
        "Wait for the dev environment's container to run (at most 300 seconds unless given).",
    ),
}


@dataclass(frozen=True)
class Line:
    """A line to run, and where it came from: a file and line number, or None for the input."""

    text: str
    origin: str | None = None
    number: int = 0


def file_lines(path: Path) -> Iterator[Line]:
    """The lines of the file at `path`."""
    with open(path, encoding="utf-8") as inp:
        for number, text in enumerate(inp, 1):
            yield Line(text.rstrip("\r\n"), str(path), number)


def stream_lines(stream: Iterable[str]) -> Iterator[Line]:
    """The lines of `stream`, read as they are (no prompt)."""
    for text in stream:
        yield Line(text.rstrip("\r\n"))


def prompt_lines(output: Output) -> Iterator[Line]:
    """The lines the user types at the prompt, until the end of the input.

    Ctrl-C at the prompt drops the line being typed; it doesn't end the session.
    """
    # Note: this skips the use of the 'log' module.  For the purposes of the
    #       interactive shell, that's fine.  Future People may disagree, and can
    #       come up with an alternative approach.
    while True:
        try:
            text = input(PROMPT)
        except EOFError:
            output.say("")
            return
        except KeyboardInterrupt:
            output.say("")
            continue
        yield Line(text)


class Session:
    """An interactive session: its variables, cmdlets and jobs."""

    def __init__(
        self, config: UserConfig, *, host: str | None, universal_file: str, output: Output | None = None,
    ) -> None:
        self.config = config
        self.host = host
        self.universal_file = universal_file
        self.output = output or Output()
        self.jobs = JobTable(self.output)
        self.variables: dict[str, str] = {"?": str(EXIT_OK)}
        self.done = False
        self._where = ""
        self._builtins: dict[str, Callable[[Sequence[Word]], int | None]] = {
            "help": self._help,
            "exit": self._exit,
            "list-vars": self._list_vars,
            "ifz": lambda args: self._if(args, zero=True),
            "ifn": lambda args: self._if(args, zero=False),
            "list-jobs": self._list_jobs,
            "log-level": self._log_level,
            "kill": self._kill,
            "wait-env": self._wait_env,
        }
        self.cmdlets, warnings = load_cmdlets(config, self._builtins)
        for warning in warnings:
            self.output.warn(warning)

    # -- Reading and running lines

    def run(self, sources: Iterable[Iterator[Line]], *, catch_interrupt: bool) -> None:
        """Run the lines of each source in turn, until one ends the session.

        With `catch_interrupt` (at a terminal), Ctrl-C stops the line running,
        not the session.
        """
        for source in sources:
            while not self.done:
                self.jobs.poll()
                line = next(source, None)
                if line is None:
                    break
                try:
                    self.run_line(line)
                except KeyboardInterrupt:
                    if not catch_interrupt:
                        raise
                    self.output.say("")
                    self.variables["?"] = str(EXIT_INTERRUPTED)
            if self.done:
                return

    def run_line(self, line: Line) -> None:
        """Run one line, setting `$?` (unless the line only tested it)."""
        self._where = f"{line.origin}:{line.number}: " if line.origin else ""
        try:
            words = split_line(line.text, self.variables)
        except LexErr as err:
            self._error(str(err))
            self.variables["?"] = str(EXIT_USAGE)
            return
        if not words:
            return
        code = self.run_words(words)
        if code is not None:
            self.variables["?"] = str(code)

    def run_words(self, words: Sequence[Word]) -> int | None:
        """Run the command the words give: an assignment, a built-in, or a cmdlet."""
        assignments = [_assignment(word) for word in words]
        if assignments[0] is not None:
            if any(a is None for a in assignments):
                self._error("a line that sets variables (`NAME=VALUE`) can't also run a command")
                return EXIT_USAGE
            for name, value in (a for a in assignments if a is not None):
                self.variables[name] = value
            return EXIT_OK
        name = words[0].text
        builtin = self._builtins.get(name)
        if builtin is not None:
            return builtin(words[1:])
        cmdlet = self.cmdlets.get(name)
        if cmdlet is not None:
            return self._run_cmdlet(cmdlet, words[1:])
        self._error(f"`{name}`: unknown command; `help` lists them")
        return EXIT_UNKNOWN

    def _error(self, text: str) -> None:
        self.output.warn(self._where + text)

    # -- Cmdlets

    def _run_cmdlet(self, cmdlet: Cmdlet, words: Sequence[Word]) -> int:
        try:
            values = {UNIVERSAL: self.universal_file}
            if cmdlet.kind == Kind.HOST_COMMAND:
                values.update(bind_args(cmdlet, words))
            unset = sorted(self._run_placeholders(cmdlet) - set(values) - RESERVED)
            if unset:
                raise CmdletErr("no value for " + ", ".join(f"`{{x:{name}}}`" for name in unset))
            kill_template = cmdlet.runs(self.config, KILL_RUN) if cmdlet.has_kill else []
            unset = sorted(placeholders_in(kill_template) - set(values) - RESERVED)
            if unset:
                raise CmdletErr("its `runs: kill` has no value for " + ", ".join(f"`{{x:{n}}}`" for n in unset))
        except CmdletErr as err:
            self._error(f"{cmdlet.name}: {err}")
            return EXIT_USAGE
        try:
            values.update(env_values(self.config, self.host, cmdlet.placeholders - set(values)))
        except (EnvValueErr, SurfScoterErr, OSError) as err:
            if str(err):
                self._error(f"{cmdlet.name}: {err}")
            return EXIT_FAILED
        try:
            argv = command_line(self.config, cmdlet, words, values, self.universal_file)
        except (CmdletErr, ConfigErr) as err:
            self._error(f"{cmdlet.name}: {err}")
            return EXIT_CANNOT_RUN
        env = self.config.command_env(cmdlet.section) if cmdlet.kind == Kind.HOST_COMMAND else dict(os.environ)
        if cmdlet.mode == Mode.FOREGROUND:
            return self._foreground(cmdlet, argv, env)
        try:
            job = self.jobs.start(cmdlet, argv, env)
        except OSError as err:
            self._error(f"{cmdlet.name}: couldn't start it: {err}")
            return EXIT_CANNOT_RUN
        if kill_template:
            job.stop_argv = substitute(kill_template, {**values, PID: str(job.pid), JOB_ID: str(job.job_id)})
        self.variables["!"] = str(job.job_id)
        return EXIT_OK

    def _run_placeholders(self, cmdlet: Cmdlet) -> set[str]:
        """The `{x:NAME}` names the cmdlet's command needs (not its `runs: kill`)."""
        runs = (EXEC_RUN,) if cmdlet.kind == Kind.HOST_COMMAND else (ARGS_RUN,)
        return placeholders_in(arg for run in runs for arg in cmdlet.runs(self.config, run)) - KILL_ONLY

    def _foreground(self, cmdlet: Cmdlet, argv: list[str], env: dict[str, str]) -> int:
        """Run the command with the terminal, and wait for it: Ctrl-C reaches it, not the shell."""
        with contextlib.suppress(OSError, ValueError):
            sys.stdout.flush()
        try:
            proc = subprocess.Popen(argv, env=env, shell=False)  # nosec: B603  # The user's cmdlet, a list.
        except OSError as err:
            self._error(f"{cmdlet.name}: couldn't start it: {err}")
            return EXIT_CANNOT_RUN
        try:
            while True:
                try:
                    return shell_code(proc.wait())
                except KeyboardInterrupt:
                    # It got the Ctrl-C too (it's in the same process group).
                    continue
        except BaseException:
            proc.kill()
            proc.wait()
            raise

    # -- Built-ins

    def _help(self, args: Sequence[Word]) -> int:
        if len(args) > 1:
            self._error("usage: " + BUILTINS["help"][0])
            return EXIT_USAGE
        if not args:
            self.output.say("Built-in commands:")
            for usage, summary in BUILTINS.values():
                self.output.say(f"  {usage:<28} {summary}")
            self.output.say(f"  {'NAME=VALUE ...':<28} Set variables, for `$NAME` or `${{NAME}}`.")
            if self.cmdlets:
                self.output.say("Cmdlets (your setup's `NAME-cmdlet` sections):")
                for name in sorted(self.cmdlets):
                    self.output.say(f"  {name:<28} {self.cmdlets[name].description}".rstrip())
            return EXIT_OK
        name = args[0].text
        if name in BUILTINS:
            usage, summary = BUILTINS[name]
            self.output.say(f"Usage: {usage}\n{summary}")
            return EXIT_OK
        cmdlet = self.cmdlets.get(name)
        if cmdlet is None:
            self._error(f"`{name}`: unknown command; `help` lists them")
            return EXIT_FAILED
        self.output.say((cmdlet.help or cmdlet.description or f"`{name}` has no help.").rstrip("\n"))
        how = "a background job" if cmdlet.mode == Mode.BACKGROUND else "in the foreground"
        if cmdlet.kind == Kind.SUB_COMMAND:
            self.output.say(f"(Runs `scoter {cmdlet.sub_command}` {how}, with the words given.)")
        else:
            given = " ".join(cmdlet.arguments) or "none"
            self.output.say(f"(Runs {how}; arguments: {given}.)")
        return EXIT_OK

    def _exit(self, args: Sequence[Word]) -> int:
        if args:
            self._error("usage: " + BUILTINS["exit"][0])
            return EXIT_USAGE
        self.done = True
        return EXIT_OK

    def _list_vars(self, args: Sequence[Word]) -> int:
        if args:
            self._error("usage: " + BUILTINS["list-vars"][0])
            return EXIT_USAGE
        for name in sorted(self.variables, key=lambda n: (VAR_NAME.fullmatch(n) is not None, n)):
            self.output.say(f"{name}={shlex.quote(self.variables[name])}")
        return EXIT_OK

    def _if(self, args: Sequence[Word], *, zero: bool) -> int | None:
        if len(args) < 2:
            self._error("usage: " + BUILTINS["ifz" if zero else "ifn"][0])
            return EXIT_USAGE
        if _is_zero(args[0].text) != zero:
            # Skipped: `$?` stays as it was.
            return None
        return self.run_words(args[1:])

    def _list_jobs(self, args: Sequence[Word]) -> int:
        if args:
            self._error("usage: " + BUILTINS["list-jobs"][0])
            return EXIT_USAGE
        self.jobs.poll()
        for job in self.jobs.jobs.values():
            command = " ".join(shlex.quote(a) for a in job.argv)
            self.output.say(f"[{job.job_id}] {job.describe():<16} pid {job.pid:<8} {job.cmdlet.name}: {command}")
        if not self.jobs.jobs:
            self.output.say("No background jobs.")
        self.jobs.prune()
        return EXIT_OK

    def _log_level(self, args: Sequence[Word]) -> int:
        if len(args) != 1:
            self._error("usage: " + BUILTINS["log-level"][0])
            return EXIT_USAGE
        level = args[0].text.lower()
        if level in ("silent", "error", "err", "e"):
            log.set_level(log.NOTICE)
        elif level in ("quiet", "q", "warning", "warn", "w"):
            log.set_level(log.WARNING)
        elif level in ("info", "i"):
            log.set_level(log.INFO)
        elif level in ("verbose", "v"):
            log.set_level(log.VERBOSE)
        elif level in ("debug", "d"):
            log.set_level(log.USER_DEBUG)
        elif level in ("trace", "t"):
            log.set_level(log.CONTRIB_DEBUG)
        else:
            self._error("usage: " + BUILTINS["log-level"][0])
            return EXIT_FAILED
        return EXIT_OK

    def _kill(self, args: Sequence[Word]) -> int:
        if len(args) != 1:
            self._error("usage: " + BUILTINS["kill"][0])
            return EXIT_USAGE
        try:
            job_id = int(args[0].text)
        except ValueError:
            self._error(f"kill: {args[0].text!a} isn't a job id")
            return EXIT_USAGE
        if self.jobs.stop(job_id) is None:
            self._error(f"kill: there's no job {job_id}")
            return EXIT_FAILED
        return EXIT_OK

    def _wait_env(self, args: Sequence[Word]) -> int:
        if len(args) > 1:
            self._error("usage: " + BUILTINS["wait-env"][0])
            return EXIT_USAGE
        try:
            seconds = float(args[0].text) if args else DEFAULT_WAIT_ENV_SECONDS
        except ValueError:
            self._error(f"wait-env: {args[0].text!a} isn't a number of seconds")
            return EXIT_USAGE
        try:
            return wait_env(self.config, self.host, seconds)
        except KeyboardInterrupt:
            self.output.say("Stopped waiting.")
            return EXIT_INTERRUPTED
        except (OSError, SurfScoterErr, subprocess.SubprocessError) as err:
            self._error(f"wait-env: {err}")
            return EXIT_FAILED


def _assignment(word: Word) -> tuple[str, str] | None:
    """The variable a typed `NAME=VALUE` sets, and its value; None for any other word."""
    at = word.typed_equals()
    if at > 0 and VAR_NAME.fullmatch(word.text[:at]):
        return word.text[:at], word.text[at + 1:]
    return None


def _is_zero(text: str) -> bool:
    try:
        return int(text) == 0
    except ValueError:
        return False


def run_interactive(config: UserConfig, *, init: Path | None, host: str | None) -> int:
    """Run the session: the `init` file's lines, then the standard input's; an exit code."""
    at_terminal = can_ask()
    with suc_file(config) as universal:
        session = Session(config, host=host, universal_file=universal)
        sources: list[Iterator[Line]] = []
        if init is not None:
            sources.append(file_lines(init))
        if at_terminal:
            _line_editing(session)
            sources.append(prompt_lines(session.output))
        else:
            sources.append(stream_lines(sys.stdin))
        code = EXIT_OK
        old = _set_exit_signals(_end_session)
        try:
            session.run(sources, catch_interrupt=at_terminal)
        except OSError as err:
            session.output.warn(f"Couldn't read the commands: {err}")
            code = EXIT_FAILED
        except KeyboardInterrupt:
            code = EXIT_INTERRUPTED
        finally:
            # Stopping the jobs mustn't be cut short by another signal.
            _set_exit_signals(signal.SIG_IGN)
            try:
                session.jobs.stop_all()
            finally:
                for sig, handler in old.items():
                    signal.signal(sig, handler)
    return code


def _end_session(signum: int, _frame: object) -> None:
    """End the session on SIGTERM or SIGHUP, so its jobs are stopped too.

    A terminal that closes sends SIGHUP; the jobs, in sessions of their own,
    wouldn't get it.
    """
    raise SystemExit(128 + signum)


def _set_exit_signals(handler: Callable[[int, object], None] | int) -> dict[int, object]:
    """Handle SIGTERM and SIGHUP with `handler`; the handlers they had."""
    if not IS_POSIX or threading.current_thread() is not threading.main_thread():  # pragma: no cover
        return {}
    return {
        sig: signal.signal(sig, handler)  # type: ignore[arg-type]  # A handler, or SIG_IGN.
        for sig in (getattr(signal, name) for name in EXIT_SIGNALS)
    }


def _line_editing(session: Session) -> None:  # pragma: no cover  # Only at a terminal.
    """Line editing and history at the prompt, with the command names completed, where Python has it."""
    try:
        import readline  # Only at a terminal: it changes how `input` reads.
    except ImportError:
        return
    names = sorted([*BUILTINS, *session.cmdlets])

    def complete(text: str, state: int) -> str | None:
        if readline.get_begidx() != 0:
            return None
        found = [name + " " for name in names if name.startswith(text)]
        return found[state] if state < len(found) else None

    readline.set_completer(complete)
    readline.set_completer_delims(" \t")
    readline.parse_and_bind("tab: complete")
