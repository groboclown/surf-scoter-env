#SPDX:MIT
"""The interactive shell's cmdlets: the setup's `NAME-cmdlet` sections.

A cmdlet is one of two kinds:

* a host command: `runs: exec`, with `{x:NAME}` filled in from the
  arguments typed (`value-lists: arguments` names the positional ones) and
  the built-in values (`env_values`);
* a sub-command: `values: sub-command` names a Surf Scoter sub-command,
  which runs with the session's universal configuration file, given
  `runs: args` (if any) and then the words typed, as they are.

Either runs in the foreground (`values: mode`, the default), or as a
background job, stopped with `values: stop-signal` (or its own
`runs: kill`) and given `values: stop-timeout-seconds` to end.
"""
import enum
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from .. import jdata, subcommand
from ..err import SurfScoterErr
from ..user_config import UserConfig
from .env_values import KILL_ONLY, RESERVED
from .lexer import Word

CMDLET_SUFFIX = "-cmdlet"
EXEC_RUN = "exec"
KILL_RUN = "kill"
ARGS_RUN = "args"
SUB_COMMAND_KEY = "sub-command"
# The signals a background job can be stopped with (`values: stop-signal`).
STOP_SIGNALS = ("TERM", "INT", "HUP", "KILL")
DEFAULT_STOP_SIGNAL = "TERM"
DEFAULT_STOP_TIMEOUT_SECONDS = 5
# A cmdlet's argument name, as `name=value` gives it.
ARG_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
# A sub-command's name: `main_NAME.py` in the distribution's bin directory.
SUB_COMMAND_NAME = re.compile(r"[a-z][a-z0-9-]*")
PLACEHOLDER = re.compile(r"\{x:([^}]*)\}")


class CmdletErr(SurfScoterErr):
    """A cmdlet that can't be loaded, or a call to one that can't be run."""


class Kind(enum.Enum):
    """What a cmdlet runs."""

    HOST_COMMAND = "host command"
    SUB_COMMAND = "sub-command"


class Mode(enum.Enum):
    """How a cmdlet runs: the shell waits for it, or it's a background job."""

    FOREGROUND = "foreground"
    BACKGROUND = "background"


@dataclass(frozen=True)
class Cmdlet:
    """One cmdlet, as its setup section declares it."""

    name: str
    section: str
    kind: Kind
    mode: Mode
    description: str
    help: str
    # The positional arguments' names, in order.
    arguments: tuple[str, ...]
    # The `{x:NAME}` names its commands use.
    placeholders: frozenset[str]
    sub_command: str | None
    stop_signal: str
    stop_timeout_seconds: int
    has_kill: bool

    def runs(self, config: UserConfig, run: str) -> list[str]:
        """The `runs` entry, its `{x:NAME}` still in place; empty when it has none."""
        return config.require_run(self.section, run) if config.has_run(self.section, run) else []


def placeholders(args: Iterable[str]) -> set[str]:
    """The `{x:NAME}` names in `args`."""
    return {name for arg in args for name in PLACEHOLDER.findall(arg)}


def substitute(args: Sequence[str], values: Mapping[str, str]) -> list[str]:
    """`args` with each `{x:NAME}` replaced by `values[NAME]`, in one pass.

    A value is never read again, so a typed value holding `{x:...}` stays as
    it is.  A name without a value is a `CmdletErr`.
    """
    missing = sorted(placeholders(args) - set(values))
    if missing:
        raise CmdletErr("no value for " + ", ".join(f"`{{x:{name}}}`" for name in missing))
    return [PLACEHOLDER.sub(lambda m: values[m.group(1)], arg) for arg in args]


def load_cmdlets(config: UserConfig, taken: Collection[str]) -> tuple[dict[str, Cmdlet], list[str]]:
    """The setup's cmdlets by name, and a warning for each section that isn't one.

    `taken` are the shell's built-in commands, which a cmdlet can't replace.
    """
    cmdlets: dict[str, Cmdlet] = {}
    warnings: list[str] = []
    for path in jdata.find_dict_keys(config.raw(), "resolved"):
        section = str(path[-1])
        if not section.endswith(CMDLET_SUFFIX):
            continue
        name = section[:-len(CMDLET_SUFFIX)]
        if name in taken:
            warnings.append(f"`{section}`: `{name}` is a built-in command; this cmdlet is skipped.")
            continue
        try:
            cmdlets[name] = _load(config, name, section)
        except SurfScoterErr as err:
            warnings.append(f"`{section}`: {err}; this cmdlet is skipped.")
    return cmdlets, warnings


