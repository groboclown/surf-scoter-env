#SPDX:MIT
"""Pointing out the changes in a fetched branch that need a close look (FILE-5).

`scoter fetch BRANCH` brings back what the container wrote.  Before you
merge it, this lists the changed files a quick review tends to miss, and
that act once they're in your working tree:

* symlinks, which point at your files once checked out;
* submodules, which send your VCS to other repositories;
* executables, new or changed;
* names with control or non-ASCII characters, which can hide in a listing;
* paths that `verification: value-lists: fetch-review-paths` names: build
  and test scripts, CI workflows, package manifests, editor settings, the
  project's `.surf-scoter.d`, and the VCS's own files.

It's a pointer, not a check: every change still needs reading, and nothing
here stops a merge.
"""
import fnmatch
from dataclasses import dataclass

from .user_config import UserConfig
from .vcs_files import Change, Changed, ChangeSet, Kind
from .verified import snapshot

REVIEW_PATHS_SECTION = "verification"
REVIEW_PATHS_LIST = "fetch-review-paths"
# The most files the report lists; it says how many more there are.
MAX_LISTED = 200


@dataclass(frozen=True)
class Flagged:
    """A changed file to look at closely, and why."""

    path: str
    changed: Changed
    reasons: tuple[str, ...]

    def line(self) -> str:
        """The report's line for it: the path escaped when it isn't printable ASCII."""
        return f"{self.changed.change:<8}  {shown_path(self.path)}  ({'; '.join(self.reasons)})"


def shown_path(path: str) -> str:
    """`path` as it can be printed: as it is when it's printable ASCII, else escaped and quoted."""
    try:
        snapshot.check_name(path)
    except snapshot.SnapshotErr:
        return ascii(path)
    return path


def matches(path: str, pattern: str) -> bool:
    """Whether `pattern` names `path`, or a directory it's in.

    A pattern without a `/` matches any part of the path (`Makefile`,
    `*.sh`, `.vscode`); one with a `/` matches the path's first parts, a
    part to each of its own (`.github/workflows`).  `*`, `?` and `[...]`
    work within a part.  Case is ignored: on a file system that ignores it,
    `.VSCode` is `.vscode`.
    """
    parts = path.lower().split("/")
    wanted = pattern.lower().strip("/").split("/")
    if not wanted or not all(wanted):
        return False
    if len(wanted) == 1:
        return any(fnmatch.fnmatchcase(part, wanted[0]) for part in parts)
    return len(wanted) <= len(parts) and all(
        fnmatch.fnmatchcase(part, want) for part, want in zip(parts, wanted, strict=False)
    )


def reasons_for(path: str, changed: Changed, patterns: list[str]) -> tuple[str, ...]:
    """Why the changed file needs a close look; empty when it doesn't stand out."""
    reasons: list[str] = []
    if changed.change != Change.DELETED:
        if changed.kind == Kind.SYMLINK:
            reasons.append("a symlink")
        elif changed.kind == Kind.SUBMODULE:
            reasons.append("a submodule")
        elif changed.kind == Kind.EXECUTABLE:
            reasons.append("made executable" if changed.was not in (None, Kind.EXECUTABLE) else "executable")
    if shown_path(path) != path:
        reasons.append("an unusual name")
    reasons.extend(f"matches `{pattern}`" for pattern in patterns if matches(path, pattern))
    return tuple(reasons)


def flagged(changes: ChangeSet, patterns: list[str]) -> list[Flagged]:
    """The changed files to look at closely, by path."""
    found = []
    for path, changed in sorted(changes.files.items()):
        reasons = reasons_for(path, changed, patterns)
        if reasons:
            found.append(Flagged(path, changed, reasons))
    return found


def review_paths(config: UserConfig) -> list[str]:
    """The setup's paths to point out (`verification: value-lists: fetch-review-paths`)."""
    return config.value_list(REVIEW_PATHS_SECTION, REVIEW_PATHS_LIST)


def report(changes: ChangeSet, patterns: list[str], shown: str) -> list[str]:
    """The report's lines, for the fetched branch `shown`."""
    found = flagged(changes, patterns)
    count = len(changes.files)
    files = "1 file" if count == 1 else f"{count} files"
    if changes.base is None:
        lines = [f"{shown} shares no history with your branch: every one of its {files} is new."]
    else:
        lines = [f"{shown} changes {files}."]
    if not found:
        lines.append("None of them is a kind that needs a closer look; read them all before you merge them all the same.")
        return lines
    lines.append(
        f"Look closely at these {len(found)} before you merge (they act once they're in your working tree):"
    )
    lines.extend(f"  {f.line()}" for f in found[:MAX_LISTED])
    if len(found) > MAX_LISTED:
        lines.append(f"  ... and {len(found) - MAX_LISTED} more.")
    return lines
