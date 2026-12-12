"""Terminal styling and input shared by the selection prompts, the session and the report."""

import os
import sys
from collections.abc import Callable
from typing import TextIO

_CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}


class Style:
    """ANSI styling, enabled only for an interactive terminal without NO_COLOR."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    @classmethod
    def for_stream(cls, stream: TextIO) -> "Style":
        isatty = getattr(stream, "isatty", None)
        return cls(bool(isatty and isatty()) and "NO_COLOR" not in os.environ)

    def __getattr__(self, name: str):
        code = _CODES.get(name)
        if code is None:
            raise AttributeError(name)
        return lambda text: f"\033[{code}m{text}\033[0m" if self.enabled else text


class InputTimeout(Exception):
    """No line was typed within the session's idle limit."""


class TimedInput:
    """input() that gives up after ``timeout`` seconds without a typed line.

    On a POSIX terminal it waits with select() until a line is ready, then
    reads it with input(). A terminal in canonical mode becomes readable only
    on Enter (or Ctrl+D), so the read never blocks and nothing is left reading
    stdin after a timeout. Elsewhere (pipes, Windows) it reads without a limit:
    a pipe ends at end of input, and select() does not work on a Windows console.
    """

    def __init__(
        self,
        timeout: float,
        read_line: Callable[[str], str] = input,
        wait_for_line: Callable[[float], bool] | None = None,
        output: TextIO | None = None,
    ) -> None:
        self._timeout = timeout
        self._read_line = read_line
        self._wait_for_line = _terminal_wait() if wait_for_line is None else wait_for_line
        self._output = output

    def __call__(self, prompt: str) -> str:
        if self._wait_for_line is None:
            return self._read_line(prompt)
        output = sys.stdout if self._output is None else self._output
        output.write(prompt)
        output.flush()
        if not self._wait_for_line(self._timeout):
            raise InputTimeout
        return self._read_line("")


def _terminal_wait() -> Callable[[float], bool] | None:
    """select() on stdin when it is a POSIX terminal; None otherwise."""
    if os.name != "posix":
        return None
    try:
        if not sys.stdin.isatty():
            return None
    except (AttributeError, ValueError):
        return None
    import select

    def wait(timeout: float) -> bool:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        return bool(ready)

    return wait