def _load(config: UserConfig, name: str, section: str) -> Cmdlet:
    if not name:
        raise CmdletErr("a cmdlet needs a name before `-cmdlet`")
    runs = jdata.find_dict(config.raw(), "resolved", section, "runs") or {}
    sub_command = config.optional_value(section, SUB_COMMAND_KEY)
    if EXEC_RUN in runs and runs[EXEC_RUN] is None:
        raise CmdletErr("`runs: exec` has no command: its program wasn't found")
    if (EXEC_RUN in runs) == (sub_command is not None):
        raise CmdletErr("give it one of `runs: exec` or `values: sub-command`")
    if sub_command is not None and not SUB_COMMAND_NAME.fullmatch(sub_command):
        raise CmdletErr(f"`values: sub-command`: {sub_command!a} isn't a sub-command name")
    if sub_command is None and ARGS_RUN in runs:
        raise CmdletErr("`runs: args` is only for a `values: sub-command`")
    mode_text = config.optional_value(section, "mode") or Mode.FOREGROUND.value
    try:
        mode = Mode(mode_text)
    except ValueError:
        raise CmdletErr(f"`values: mode`: {mode_text!a} isn't `foreground` or `background`") from None
    stop_signal = (config.optional_value(section, "stop-signal") or DEFAULT_STOP_SIGNAL).upper()
    if stop_signal not in STOP_SIGNALS:
        raise CmdletErr(f"`values: stop-signal`: {stop_signal!a} isn't one of {', '.join(STOP_SIGNALS)}")
    timeout = config.optional_int_value(section, "stop-timeout-seconds")
    if timeout is not None and timeout < 0:
        raise CmdletErr("`values: stop-timeout-seconds` can't be negative")
    arguments = tuple(config.value_list(section, "arguments"))
    if sub_command is not None and arguments:
        raise CmdletErr("`value-lists: arguments` is only for a `runs: exec`: a sub-command takes the words typed")
    for arg in arguments:
        if arg in RESERVED:
            raise CmdletErr(f"`value-lists: arguments`: `{arg}` is a built-in value's name")
        if not ARG_NAME.fullmatch(arg):
            raise CmdletErr(f"`value-lists: arguments`: {arg!a} isn't an argument name")
    if len(set(arguments)) != len(arguments):
        raise CmdletErr("`value-lists: arguments` names one argument twice")
    used = placeholders(
        arg for run in (EXEC_RUN, ARGS_RUN, KILL_RUN) if config.has_run(section, run)
        for arg in config.require_run(section, run)
    )
    exec_used = placeholders(
        arg for run in (EXEC_RUN, ARGS_RUN) if config.has_run(section, run)
        for arg in config.require_run(section, run)
    )
    if exec_used & KILL_ONLY:
        raise CmdletErr(f"`{{x:{min(exec_used & KILL_ONLY)}}}` is only for `runs: kill`")
    return Cmdlet(
        name=name,
        section=section,
        kind=Kind.HOST_COMMAND if sub_command is None else Kind.SUB_COMMAND,
        mode=mode,
        description=config.optional_value(section, "description") or "",
        help=config.optional_value(section, "help") or "",
        arguments=arguments,
        placeholders=frozenset(used),
        sub_command=sub_command,
        stop_signal=stop_signal,
        stop_timeout_seconds=DEFAULT_STOP_TIMEOUT_SECONDS if timeout is None else timeout,
        has_kill=config.has_run(section, KILL_RUN),
    )


def bind_args(cmdlet: Cmdlet, words: Sequence[Word]) -> dict[str, str]:
    """The values the typed `words` give a host command's `{x:NAME}`.

    A word `name=value`, with its `=` typed plainly, gives `name`; the rest
    fill the `arguments` not named, in order.  A plainly typed `=` at the
    start of a word is dropped (`=a=b` is the positional `a=b`).
    """
    named: dict[str, str] = {}
    positional: list[str] = []
    for word in words:
        at = word.typed_equals()
        if at > 0 and ARG_NAME.fullmatch(word.text[:at]):
            name = word.text[:at]
            if name in RESERVED:
                raise CmdletErr(f"`{name}` is a built-in value; it can't be given")
            if name not in cmdlet.arguments and name not in cmdlet.placeholders:
                raise CmdletErr(f"`{cmdlet.name}` takes no `{name}`")
            if name in named:
                raise CmdletErr(f"`{name}` is given twice")
            named[name] = word.text[at + 1:]
            continue
        positional.append(word.text[1:] if at == 0 else word.text)
    unnamed = [a for a in cmdlet.arguments if a not in named]
    if len(positional) > len(unnamed):
        raise CmdletErr(
            f"`{cmdlet.name}` takes {len(cmdlet.arguments)} argument(s) "
            f"({' '.join(cmdlet.arguments) or 'none'}); {len(positional) + len(named)} given"
        )
    return {**named, **dict(zip(unnamed, positional, strict=False))}


def command_line(
    config: UserConfig, cmdlet: Cmdlet, words: Sequence[Word], values: Mapping[str, str], suc_file: str,
) -> list[str]:
    """The command the cmdlet runs, given the words typed and every `{x:NAME}` value.

    For a host command, `values` must hold the bound arguments too.
    """
    if cmdlet.sub_command is None:
        return substitute(cmdlet.runs(config, EXEC_RUN), values)
    return [
        *subcommand.command(config, cmdlet.sub_command, suc_file),
        *substitute(cmdlet.runs(config, ARGS_RUN), values),
        *(word.text for word in words),
    ]
