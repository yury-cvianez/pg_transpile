"""Terminal selection of SQL Server objects."""

import sys
from collections.abc import Callable, Sequence
from typing import TextIO

from .console import Style
from .migration_run import ObjectKind


class ConsoleSelector:
    def __init__(
        self,
        input_fn: Callable[[str], str] | None = None,
        output: TextIO | None = None,
    ) -> None:
        self._input = input_fn or input
        self._output = output or sys.stdout
        self._style = Style.for_stream(self._output)

    def select(self, kind: ObjectKind, names: Sequence[str]) -> tuple[str, ...]:
        style = self._style
        if not names:
            self._print(style.dim(f"\nNenhuma {kind.value} encontrada."))
            return ()

        self._print(f"\n{style.bold(f'{kind.value}s disponíveis')} {style.dim(f'({len(names)})')}")
        width = len(str(len(names)))
        for index, name in enumerate(names, start=1):
            self._print(f"  {style.cyan(str(index).rjust(width))}  {name}")

        prompt = "Números (ex.: 1,3 ou 1-3), * para todas ou Enter para nenhuma: "
        while True:
            response = self._input(prompt).strip()
            if not response:
                self._print(style.dim("  → nenhuma selecionada"))
                return ()
            if response == "*":
                indices = tuple(range(1, len(names) + 1))
            else:
                indices = _parse_indices(response, len(names))
                if indices is None:
                    self._print(
                        style.red("  Seleção inválida.")
                        + " Use números da lista (ex.: 1,3 ou 1-3), * ou Enter."
                    )
                    continue
            count = len(indices)
            self._print(style.green(f"  → {count} selecionada{'s' if count > 1 else ''}"))
            return tuple(names[index - 1] for index in indices)

    def _print(self, text: str) -> None:
        print(text, file=self._output)


def _parse_indices(response: str, count: int) -> tuple[int, ...] | None:
    """1-based indices from '1,3' or '1-3'; None when invalid or repeated."""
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
    if any(index < 1 or index > count for index in indices) or len(indices) != len(set(indices)):
        return None
    return tuple(indices)
