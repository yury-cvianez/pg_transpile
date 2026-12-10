"""Command-line entry point for the migration workflow."""

import argparse
import sys
from collections.abc import Sequence
from typing import TextIO

from .adapters import DatabaseConnector
from .errors import MigrationError
from .migration_run import MigrationRun, MigrationSelection
from .selection import ConsoleSelector


def main(
    argv: Sequence[str] | None = None,
    *,
    connector=None,
    selector=None,
    output: TextIO | None = None,
    error_output: TextIO | None = None,
) -> int:
    output = sys.stdout if output is None else output
    error_output = sys.stderr if error_output is None else error_output
    parser = argparse.ArgumentParser(description="Conecta e seleciona objetos SQL Server para migração.")
    parser.add_argument("--credentials", required=True, help="Caminho do arquivo JSON de credenciais.")
    args = parser.parse_args(argv)

    run = MigrationRun(
        args.credentials,
        DatabaseConnector() if connector is None else connector,
        ConsoleSelector(output=output) if selector is None else selector,
    )
    try:
        selection = run.execute()
    except MigrationError as error:
        print(f"Erro: {error}", file=error_output)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("Seleção cancelada.", file=error_output)
        return 130

    _print_selection(selection, output)
    return 0


def _print_selection(selection: MigrationSelection, output: TextIO) -> None:
    print("\nSeleção concluída:", file=output)
    for label, names in (
        ("Functions", selection.functions),
        ("Views", selection.views),
        ("Procedures", selection.procedures),
    ):
        rendered_names = ", ".join(names) if names else "nenhum"
        print(f"  {label}: {rendered_names}", file=output)
