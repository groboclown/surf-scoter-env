#SPDX:MIT
"""What the file VCS tests share: a temporary directory, and both kinds of directory handle."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from surf_scoter_lib import fileutil
from surf_scoter_lib.file_vcs import fsdir

# Windows has no POSIX modes: no permission, exec, setuid or setgid bits to set or see.
POSIX_MODES = not fileutil.is_windows()


class TmpCase(unittest.TestCase):
    """A test in a fresh temporary directory, `self.tmp`."""

    # The tests run once through directory file descriptors, and once by path.
    FORCE_PATHS = False

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="file-vcs-")).resolve()
        self.addCleanup(self._clean)
        old = fsdir.FORCE_PATHS[0]
        fsdir.FORCE_PATHS[0] = self.FORCE_PATHS
        self.addCleanup(fsdir.FORCE_PATHS.__setitem__, 0, old)

    def _clean(self) -> None:
        for directory, dirs, _ in os.walk(self.tmp):
            for name in dirs:
                path = os.path.join(directory, name)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, path: Path, data: str | bytes = "x", mode: int = 0o644) -> Path:
        """Write a file, making its directories."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        os.chmod(path, mode)
        return path
