#SPDX:MIT
"""What the `file` VCS leaves out: the guarded denylist, and the project's ignore file.

The file VCS has no idea of committed files, so it would copy everything:
`.env` files, keys, the VCS directories of a project kept in some other
tool.  Two lists keep those out of the clone, and out of what a fetch and a
merge look at, on both sides:

* the denylist, `file-vcs: value-lists: clone-exclude`: yours, from your
  setup, and guarded against removals.  Its patterns are the review paths'
  (`fetch_review.matches`): one without a `/` matches any part of a path,
  one with a `/` the path's first parts; `*`, `?` and `[...]` work within a
  part; case is ignored.
* the project's ignore file (`values: ignore-file`, `.scoterignore`): a
  subset of `.gitignore`.  It can only leave more out: nothing in it brings
  back what the denylist leaves out.  It's always read from your project,
  never the clone, and a merge never changes it (FILE-3).

Ignore file lines:
    # comment              (a blank line too)
    name                   any file or directory called `name`, anywhere
    dir/                   only a directory
    /top                   only at the top of the project
    docs/*.html            a `/` inside anchors it at the top too
    **/build, logs/**      `**` is any number of directories
`*`, `?` and `[...]` work within a part; case is ignored, so a file system
that ignores case can't slip a name past it.  `!` (bringing a file back) is
not supported: such a line is reported, and leaves nothing more in.
"""
import fnmatch
from collections.abc import Iterable
from dataclasses import dataclass, field

from .. import fetch_review

# The most an ignore file may be; it's read from the project.
MAX_IGNORE_FILE_BYTES = 256 * 1024

# What a merge never writes, whatever the denylist says: the VCS directories,
# where a file is configuration that runs programs.
PROTECTED_PARTS = frozenset({".git", ".hg", ".svn", "cvs", ".bzr", "_darcs", ".jj"})


@dataclass(frozen=True)
class _Pattern:
    parts: tuple[str, ...]
    anchored: bool
    dir_only: bool


def _match_parts(pattern: tuple[str, ...], parts: tuple[str, ...]) -> bool:
    """Whether `pattern` (parts, `**` for any number) matches all of `parts`."""
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        # A trailing `**` is what's inside, as in `.gitignore`: one part at least.
        if not rest:
            return bool(parts)
        return any(_match_parts(rest, parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], head) and _match_parts(rest, parts[1:])


@dataclass
class IgnoreRules:
    """The project's ignore file, parsed; `problems` are the lines it couldn't use."""

    patterns: list[_Pattern] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @classmethod
    def parse(cls, text: str) -> "IgnoreRules":
        """The rules in an ignore file's text."""
        rules = cls()
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("!"):
                rules.problems.append(f"line {number}: `!` isn't supported; nothing is brought back")
                continue
            dir_only = line.endswith("/")
            body = line.strip("/").lower()
            if not body:
                continue
            parts = tuple(body.split("/"))
            if any(part in ("", ".", "..") for part in parts):
                rules.problems.append(f"line {number}: not a pattern this file takes")
                continue
            anchored = line.startswith("/") or len(parts) > 1
            rules.patterns.append(_Pattern(parts, anchored, dir_only))
        return rules

    def matches(self, path: str, is_dir: bool) -> bool:
        """Whether the rules leave out `path` itself (not counting its directories)."""
        parts = tuple(path.lower().split("/"))
        for pattern in self.patterns:
            if pattern.dir_only and not is_dir:
                continue
            if pattern.anchored:
                if _match_parts(pattern.parts, parts):
                    return True
            elif fnmatch.fnmatchcase(parts[-1], pattern.parts[0]):
                return True
        return False


@dataclass
class Exclusions:
    """Everything left out of the clone, its fetches and its merges.

    `denylist` is the setup's `clone-exclude`; `rules` the project's ignore
    file; `ignore_file` its name, at the top of the project; `paths` the
    project's own state, when it's inside the project (the clone, the
    state directory), as paths from the top.
    """

    denylist: list[str] = field(default_factory=list)
    rules: IgnoreRules = field(default_factory=IgnoreRules)
    ignore_file: str = ""
    paths: list[str] = field(default_factory=list)

    def reason(self, path: str, is_dir: bool) -> str | None:
        """Why `path` is left out, or None if it isn't.

        Only `path` itself is checked: a walk never goes into a directory
        that's left out, so what's below it never comes up.  `excluded`
        checks every directory on the way.
        """
        for own in self.paths:
            if path == own:
                return "the project's own state"
        for pattern in self.denylist:
            if fetch_review.matches(path, pattern):
                return f"the denylist's `{pattern}`"
        if self.rules.matches(path, is_dir):
            return f"the ignore file, {self.ignore_file}"
        return None

    def excluded(self, path: str, is_dir: bool) -> str | None:
        """`reason`, for `path` or any directory it's in."""
        parts = path.split("/")
        for i in range(1, len(parts)):
            found = self.reason("/".join(parts[:i]), True)
            if found:
                return found
        return self.reason(path, is_dir)

    def is_protected(self, path: str) -> str | None:
        """Why a merge must never write `path`, even when it isn't left out; None if it may."""
        if self.ignore_file and path.lower() == self.ignore_file.lower():
            return f"the ignore file ({self.ignore_file}): change it yourself"
        for part in path.lower().split("/"):
            if part in PROTECTED_PARTS:
                return f"inside a VCS directory ({part})"
        return self.excluded(path, False)


def load(
    denylist: Iterable[str], ignore_file: str, text: str | None, own_paths: Iterable[str] = (),
) -> Exclusions:
    """The exclusions, from the denylist and the ignore file's text (None when there's none)."""
    rules = IgnoreRules.parse(text) if text else IgnoreRules()
    return Exclusions(
        [p for p in denylist if p.strip()], rules, ignore_file, [p for p in own_paths if p],
    )
