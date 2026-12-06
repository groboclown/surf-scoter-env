#SPDX:MIT
"""Test splitting the interactive shell's lines into words."""
import unittest

from surf_scoter_lib.interactive.lexer import LexErr, Word, split_line

VARS = {"A": "one", "SP": "a b", "EQ": "x=y", "?": "3", "!": "2"}


class SplitTest(unittest.TestCase):
    """`split_line`."""

    def test_words(self) -> None:
        """The words, with variables filled in, never split again."""
        for line, words in [
            ("", []),
            ("   ", []),
            ("# a comment", []),
            ("listen 1 2", ["listen", "1", "2"]),
            ("  listen\t1   2  ", ["listen", "1", "2"]),
            ("a #b", ["a"]),
            ("a b#c", ["a", "b#c"]),
            ("'a b' c", ["a b", "c"]),
            ("'$A' \"$A\"", ["$A", "one"]),
            ('"a \\" \\\\ \\$A \\x"', ['a " \\ $A \\x']),
            ("a\\ b \\'c", ["a b", "'c"]),
            ("$A ${A} x$A ${A}x", ["one", "one", "xone", "onex"]),
            ("$SP", ["a b"]),
            ("$? $! ${?}", ["3", "2", "3"]),
            ("$ a$ $5 $-", ["$", "a$", "$5", "$-"]),
            ("p''q", ["pq"]),
        ]:
            with self.subTest(line=line):
                self.assertEqual([w.text for w in split_line(line, VARS)], words)

    def test_errors(self) -> None:
        """Unclosed quotes, a trailing `\\`, and an unset variable."""
        for line, message in [
            ("'abc", "`'` quote"),
            ('"abc', '`"` quote'),
            ("abc\\", "nothing follows"),
            ("$NOPE", "`$NOPE` isn't set"),
            ('"$NOPE"', "`$NOPE` isn't set"),
            ("${A", "isn't closed"),
            ("${A-B}", "isn't a variable name"),
        ]:
            with self.subTest(line=line), self.assertRaises(LexErr) as caught:
                split_line(line, VARS)
            self.assertIn(message, str(caught.exception))

    def test_typed_equals(self) -> None:
        """An `=` counts only when typed plainly."""
        for line, at in [
            ("a=b", 1),
            ("=a", 0),
            ("a='b c'", 1),
            ("'a=b'", -1),
            ('"a"=b', -1),
            ("\\=a", -1),
            ("$EQ", -1),
            ("x$EQ", -1),
            ("ab", -1),
        ]:
            with self.subTest(line=line):
                self.assertEqual(split_line(line, VARS)[0].typed_equals(), at)

    def test_plain(self) -> None:
        """`Word.plain` is all typed."""
        self.assertEqual(Word.plain("a=b").typed_equals(), 1)
