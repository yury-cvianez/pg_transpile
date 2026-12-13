"""Terminal selection of SQL Server objects.

The operator marks objects over several commands, viewing a paginated, optionally
filtered list, and confirms with Enter. Numbers are positions in the full list, so
they do not change when the filter or the page changes.
"""

import shutil
import sys
import textwrap
from collections.abc import Callable, Sequence
from typing import TextIO

from .console import Style
from .migration_run import ObjectKind

_HELP = (
    "1,3 ou 1-3 marca · -1,3 desmarca · * / -* marca/desmarca todas do filtro · "
    "/texto filtra · / limpa o filtro · > < muda de página · Enter conclui"
)
_PROMPT = "Comando (? ajuda, Enter conclui): "
_GAP = 2
_INDENT = 2
# Lines around the list: blank, title, page line, help (two lines at 80 columns), prompt.
_CHROME_LINES = 6
_MIN_ROWS = 5


class ConsoleSelector:
    def __init__(
        self,
        input_fn: Callable[[str], str] | None = None,
        output: TextIO | None = None,
        terminal_size: Callable[[], tuple[int, int]] | None = None,
    ) -> None:
        self._input = input_fn or input
        self._output = output or sys.stdout
        self._style = Style.for_stream(self._output)
        self._terminal_size = terminal_size or (lambda: tuple(shutil.get_terminal_size()))

    def select(
        self, kind: ObjectKind, names: Sequence[str], existing_count: int = 0
    ) -> tuple[str, ...]:
        """Choose among ``names``; ``existing_count`` more already exist in
        the destination and are only counted."""
        style = self._style
        if not names:
            if existing_count == 1:
                self._print(style.dim(f"\nA única {kind.value} já existe no destino."))
            elif existing_count:
                self._print(
                    style.dim(f"\nTodas as {existing_count} {kind.value}s já existem no destino.")
                )
            else:
                self._print(style.dim(f"\nNenhuma {kind.value} encontrada."))
            return ()

        state = _SelectionState(names)
        self._render(kind, state)
        if existing_count:
            self._print(
                style.yellow(
                    f"  {existing_count} já {'existem' if existing_count != 1 else 'existe'} "
                    f"no destino e não {'são listadas' if existing_count != 1 else 'é listada'}."
                )
            )
        self._print_help()
        while True:
            response = self._input(_PROMPT).strip()
            if not response:
                selected = state.selected_names()
                count = len(selected)
                if count:
                    self._print(style.green(f"  → {count} {_selecionadas(count)}"))
                else:
                    self._print(style.dim("  → nenhuma selecionada"))
                return selected
            error = self._apply(response, state)
            if error is None:
                self._render(kind, state)
            else:
                self._print(f"{style.red('  ' + error)} {style.dim('Digite ? para ver os comandos.')}")

    def _apply(self, response: str, state: "_SelectionState") -> str | None:
        """Apply one command to the state; an error message when it is invalid."""
        if response == "?":
            self._print_help()
            return None
        if response.startswith("/"):
            state.set_filter(response[1:].strip())
            return None
        if response in (">", "<"):
            if not state.turn_page(1 if response == ">" else -1):
                return "Não há outra página."
            return None
        mark = not response.startswith("-")
        body = response if mark else response[1:].strip()
        if body == "*":
            state.mark(state.visible, mark)
            return None
        indices = _parse_indices(body, len(state.names))
        if indices is None:
            return "Comando inválido."
        state.mark(tuple(index - 1 for index in indices), mark)
        return None

    def _render(self, kind: ObjectKind, state: "_SelectionState") -> None:
        style = self._style
        width, height = self._terminal_size()
        number_width = len(str(len(state.names)))
        # "12 [x] name": number, space, mark, space, name.
        prefix_width = number_width + 5
        available = max(prefix_width + 1, width - _INDENT)
        pages = _paginate(
            state.visible,
            lambda index: prefix_width + min(len(state.names[index]), available - prefix_width),
            available,
            max(_MIN_ROWS, height - _CHROME_LINES),
        )
        state.set_page_count(len(pages))

        count = len(state.selected)
        header = (
            f"\n{style.bold(f'{kind.value}s disponíveis')} {style.dim(f'({len(state.names)})')}"
            f" · {count} {_selecionadas(count)}"
        )
        if state.filter_text:
            header += f" · filtro {style.yellow(repr(state.filter_text))} ({len(state.visible)})"
        self._print(header)

        if not pages:
            self._print(style.dim(f"  Nenhuma {kind.value} corresponde ao filtro."))
            return

        columns = pages[state.page]
        for row in range(len(columns[0][0])):
            cells = []
            for column, column_width in columns:
                if row >= len(column):
                    break
                index = column[row]
                name = _truncate(state.names[index], column_width - prefix_width)
                mark = style.green("[x]") if index in state.selected else style.dim("[ ]")
                cells.append(
                    f"{style.cyan(str(index + 1).rjust(number_width))} {mark} "
                    f"{name.ljust(column_width - prefix_width)}"
                )
            self._print(" " * _INDENT + (" " * _GAP).join(cells).rstrip())
        if len(pages) > 1:
            self._print(style.dim(f"  Página {state.page + 1}/{len(pages)}"))

    def _print_help(self) -> None:
        width, _ = self._terminal_size()
        for line in textwrap.wrap(_HELP, max(20, width - _INDENT)):
            self._print(self._style.dim(" " * _INDENT + line))

    def _print(self, text: str) -> None:
        print(text, file=self._output)


