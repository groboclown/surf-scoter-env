#SPDX:MIT
"""Capture what the `log` functions write, for tests."""
import contextlib
import io
from collections.abc import Iterator

from surf_scoter_lib import log


@contextlib.contextmanager
def capture_log(level: log.LogLevel = log.INFO) -> Iterator[tuple[io.StringIO, io.StringIO]]:
    """Send the log's standard output and error to `(out, err)`, at `level`, and put them back after.

    `sys.stdout` goes to `out` too: `log.ask` and `log.ask_context` write
    there, beside the prompt, rather than to `log.STD_OUT`.
    """
    out, err = io.StringIO(), io.StringIO()
    old_streams = log.set_streams(out, err)
    old_level = log.set_level(level)
    try:
        with contextlib.redirect_stdout(out):
            yield out, err
    finally:
        log.set_level(old_level)
        log.set_streams(*old_streams)
