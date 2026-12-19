#SPDX:MIT
"""A directory handle that never follows a symlink.

Every name a `Dir` takes is one entry of the directory itself, never a
path, so each step down a tree is its own check.  Where the platform has
them (`os.supports_dir_fd`), a `Dir` holds the directory open and works
through its file descriptor: a directory swapped for a symlink after it was
opened changes nothing, since the open directory is still the one that was
checked, and a symlink in its place is refused the next time it's opened.
The project clone is the container's, and it can change while it's read.

Elsewhere (Windows), a `Dir` works by path, and checks before each use that
the directory is still the one it opened (its device and inode), and that a
file it opened is the one it looked at.  That narrows the window rather than
closing it; the clone's files are still only read as data there.  A
read-only file there can't be removed or renamed over, as it can in a
writable POSIX directory, so its read-only attribute is cleared first.
"""
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from .. import fileutil
from ..err import SurfScoterErr

# `os.replace` shares `os.rename`'s implementation, but only `os.rename` is listed in `supports_dir_fd`.
_DIR_FD_FUNCS = (os.open, os.stat, os.mkdir, os.unlink, os.rmdir, os.rename, os.readlink, os.symlink)
# Whether this platform can do everything through directory file descriptors.
HAS_DIR_FD: bool = all(f in os.supports_dir_fd for f in _DIR_FD_FUNCS) and os.listdir in os.supports_fd
# The tests set this, to run the path-based handle where `dir_fd` works too.
FORCE_PATHS: list[bool] = [False]

_O_DIRECTORY: int = getattr(os, "O_DIRECTORY", 0)
_READ_FLAGS = os.O_RDONLY | fileutil.O_NOFOLLOW | fileutil.O_BINARY | fileutil.O_NONBLOCK


class FsDirErr(SurfScoterErr):
    """A name that can't be used: a symlink, the wrong kind of file, or one that changed."""


def _check_name(name: str) -> None:
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
        raise FsDirErr(f"{name!a}: not a single directory entry")


@dataclass(frozen=True)
class Opened:
    """A regular file opened for reading: its descriptor and its status."""

    fd: int
    st: os.stat_result