class _SelectionState:
    """Marked positions, the filter and the current page over a fixed list of names."""

    def __init__(self, names: Sequence[str]) -> None:
        self.names = tuple(names)
        self.selected: set[int] = set()
        self.filter_text = ""
        self.visible = tuple(range(len(self.names)))
        self.page = 0
        self.page_count = 1

    def set_page_count(self, count: int) -> None:
        """Pages of the last rendered layout; a smaller terminal may shrink them."""
        self.page_count = max(1, count)
        self.page = min(self.page, self.page_count - 1)

    def set_filter(self, text: str) -> None:
        """Case-insensitive substring filter; empty text shows every name."""
        self.filter_text = text
        needle = text.casefold()
        self.visible = tuple(
            index for index, name in enumerate(self.names) if needle in name.casefold()
        )
        self.page = 0

    def turn_page(self, step: int) -> bool:
        page = self.page + step
        if not 0 <= page < self.page_count:
            return False
        self.page = page
        return True

    def mark(self, indices: Sequence[int], marked: bool) -> None:
        if marked:
            self.selected.update(indices)
        else:
            self.selected.difference_update(indices)

    def selected_names(self) -> tuple[str, ...]:
        """Selected names in list order."""
        return tuple(name for index, name in enumerate(self.names) if index in self.selected)


def _paginate(
    visible: Sequence[int],
    cell_width: Callable[[int], int],
    available: int,
    rows: int,
) -> list[list[tuple[tuple[int, ...], int]]]:
    """Pages of (column, width) filled column by column, as many columns as fit.

    Each column is as wide as its widest cell, so one long name does not widen
    every column. A page always holds at least one column.
    """
    pages = []
    start = 0
    while start < len(visible):
        columns: list[tuple[tuple[int, ...], int]] = []
        used = -_GAP
        while start < len(visible):
            column = tuple(visible[start : start + rows])
            column_width = max(cell_width(index) for index in column)
            if columns and used + _GAP + column_width > available:
                break
            columns.append((column, column_width))
            used += _GAP + column_width
            start += len(column)
        pages.append(columns)
    return pages


def _selecionadas(count: int) -> str:
    return "selecionada" if count == 1 else "selecionadas"


def _truncate(name: str, width: int) -> str:
    return name if len(name) <= width else name[: width - 1] + "…"


def _parse_indices(response: str, count: int) -> tuple[int, ...] | None:
    """1-based indices from '1,3' or '1-3'; None when malformed or out of range."""
    indices: list[int] = []
    for token in response.split(","):
        bounds = token.split("-")
        try:
            if len(bounds) == 1:
                indices.append(int(bounds[0]))
            elif len(bounds) == 2:
                start, end = int(bounds[0]), int(bounds[1])
                if start > end:
                    return None
                indices.extend(range(start, end + 1))
            else:
                return None
        except ValueError:
            return None
    if any(index < 1 or index > count for index in indices):
        return None
    return tuple(indices)
