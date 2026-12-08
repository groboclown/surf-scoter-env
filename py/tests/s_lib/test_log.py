#SPDX:MIT
"""Test the log module."""
import contextlib
import io
import unittest
from collections.abc import Iterator
from unittest import mock

from surf_scoter_lib import log

from ..log_capture import capture_log


def _raised() -> ValueError:
    """An error that was raised, so it has a stack trace."""
    try:
        raise ValueError("bad value")
    except ValueError as err:
        return err


class StreamsTest(unittest.TestCase):
    """Each function writes to its own stream, at its own level."""

    def test_set_streams_returns_old(self) -> None:
        """set_streams gives back the pair it replaced."""
        out, err = io.StringIO(), io.StringIO()
        old = log.set_streams(out, err)
        try:
            self.assertEqual((log.STD_OUT[0], log.ERR_OUT[0]), (out, err))
        finally:
            self.assertEqual(log.set_streams(*old), (out, err))

    def test_stdout_functions(self) -> None:
        """out, required and ask_context write to standard output."""
        with capture_log() as (out, err):
            log.out("out")
            log.required("required")
            log.required(b"bytes")
        self.assertEqual(out.getvalue(), "out\nrequired\nbytes\n")
        self.assertEqual(err.getvalue(), "")

    def test_stderr_functions(self) -> None:
        """notice, error, warning, info, debug and contrib write to standard error."""
        with capture_log(log.CONTRIB_DEBUG) as (out, err):
            log.notice("notice")
            log.error("error")
            log.warning("warning")
            log.info("info")
            log.detail("verbose")
            log.debug("debug")
            log.contrib("contrib")
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(
            err.getvalue(),
            "notice\nerror\nwarning\ninfo\nverbose\n[DEBUG] debug\n[CONTRIB] contrib\n",
        )

    def test_level_hides(self) -> None:
        """Below its level, a function writes nothing; required and ask_context always write."""
        with capture_log(log.WARNING) as (out, err):
            log.info("info")
            log.debug("debug")
            log.detail("verbose")
            log.warning("warning")
            log.required("required")
        self.assertEqual(out.getvalue(), "required\n")
        self.assertEqual(err.getvalue(), "warning\n")

    def test_default_level_is_info(self) -> None:
        """Info shows by default."""
        self.assertEqual(log.LEVEL[0], log.INFO)

    def test_formatted(self) -> None:
        """Formatted text and sequences come out plain."""
        with capture_log() as (_, err):
            log.info(["a ", log.Formatted.new("b").bold(), [b" c"]])
        self.assertEqual(err.getvalue(), "a b c\n")

    def test_raw(self) -> None:
        """required_raw and required_lines_raw add no line endings."""
        with capture_log() as (out, _):
            log.required_raw("a")
            log.required_raw(b"b\n")
            log.required_lines_raw(["c\n", "d"])
        self.assertEqual(out.getvalue(), "ab\nc\nd")

    def test_required_flush(self) -> None:
        """required(flush=True) flushes the stream."""
        with capture_log() as (out, _), mock.patch.object(out, "flush") as flush:
            log.required("x", flush=True)
        flush.assert_called()

    def test_progress(self) -> None:
        """progress shows the subject once, then each detail."""
        with capture_log() as (_, err):
            log.progress("Subject", "one")
            log.progress("Subject", "two")
        self.assertEqual(err.getvalue(), "Subject\none\ntwo\n")


