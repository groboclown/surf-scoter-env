#SPDX:MIT
"""Common output handling routines.

All "print" to stdout or stderr should route through these functions.
"""
import sys
import traceback
from collections.abc import Callable, Iterable, Sequence
from typing import Literal, NamedTuple, TextIO

LogLevel = Literal[0, 1, 2, 3, 4, 5, 6, 7]

FATAL: LogLevel = 0
NOTICE: LogLevel = 1
ERROR: LogLevel = 2
WARNING: LogLevel = 3
INFO: LogLevel = 4
VERBOSE: LogLevel = 5
USER_DEBUG: LogLevel = 6
CONTRIB_DEBUG: LogLevel = 7  # Equivalent to tracing level.

OutputStyle = Literal["ansi", "plain"]
ANSI_STYLE: OutputStyle = "ansi"
PLAIN_STYLE: OutputStyle = "plain"


LEVEL: list[LogLevel] = [INFO]
STYLE: list[OutputStyle] = [PLAIN_STYLE]
_PREV_SUBJECT: list[str] = [""]

# Where the output goes.  Tests (and, eventually, log redirection) swap these
# with `set_streams`.
STD_OUT: list[TextIO] = [sys.stdout]
ERR_OUT: list[TextIO] = [sys.stderr]

# A bit of text.
Bit = str | bytes

# Turns an exception into its description for the user.
Describe = Callable[[BaseException], str]


class Format(NamedTuple):
    """Format to apply to text.

    The 'style' value, if set, can contain the values:
        * 'i' - italics
        * 'b' - boldface
        * 'u' - underline
    """
    fg: str | None  # foreground color
    bg: str | None  # background color
    style: str | None  # contains 'i'


class Formatted(NamedTuple):
    """A block of formatted text."""
    text: Bit
    fmt: Format | None

    @staticmethod
    def new(text: Bit) -> "Formatted":
        """Create a new formatted value."""
        return Formatted(text=text, fmt=None)

    def bold(self) -> "Formatted":
        """Make the formatted value boldface."""
        if self.fmt:
            if self.fmt.style:
                if "b" in self.fmt.style:
                    # Nothing to do
                    return self
                return Formatted(
                    text=self.text,
                    fmt=Format(fg=self.fmt.fg, bg=self.fmt.bg, style=self.fmt.style + "b"),
                )
            return Formatted(
                text=self.text,
                fmt=Format(fg=self.fmt.fg, bg=self.fmt.bg, style="b"),
            )
        return Formatted(
            text=self.text,
            fmt=Format(fg=None, bg=None, style="b"),
        )

    def __str__(self) -> str:
        """Return the text unformatted."""
        if isinstance(self.text, str):
            return self.text
        return self.text.decode("utf-8")


Text = Bit | Formatted | Sequence["Text"]


def format_text(text: Text) -> str:
    """Format the text for output.

    This obeys only the STYLE value.  Global setup need to determine the right
    tty and user options.
    """
    # Common, quick checks first.
    # These don't require formatting.
    if isinstance(text, str):
        return text
    if isinstance(text, bytes):
        return text.decode("utf-8")

    # Loop through the text in reverse order.

    if STYLE[0] != PLAIN_STYLE:
        raise NotImplementedError

    stack: list[Text] = [text]
    ret = ""
    while stack:
        part = stack.pop()
        if isinstance(part, str):
            ret = part + ret
            continue
        if isinstance(part, bytes):
            ret = part.decode("utf-8") + ret
            continue
        if isinstance(part, Formatted):
            # Plain style.  Ignore formatting.
            ret = str(part) + ret
            continue
        # Otherwise, it's a sequence type.
        stack.extend(part)
    return ret


def set_level(level: LogLevel) -> LogLevel:
    """Set the current log level, and return the old."""
    old = LEVEL[0]
    LEVEL[0] = level
    return old


def is_quiet() -> bool:
    """Return True if the log level is quiet or lower."""
    return LEVEL[0] <= WARNING


def set_style(style: OutputStyle) -> OutputStyle:
    """Set the current output style, and return the old."""
    old = STYLE[0]
    STYLE[0] = style
    return old


def set_streams(std_out: TextIO, err_out: TextIO) -> tuple[TextIO, TextIO]:
    """Set the standard output and error streams, and return the old pair."""
    old = (STD_OUT[0], ERR_OUT[0])
    STD_OUT[0] = std_out
    ERR_OUT[0] = err_out
    return old


def _with_err(text: str, err: BaseException | None, describe: Describe) -> str:
    """The text, with the error's description after it."""
    if err is None:
        return text
    if not text:
        return describe(err)
    return f"{text}: {describe(err)}"


def _with_err_text(text: Text, err: BaseException | None, describe: Describe) -> Text:
    """The (possibly formatted) text, with the error's description after it."""
    if err is None:
        return text
    if isinstance(text, (str, bytes)) and not text:
        return describe(err)
    return [text, ": ", describe(err)]


