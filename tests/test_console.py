import os
import unittest
from io import StringIO
from unittest import mock

from pg_transpile.console import Style


class TerminalStream(StringIO):
    def isatty(self):
        return True


class StyleTests(unittest.TestCase):
    def test_colors_only_an_interactive_terminal_without_no_color(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(Style.for_stream(TerminalStream()).red("x"), "\033[31mx\033[0m")
            self.assertEqual(Style.for_stream(StringIO()).red("x"), "x")
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertEqual(Style.for_stream(TerminalStream()).red("x"), "x")


if __name__ == "__main__":
    unittest.main()