class ErrTest(unittest.TestCase):
    """The `err` and `describe` keywords."""

    def test_err_after_text(self) -> None:
        """The error's description follows the text."""
        with capture_log() as (out, err):
            log.error("Can't go", err=ValueError("bad value"))
            log.info("Info", err=ValueError("bad value"))
            log.out("Out", err=ValueError("bad value"))
        self.assertEqual(err.getvalue(), "Can't go: bad value\nInfo: bad value\n")
        self.assertEqual(out.getvalue(), "Out: bad value\n")

    def test_err_alone(self) -> None:
        """Without text, the description stands alone."""
        with capture_log() as (_, err):
            log.error(err=ValueError("bad value"))
            log.warning(err=ValueError("bad value"))
        self.assertEqual(err.getvalue(), "bad value\nbad value\n")

    def test_describe(self) -> None:
        """describe makes the description."""
        with capture_log() as (_, err):
            log.error("Can't go", err=ValueError("bad"), describe=lambda e: f"<{e}>")
        self.assertEqual(err.getvalue(), "Can't go: <bad>\n")

    def test_no_trace_by_default(self) -> None:
        """Below the debug level, there's no stack trace."""
        with capture_log() as (_, err):
            log.error("Can't go", err=_raised())
        self.assertNotIn("Traceback", err.getvalue())

    def test_trace_at_debug(self) -> None:
        """At the debug level, the stack trace follows the description."""
        with capture_log(log.USER_DEBUG) as (_, err):
            log.error("Can't go", err=_raised())
        lines = err.getvalue().splitlines()
        self.assertEqual(lines[0], "Can't go: bad value")
        self.assertEqual(lines[1], "Traceback (most recent call last):")
        self.assertEqual(lines[-1], "ValueError: bad value")

    def test_no_trace_when_hidden(self) -> None:
        """A message hidden by the level has no stack trace either."""
        with capture_log(log.USER_DEBUG) as (_, err):
            log.contrib("hidden", err=_raised())
        self.assertEqual(err.getvalue(), "")

    def test_debug_and_notice_err(self) -> None:
        """debug, contrib and notice take an err too."""
        with capture_log(log.CONTRIB_DEBUG) as (_, err):
            log.notice("n", err=ValueError("x"))
            log.contrib("c", err=ValueError("x"))
        self.assertTrue(err.getvalue().startswith("n: x\n"))
        self.assertIn("[CONTRIB] c: x\n", err.getvalue())


class AskTest(unittest.TestCase):
    """log.ask.
    
    Ask uses sys.stdout for the logging instead of STD_OUT, because of the
    use of `input()`.
    """

    def test_context(self) -> None:
        """Test the ask_context handler."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            log.ask_context("context")
        self.assertEqual(out.getvalue(), "context\n")

    def test_level_doesnt_hide(self) -> None:
        """Below its level, a function writes nothing; required and ask_context always write."""
        out = io.StringIO()
        with capture_log(log.WARNING), contextlib.redirect_stdout(out):
            log.ask_context("context")
        self.assertEqual(out.getvalue(), "context\n")

    def test_ask(self) -> None:
        """The prompt goes to standard output; the answer comes back."""
        # Mocking 'input' means it won't display anything.
        out = io.StringIO()
        with mock.patch("builtins.input", return_value="yes") as ask:
            self.assertEqual(log.ask("Go? "), "yes")
        ask.assert_called_once_with("Go? ")
        # No EOL added.
        self.assertEqual(out.getvalue(), "")

    def test_ask_eof(self) -> None:
        """At the end of the input, the prompt's line ends and the EOFError goes on."""
        # Mocking 'input' means it won't display anything.
        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            mock.patch("builtins.input", side_effect=EOFError) as ask,
            self.assertRaises(EOFError),
        ):
            log.ask("Go? ")
        ask.assert_called_once_with("Go? ")
        # EOL added.
        self.assertEqual(out.getvalue(), "\n")

    def test_ask_interrupt(self) -> None:
        """On an interrupt, the prompt's line ends and the KeyboardInterrupt goes on."""
        # Mocking 'input' means it won't display anything.
        out = io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            mock.patch("builtins.input", side_effect=KeyboardInterrupt) as ask,
            self.assertRaises(KeyboardInterrupt),
        ):
            log.ask("Go? ")
        ask.assert_called_once_with("Go? ")
        # EOL added.
        self.assertEqual(out.getvalue(), "\n")


if __name__ == "__main__":
    unittest.main()