def _trace(err: BaseException | None) -> None:
    """At the debug level, the error's stack trace."""
    if err is not None and LEVEL[0] >= USER_DEBUG:
        print("".join(traceback.format_exception(err)).rstrip("\n"), file=ERR_OUT[0])


def notice(text: Text = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """An important user message they need to pay attention to."""
    if LEVEL[0] >= NOTICE:
        print(format_text(_with_err_text(text, err, describe)), file=ERR_OUT[0])
        _trace(err)


def progress(subject: str, detail: Text) -> None:
    """Output a progress description.

    Used to keep the user informed about what's happening.

    'subject' refers to the high level milestone activity, and
    the 'detail' gives information about the progress within in that
    milestone.
    """
    if LEVEL[0] >= WARNING and subject != _PREV_SUBJECT[0]:
        print(subject, file=ERR_OUT[0])
    _PREV_SUBJECT[0] = subject
    if LEVEL[0] >= INFO:
        print(format_text(detail), file=ERR_OUT[0])


def error(text: str = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """Output an error.

    Error has its own formatting, so the text can't be formatted.  With `err`,
    its description (from `describe`) follows the text, and at the debug
    level, its stack trace follows that.
    """
    if LEVEL[0] >= ERROR:
        print(_with_err(text, err, describe), file=ERR_OUT[0])
        _trace(err)


def warning(text: str = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """Output a warning.

    Warning has its own formatting, so the text can't be formatted.  With
    `err`, its description (from `describe`) follows the text, and at the
    debug level, its stack trace follows that.
    """
    if LEVEL[0] >= WARNING:
        print(_with_err(text, err, describe), file=ERR_OUT[0])
        _trace(err)


def out(text: Text = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """A stdout-level message to the user.

    This outputs in all but the most quiet scenarios.  While there's great uses
    for this, take care with it.  It can mix with 'required' text in unexpected
    ways.
    """
    if LEVEL[0] >= ERROR:
        print(format_text(_with_err_text(text, err, describe)), file=STD_OUT[0])
        _trace(err)


def detail(text: Text) -> None:
    """Report a bit of detail the user might want to know about.
    
    Outputs at verbose level.
    """
    if LEVEL[0] >= VERBOSE:
        print(format_text(text), file=ERR_OUT[0])


def required(text: str | bytes, *, flush: bool = False) -> None:
    """Send text required for user consumption.

    If a bit of code outputs something requested, such as
    "list output in json format", then use this.  It unconditionally
    outputs that text to stdout.  It doesn't perform style formatting,
    so the text can only be a string or bytes.
    """
    if isinstance(text, bytes):
        print(text.decode("utf-8"), file=STD_OUT[0], flush=flush)
    else:
        print(text, file=STD_OUT[0], flush=flush)


def required_raw(text: str | bytes) -> None:
    """Like `required`, but the text is written as it is, without an added line ending."""
    if isinstance(text, bytes):
        STD_OUT[0].write(text.decode("utf-8"))
    else:
        STD_OUT[0].write(text)


def required_lines_raw(lines: Iterable[str]) -> None:
    """Like `required_raw`, for lines that carry their own line endings."""
    STD_OUT[0].writelines(lines)


def ask(prompt: Text) -> str:
    """Ask the user a question at the terminal, and return the line they typed.

    The prompt goes to sys.stdout, as `input` does (see `argutil.can_ask`), and not
    to STD_OUT.  Without this, the underlying `input` implementation can lead to strange
    formatting issues, such as when used with some readline libraries.  As this also
    hard-codes the input read from sys.stdin, that's considered an acceptable trade-off.

    At the end of the input, or on an interrupt, it ends the prompt's line, then raises
    the `EOFError` or `KeyboardInterrupt` for the caller to handle.
    """
    try:
        return input(format_text(prompt))
    except (EOFError, KeyboardInterrupt):
        # Explicitly declare the sys.stdout for code reviewers.
        print(file=sys.stdout)
        raise


def ask_context(text: Text) -> None:
    """Text the user needs to answer the next `ask`.

    It goes to the same stream as the prompt, and the log level never hides it.
    """
    # Explicitly declare the sys.stdout for code reviewers.
    print(format_text(text), file=sys.stdout)


def info(text: Text = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """Output detailed information about what's going on."""
    if LEVEL[0] >= INFO:
        print(format_text(_with_err_text(text, err, describe)), file=ERR_OUT[0])
        _trace(err)


def debug(text: str = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """Output debug logging.

    Debugging output never allows fancy formatting.  That's not
    what debug output is for.
    """
    if LEVEL[0] >= USER_DEBUG:
        print(f"[DEBUG] {_with_err(text, err, describe)}", file=ERR_OUT[0])
        _trace(err)


def contrib(text: str = "", *, err: BaseException | None = None, describe: Describe = str) -> None:
    """Output for contributors working on the codebase.

    Debugging output never allows fancy formatting.  That's not
    what debug output is for.
    """
    if LEVEL[0] >= CONTRIB_DEBUG:
        print(f"[CONTRIB] {_with_err(text, err, describe)}", file=ERR_OUT[0])
        _trace(err)
