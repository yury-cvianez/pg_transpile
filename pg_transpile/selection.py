"""Terminal selection of SQL Server objects."""

import sys
from collections.abc import Callable, Sequence
from typing import TextIO

from .migration_run import ObjectKind


class ConsoleSelector:
    def __init__(
        self,
        input_fn: Callable[[str], str] | None = None,
        output: TextIO | None = None,
    ) -> None:
        self._input = input_fn or input
        self._output = output or sys.stdout

    def select(self, kind: ObjectKind, names: Sequence[str]) -> tuple[str, ...]:
        if not names:
            print(f"Nenhuma {kind.value.lower()} encontrada.", file=self._output)
            return ()

        print(f"\n{kind.value}s disponíveis:", file=self._output)
        for index, name in enumerate(names, start=1):
            print(f"  {index}. {name}", file=self._output)

        prompt = "Selecione números separados por vírgula, 'todos' ou Enter para nenhum: "
        while True:
            response = self._input(prompt).strip()
            if not response:
                return ()
            if response.lower() in {"todos", "todas", "all", "*"}:
                return tuple(names)
            try:
                indices = tuple(int(token.strip()) for token in response.split(","))
                if not indices or any(index < 1 or index > len(names) for index in indices):
                    raise ValueError
                if len(indices) != len(set(indices)):
                    raise ValueError
            except ValueError:
                print("Seleção inválida. Informe números da lista, 'todos' ou Enter.", file=self._output)
                continue
            return tuple(names[index - 1] for index in indices)
