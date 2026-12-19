#SPDX:MIT
"""Reading a tree of files as data: the project clone, your project, a merge's result.

The walk goes down through `fsdir` handles, so it never follows a symlink,
and a directory swapped for one while it's read is refused, not followed.
It gives each regular file's contents and each symlink's target text, and
skips (and lists) everything else:

* special files: devices, sockets, named pipes;
* names that aren't printable ASCII, or that a path can't hold
  (`snapshot.check_name`, `check_relative`): they're the container's, and
  could hide in a listing;
* what the exclusions leave out (`ignore.Exclusions`);
* a file larger than the limit.

Going over the limits for the whole tree stops the walk with an error:
a clone that grows without end shouldn't fill your disk.
"""
import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field

from ..err import SurfScoterErr
from ..vcs_files import Kind
from ..verified import snapshot
from . import fsdir
from .ignore import Exclusions

SPECIAL_BITS = stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX


class WalkErr(SurfScoterErr):
    """The tree is larger than the limits allow."""


@dataclass(frozen=True)
class Limits:
    """The largest file, the most for all of them, and the most files."""

    max_file_bytes: int = 64 * 1024 * 1024
    max_total_bytes: int = 1024 * 1024 * 1024
    max_files: int = 200_000


@dataclass(frozen=True)
class Item:
    """A file or a symlink found: its path from the top, kind and contents.

    A symlink's contents are its target, as bytes, and `target` the text.
    `special_bits` says the file had the setuid, setgid or sticky bit, which
    is never carried.
    """

    rel: str
    kind: Kind
    data: bytes
    target: str | None = None
    special_bits: bool = False


@dataclass
class Walk:
    """What a walk skipped, by path (shown escaped when it isn't printable ASCII), and why."""

    skipped: dict[str, str] = field(default_factory=dict)
    total: int = 0
    count: int = 0

    def skip(self, rel: str, why: str) -> None:
        """Note that `rel` was skipped."""
        self.skipped[rel] = why


def _name_problem(rel: str) -> str | None:
    try:
        snapshot.check_name(rel)
        snapshot.check_relative(rel)
    except snapshot.SnapshotErr:
        return "an unusual name, skipped"
    return None


def walk(root: fsdir.Dir, exclusions: Exclusions | None, limits: Limits, record: Walk) -> Iterator[Item]:
    """Every file and symlink below `root`, in path order; what's skipped goes in `record`."""
    yield from _walk(root, "", exclusions, limits, record)


def _walk(directory: fsdir.Dir, prefix: str, exclusions: Exclusions | None, limits: Limits, record: Walk) -> Iterator[Item]:
    for name in directory.names():
        rel = prefix + name
        problem = _name_problem(rel)
        if problem:
            record.skip(rel, problem)
            continue
        st = directory.lstat(name)
        if st is None:
            record.skip(rel, "removed while read")
            continue
        is_dir = stat.S_ISDIR(st.st_mode)
        why = exclusions.reason(rel, is_dir) if exclusions else None
        if why:
            record.skip(rel, f"left out by {why}")
            continue
        if is_dir:
            try:
                sub = directory.open_dir(name)
            except (fsdir.FsDirErr, OSError) as err:
                record.skip(rel, f"changed while read ({err.__class__.__name__})")
                continue
            with sub:
                yield from _walk(sub, rel + "/", exclusions, limits, record)
            continue
        item = _read(directory, name, rel, st, limits, record)
        if item is None:
            continue
        record.count += 1
        record.total += len(item.data)
        if record.count > limits.max_files:
            raise WalkErr(f"{directory.path}: more than the {limits.max_files} files allowed")
        if record.total > limits.max_total_bytes:
            raise WalkErr(f"{directory.path}: more than the {limits.max_total_bytes} bytes allowed, in all")
        yield item


def _read(directory: fsdir.Dir, name: str, rel: str, st: os.stat_result, limits: Limits, record: Walk) -> Item | None:
    if stat.S_ISLNK(st.st_mode):
        try:
            target = directory.readlink(name)
        except OSError:
            record.skip(rel, "changed while read")
            return None
        return Item(rel, Kind.SYMLINK, os.fsencode(target), target)
    if not stat.S_ISREG(st.st_mode):
        record.skip(rel, "a special file (device, socket or pipe), skipped")
        return None
    if st.st_size > limits.max_file_bytes:
        record.skip(rel, f"larger than the {limits.max_file_bytes} bytes allowed, skipped")
        return None
    try:
        data, opened = directory.read(name, limits.max_file_bytes)
    except (fsdir.FsDirErr, OSError) as err:
        record.skip(rel, f"couldn't be read, or changed while read ({err.__class__.__name__})")
        return None
    kind = Kind.EXECUTABLE if opened.st_mode & stat.S_IXUSR else Kind.FILE
    return Item(rel, kind, data, None, bool(opened.st_mode & SPECIAL_BITS))
