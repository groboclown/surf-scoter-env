#SPDX:MIT
"""Splitting an interactive line into words, with its variables filled in.

The rules are a small part of a shell's:

* Whitespace separates words; `#` at the start of a word starts a comment.
* `'...'` is literal.  `"..."` fills in variables, and takes `\\"`, `\\\\`
  and `\\$` as escapes.  Outside quotes, `\\` makes the next character
  literal.
* `$NAME`, `${NAME}`, `$?` and `$!` are replaced inside the word they're in,
  and never split it: a value with spaces stays one word.  A variable that
  isn't set is an error, not an empty word.

Each word remembers how much of its start was written out plainly (no
quotes, escapes or variables), so a `NAME=VALUE` or `=VALUE` is only read as
one when the user typed its `=`: a quoted or filled-in `=` is just text.
"""
import re
from collections.abc import Mapping
from dataclasses import dataclass

from ..err import SurfScoterErr

# A variable's name, as `NAME=VALUE` sets it.
VAR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# The variables the shell sets itself: the last exit code, and the last job.
SPECIAL_VARS = ("?", "!")
_VAR_START = re.compile(r"[A-Za-z_]")
_VAR_CHAR = re.compile(r"[A-Za-z0-9_]")
_DQUOTE_ESCAPES = ('"', "\\", "$")


class LexErr(SurfScoterErr):
    """A line that can't be split into words."""


@dataclass(frozen=True)
class Word:
    """One word of a line: its text, and how much of its start was typed plainly."""

    text: str
    # The length of the text's start that came from plain, unquoted,
    # unescaped characters, with no variable in it.
    plain_len: int

    @staticmethod
    def plain(text: str) -> "Word":
        """A word typed plainly, all of it."""
        return Word(text, len(text))

    def typed_equals(self) -> int:
        """Where the word's first `=` is, when the user typed it plainly; -1 otherwise."""
        at = self.text.find("=")
        return at if 0 <= at < self.plain_len else -1


def split_line(line: str, variables: Mapping[str, str]) -> list[Word]:
    """The words of `line`, with `variables` filled in; empty for a blank line or a comment."""
    return _Splitter(line, variables).words()


class _Splitter:
    """The state of splitting one line."""

    def __init__(self, line: str, variables: Mapping[str, str]) -> None:
        self._line = line
        self._vars = variables
        self._at = 0
        self._buf: list[str] = []
        self._plain: int | None = None

    def words(self) -> list[Word]:
        ret: list[Word] = []
        line = self._line
        while True:
            while self._at < len(line) and line[self._at].isspace():
                self._at += 1
            if self._at >= len(line) or line[self._at] == "#":
                return ret
            ret.append(self._word())

    def _word(self) -> Word:
        line = self._line
        self._buf = []
        self._plain = None
        while self._at < len(line) and not line[self._at].isspace():
            char = line[self._at]
            self._at += 1
            if char == "'":
                self._not_plain()
                self._single_quoted()
            elif char == '"':
                self._not_plain()
                self._double_quoted()
            elif char == "\\":
                self._not_plain()
                if self._at >= len(line):
                    raise LexErr("a `\\` ends the line: nothing follows it to escape")
                self._buf.append(line[self._at])
                self._at += 1
            elif char == "$":
                self._variable()
            else:
                self._buf.append(char)
        text = "".join(self._buf)
        return Word(text, len(text) if self._plain is None else self._plain)

    def _not_plain(self) -> None:
        if self._plain is None:
            self._plain = len("".join(self._buf))

    def _single_quoted(self) -> None:
        end = self._line.find("'", self._at)
        if end < 0:
            raise LexErr("a `'` quote isn't closed")
        self._buf.append(self._line[self._at:end])
        self._at = end + 1

    def _double_quoted(self) -> None:
        line = self._line
        while self._at < len(line):
            char = line[self._at]
            self._at += 1
            if char == '"':
                return
            if char == "\\" and self._at < len(line) and line[self._at] in _DQUOTE_ESCAPES:
                self._buf.append(line[self._at])
                self._at += 1
            elif char == "$":
                self._variable()
            else:
                self._buf.append(char)
        raise LexErr('a `"` quote isn\'t closed')

    def _variable(self) -> None:
        """Fill in the variable after a `$`; a `$` that starts none is itself."""
        line = self._line
        rest = line[self._at:]
        if rest.startswith("{"):
            end = rest.find("}")
            if end < 0:
                raise LexErr("a `${` isn't closed with `}`")
            name = rest[1:end]
            if name not in SPECIAL_VARS and not VAR_NAME.fullmatch(name):
                raise LexErr(f"`${{{name}}}` isn't a variable name")
            self._at += end + 1
        elif rest[:1] in SPECIAL_VARS:
            name = rest[0]
            self._at += 1
        elif _VAR_START.match(rest[:1]):
            end = 1
            while end < len(rest) and _VAR_CHAR.match(rest[end]):
                end += 1
            name = rest[:end]
            self._at += end
        else:
            self._buf.append("$")
            return
        self._not_plain()
        value = self._vars.get(name)
        if value is None:
            raise LexErr(f"`${name}` isn't set")
        self._buf.append(value)
