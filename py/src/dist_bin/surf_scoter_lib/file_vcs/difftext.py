#SPDX:MIT
"""Showing a file's changes on the terminal, as a unified diff.

The contents are the container's, so every line is escaped before it's
shown: anything but printable ASCII and tabs shows as `\\xNN` or `\\uNNNN`,
so an escape sequence can't drive the terminal, and a right-to-left
override or a look-alike character can't hide what a line does.  A file
that isn't UTF-8 text, or holds a NUL, is called binary and not shown.
"""
import difflib

from ..vcs_files import Kind

MAX_SHOWN_LINES = 20000


def shown(text: str) -> str:
    """`text`, with anything but printable ASCII and tabs escaped."""
    out: list[str] = []
    for char in text:
        code = ord(char)
        if char == "\t" or 0x20 <= code < 0x7F:
            out.append(char)
        elif code <= 0xFF:
            out.append(f"\\x{code:02x}")
        elif code <= 0xFFFF:
            out.append(f"\\u{code:04x}")
        else:
            out.append(f"\\U{code:08x}")
    return "".join(out)


def as_text(data: bytes) -> list[str] | None:
    """The lines of `data`, or None when it isn't text."""
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8").split("\n")
    except UnicodeDecodeError:
        return None


def _side(data: bytes | None, kind: Kind | None) -> tuple[list[str] | None, str]:
    """The lines to diff, and a note on the kind."""
    if data is None or kind is None:
        return [], ""
    if kind == Kind.SYMLINK:
        return [f"symlink -> {data.decode('utf-8', 'replace')}"], " (symlink)"
    return as_text(data), " (executable)" if kind == Kind.EXECUTABLE else ""


def diff(
    rel: str, old: bytes | None, old_kind: Kind | None, new: bytes | None, new_kind: Kind | None,
    old_label: str, new_label: str,
) -> list[str]:
    """The escaped lines showing how `rel` goes from `old` to `new` (None: not there)."""
    old_lines, old_note = _side(old, old_kind)
    new_lines, new_note = _side(new, new_kind)
    head = [f"--- {old_label}/{shown(rel)}{old_note}" if old is not None else "--- /dev/null",
            f"+++ {new_label}/{shown(rel)}{new_note}" if new is not None else "+++ /dev/null"]
    if old_lines is None or new_lines is None:
        return [*head, "Binary files differ"]
    if old_lines == new_lines:
        return [*head, "Only the executable bit differs"]
    body = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=3))[2:]
    if len(body) > MAX_SHOWN_LINES:
        body = [*body[:MAX_SHOWN_LINES], f"... and {len(body) - MAX_SHOWN_LINES} more lines"]
    return head + [shown(line) for line in body]