class Dir:
    """An open directory.  Use `open_root`, then `open_dir` for each step down."""

    def __init__(self, path: Path, fd: int | None, st: os.stat_result) -> None:
        self.path = path
        self._fd = fd
        self._st = st

    # -- the handle

    def close(self) -> None:
        """Let the directory go."""
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _here(self) -> int | None:
        """The descriptor to work through, or None after checking the path is still this directory."""
        if self._fd is not None:
            return self._fd
        try:
            now = os.lstat(self.path)
        except OSError as err:
            raise FsDirErr(f"{self.path}: gone ({err})") from err
        if stat.S_ISLNK(now.st_mode) or (now.st_dev, now.st_ino) != (self._st.st_dev, self._st.st_ino):
            raise FsDirErr(f"{self.path}: changed while in use")
        return None

    def _at(self, name: str) -> str | Path:
        """How the os functions name `name`: by itself with a descriptor, else by path."""
        _check_name(name)
        return name if self._fd is not None else self.path / name

    # -- reading

    def names(self) -> list[str]:
        """The directory's entries, sorted."""
        fd = self._here()
        return sorted(os.listdir(fd if fd is not None else self.path))

    def lstat(self, name: str) -> os.stat_result | None:
        """The entry's own status (a symlink's, not its target's); None when it isn't there."""
        at = self._at(name)
        try:
            return os.stat(at, dir_fd=self._here(), follow_symlinks=False)
        except FileNotFoundError:
            return None

    def readlink(self, name: str) -> str:
        """A symlink's target, as text; never followed."""
        return os.readlink(self._at(name), dir_fd=self._here())

    def open_dir(self, name: str, *, create: bool = False) -> "Dir":
        """The directory `name`, refused when it's a symlink or anything else; made first with `create`."""
        at = self._at(name)
        if create and self.lstat(name) is None:
            os.mkdir(at, 0o777, dir_fd=self._here())
        if self._fd is not None:
            try:
                fd = os.open(at, os.O_RDONLY | _O_DIRECTORY | fileutil.O_NOFOLLOW, dir_fd=self._fd)
            except OSError as err:
                raise FsDirErr(f"{self.path / name}: not a directory, or a symlink ({err})") from err
            st = os.fstat(fd)
            if not stat.S_ISDIR(st.st_mode):
                os.close(fd)
                raise FsDirErr(f"{self.path / name}: not a directory")
            return Dir(self.path / name, fd, st)
        st = os.lstat(at)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            raise FsDirErr(f"{self.path / name}: not a directory, or a symlink")
        return Dir(self.path / name, None, st)

    def open_read(self, name: str) -> Opened:
        """A regular file, opened for reading; refused when it's a symlink or anything else."""
        at = self._at(name)
        fd_dir = self._here()
        before = None if fd_dir is not None else os.lstat(at)
        try:
            fd = os.open(at, _READ_FLAGS, dir_fd=fd_dir)
        except OSError as err:
            raise FsDirErr(f"{self.path / name}: can't be read; it may be a symlink ({err})") from err
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (
            before is not None and (before.st_dev, before.st_ino) != (st.st_dev, st.st_ino)
        ):
            os.close(fd)
            raise FsDirErr(f"{self.path / name}: not a regular file, or changed while read")
        return Opened(fd, st)

    def read(self, name: str, limit: int) -> tuple[bytes, os.stat_result]:
        """A regular file's contents, refused when larger than `limit`; and its status."""
        opened = self.open_read(name)
        try:
            if opened.st.st_size > limit:
                raise FsDirErr(f"{self.path / name}: larger than the {limit} bytes allowed")
            with os.fdopen(opened.fd, "rb", closefd=False) as inp:
                data = inp.read(limit + 1)
        finally:
            os.close(opened.fd)
        if len(data) > limit:
            raise FsDirErr(f"{self.path / name}: larger than the {limit} bytes allowed")
        return data, opened.st

    # -- writing (the project, the clone as it's made, private directories)

    def create(self, name: str, data: bytes, mode: int, *, exact: bool = False) -> None:
        """Write a new file; refused when anything has that name.

        Its mode is `mode` less the umask, or with `exact`, `mode` itself.
        """
        fd = os.open(
            self._at(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | fileutil.O_NOFOLLOW | fileutil.O_BINARY,
            mode, dir_fd=self._here(),
        )
        with os.fdopen(fd, "wb") as out:
            if exact and hasattr(os, "fchmod"):
                os.fchmod(out.fileno(), mode)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())

    def _unlock(self, name: str) -> bool:
        """On Windows, clear a regular file's read-only attribute, which stops it being removed or replaced.

        Whether it was cleared.  A symlink is never touched (`chmod` would
        change its target).
        """
        if self._fd is not None or not fileutil.is_windows():
            return False
        st = self.lstat(name)
        if st is None or not stat.S_ISREG(st.st_mode) or st.st_mode & stat.S_IWRITE:
            return False
        os.chmod(self._at(name), stat.S_IWRITE)
        return True

    def replace(self, source: str, target: str) -> None:
        """Rename the entry `source` over `target`, both in this directory."""
        here = self._here()
        try:
            os.replace(self._at(source), self._at(target), src_dir_fd=here, dst_dir_fd=here)
        except PermissionError:
            if not self._unlock(target):
                raise
            os.replace(self._at(source), self._at(target), src_dir_fd=here, dst_dir_fd=here)

    def unlink(self, name: str) -> None:
        """Remove a file or a symlink (never what it points at)."""
        try:
            os.unlink(self._at(name), dir_fd=self._here())
        except PermissionError:
            if not self._unlock(name):
                raise
            os.unlink(self._at(name), dir_fd=self._here())

    def rmdir(self, name: str) -> None:
        """Remove an empty directory."""
        os.rmdir(self._at(name), dir_fd=self._here())

    def symlink(self, target: str, name: str) -> None:
        """Make the symlink `name`, pointing at `target`."""
        os.symlink(target, self._at(name), dir_fd=self._here())


def open_root(path: Path) -> Dir:
    """The directory at `path`, which must be a real directory (not a symlink)."""
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        raise FsDirErr(f"{path}: not a directory, or a symlink")
    if HAS_DIR_FD and not FORCE_PATHS[0]:
        fd = os.open(path, os.O_RDONLY | _O_DIRECTORY | fileutil.O_NOFOLLOW)
        opened = os.fstat(fd)
        if (opened.st_dev, opened.st_ino) != (st.st_dev, st.st_ino):
            os.close(fd)
            raise FsDirErr(f"{path}: changed while opened")
        return Dir(path, fd, opened)
    return Dir(path, None, st)


def open_parent(top: Dir, rel: str, *, create: bool = False) -> tuple[Dir, str]:
    """The directory holding `rel` (a path from `top`), opened one step at a time; and its last name.

    Each directory on the way must be a real directory, never a symlink;
    with `create`, a missing one is made.  The caller closes the handle,
    which is always a new one, even for a name in `top` itself.
    """
    parts = rel.split("/")
    current = Dir(top.path, None if top._fd is None else os.dup(top._fd), top._st)
    try:
        for part in parts[:-1]:
            below = current.open_dir(part, create=create)
            current.close()
            current = below
    except BaseException:
        current.close()
        raise
    return current, parts[-1]


def remove_tree(parent: Dir, name: str) -> None:
    """Remove the entry `name` of `parent`, and everything below it, never following a symlink."""
    st = parent.lstat(name)
    if st is None:
        return
    if not stat.S_ISDIR(st.st_mode):
        parent.unlink(name)
        return
    with parent.open_dir(name) as sub:
        for child in sub.names():
            remove_tree(sub, child)
    parent.rmdir(name)
