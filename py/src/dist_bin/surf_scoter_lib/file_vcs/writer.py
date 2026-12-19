#SPDX:MIT
"""Writing your project: the only code in the `file` VCS that does.

A merge's commit stage hands each file here (FILE-3).  For each one it:

* refuses a path the merge must never write (`Exclusions.is_protected`):
  the ignore file, a VCS directory, anything left out of the clone;
* goes down from the project's top one directory at a time, through
  `fsdir`, refusing a directory that's a symlink, so nothing is written
  outside the project however its directories are laid out;
* refuses to replace anything but a regular file;
* checks the file is still what the merge's plan saw (`expect`), so a
  change you made since isn't lost;
* keeps the file it replaces or deletes under `replaced/`;
* writes the new contents to a new file beside it and renames that into
  place, so a failure never leaves a half-written file.

Only the executable bit comes from the merge.  A replaced file keeps its own
read and write bits; a new one gets the usual ones (your umask's).  The
setuid, setgid and sticky bits are never set.
"""
import hashlib
import os
import secrets
import stat
from pathlib import Path

from .. import fileutil
from ..err import SurfScoterErr
from . import fsdir
from .ignore import Exclusions

TEMP_PREFIX = ".scoter-merge-"


class WriteErr(SurfScoterErr):
    """A file the merge can't, or mustn't, write."""


def _mode_for(old: int | None, executable: bool) -> int | None:
    """The mode to give the new file: None for the usual one."""
    if old is None:
        return None
    mode = stat.S_IMODE(old) & 0o666
    if executable:
        mode |= (mode & 0o444) >> 2
    return mode


class ProjectWriter:
    """Writes files into the project at `root`, keeping what it replaces in `replaced`."""

    def __init__(self, root: Path, exclusions: Exclusions, replaced: Path) -> None:
        self.root = root
        self.exclusions = exclusions
        self.replaced = replaced
        self.saved: list[str] = []

    def _parent(self, rel: str, *, create: bool) -> tuple[fsdir.Dir, str]:
        """The open directory holding `rel` (made with `create`), and its last name."""
        problem = self.exclusions.is_protected(rel)
        if problem:
            raise WriteErr(f"{rel}: not written: {problem}")
        with fsdir.open_root(self.root) as top:
            try:
                return fsdir.open_parent(top, rel, create=create)
            except (fsdir.FsDirErr, OSError) as err:
                raise WriteErr(f"{rel}: a directory on its way is a symlink, or isn't a directory ({err})") from err

    def current(self, rel: str) -> tuple[str, int] | None:
        """The project's `rel` now: its SHA-256 and mode; None when there's none.

        Anything but a regular file (a symlink, a directory) is refused.
        """
        found = self.read(rel)
        return None if found is None else (hashlib.sha256(found[0]).hexdigest(), found[1])

    def read(self, rel: str) -> tuple[bytes, int] | None:
        """The project's `rel` now: its contents and mode; None when there's none.

        Anything but a regular file (a symlink, a directory) is refused.
        """
        try:
            parent, name = self._parent(rel, create=False)
        except WriteErr:
            if self._missing_parent(rel):
                return None
            raise
        with parent:
            st = parent.lstat(name)
            if st is None:
                return None
            if not stat.S_ISREG(st.st_mode):
                raise WriteErr(f"{rel}: in your project, it isn't a regular file")
            data, opened = parent.read(name, max(st.st_size, 0) + 1024 * 1024)
        return data, opened.st_mode

    def _missing_parent(self, rel: str) -> bool:
        """Whether a directory on the way to `rel` just isn't there (rather than being something else)."""
        path = self.root
        for part in rel.split("/")[:-1]:
            path = path / part
            if not os.path.lexists(path):
                return True
        return False

    def _check(self, rel: str, expect: str | None) -> int | None:
        """Refuse unless `rel` is still what the plan saw; its mode, if it's there."""
        now = self.current(rel)
        if (now[0] if now else None) != expect:
            raise WriteErr(f"{rel}: changed in your project since the merge was set up; not written")
        return now[1] if now else None

    def _save(self, parent: fsdir.Dir, name: str, rel: str) -> None:
        """Keep the project's `rel` under `replaced/`, before it goes."""
        st = parent.lstat(name)
        data, _ = parent.read(name, (st.st_size if st else 0) + 1024 * 1024)
        parts = rel.split("/")
        fileutil.write_private(self.replaced, parts, data)
        self.saved.append(rel)

    def write(self, rel: str, data: bytes, executable: bool, expect: str | None) -> None:
        """Make the project's `rel` hold `data`; `expect` is its SHA-256 at setup (None: not there)."""
        old_mode = self._check(rel, expect)
        parent, name = self._parent(rel, create=True)
        with parent:
            st = parent.lstat(name)
            if st is not None and not stat.S_ISREG(st.st_mode):
                raise WriteErr(f"{rel}: in your project, it isn't a regular file")
            if st is not None:
                self._save(parent, name, rel)
            temp = TEMP_PREFIX + secrets.token_hex(8)
            mode = _mode_for(old_mode, executable)
            try:
                if mode is None:
                    parent.create(temp, data, 0o777 if executable else 0o666)
                else:
                    parent.create(temp, data, mode, exact=True)
                parent.replace(temp, name)
            except BaseException:
                if parent.lstat(temp) is not None:
                    parent.unlink(temp)
                raise

    def delete(self, rel: str, expect: str) -> None:
        """Delete the project's `rel`, a regular file still as it was at setup."""
        self._check(rel, expect)
        parent, name = self._parent(rel, create=False)
        with parent:
            st = parent.lstat(name)
            if st is None or not stat.S_ISREG(st.st_mode):
                raise WriteErr(f"{rel}: in your project, it isn't a regular file")
            self._save(parent, name, rel)
            parent.unlink(name)
