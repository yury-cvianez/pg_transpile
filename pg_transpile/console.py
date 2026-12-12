"""Terminal styling and input shared by the selection prompts, the session and the report."""

import os
import queue
import sys
import threading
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
    """input() that gives up after ``timeout`` seconds without a line.

    The line is read in a daemon thread so the wait can time out on any
    platform, keeping input()'s line editing. A timed-out read is left blocked
    in its thread: the caller ends the process, which ends the thread. readline
    holds the terminal without echo while it reads, so an abandoned read (time
    out or Ctrl+C) restores the terminal settings saved before it.
    """

    def __init__(self, timeout: float, read_line: Callable[[str], str] = input) -> None:
        self._timeout = timeout
        self._read_line = read_line

    def __call__(self, prompt: str) -> str:
        answer: queue.Queue = queue.Queue(maxsize=1)

        def read() -> None:
            try:
                answer.put((True, self._read_line(prompt)))
            except BaseException as error:  # EOFError, or a closed stdin
                answer.put((False, error))

        saved = _terminal_settings()
        threading.Thread(target=read, daemon=True).start()
        try:
            ok, value = answer.get(timeout=self._timeout)
        except queue.Empty:
            _restore_terminal(saved)
            raise InputTimeout from None
        except BaseException:
            _restore_terminal(saved)
            raise
        if not ok:
            raise value
        return value


def _terminal_settings():
    """stdin's terminal attributes; None off a terminal or without termios."""
    try:
        import termios

        return termios.tcgetattr(sys.stdin.fileno())
    except (ImportError, OSError, ValueError, AttributeError):
        return None


def _restore_terminal(settings) -> None:
    if settings is None:
        return
    import termios

    try:
        termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, settings)
    except (OSError, ValueError):
        pass
