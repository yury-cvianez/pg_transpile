"""Command-line entry point for the migration workflow."""

import argparse
import sys
from collections.abc import Sequence
from typing import TextIO

from .adapters import DatabaseConnector
from .errors import MigrationError
from .migration_run import (
    MigrationRun,
    MigrationRunResult,
    MigrationStatus,
    MigrationSelection,
)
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
    parser = argparse.ArgumentParser(
        description="Conecta, seleciona e migra objetos SQL Server suportados para PostgreSQL."
    )
    parser.add_argument(
        "--credentials",
        required=True,
        help="Caminho do arquivo JSON de credenciais.",
    )
    args = parser.parse_args(argv)

    run = MigrationRun(
        args.credentials,
        DatabaseConnector() if connector is None else connector,
        ConsoleSelector(output=output) if selector is None else selector,
    )
    try:
        result = run.execute()
    except MigrationError as error:
        print(f"Erro: {error}", file=error_output)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("Seleção cancelada.", file=error_output)
        return 130

    _print_result(result, output)
    return int(
        any(
            migration.status is MigrationStatus.FAILED
            for migration in (
                *result.function_migrations,
                *result.view_migrations,
                *result.procedure_migrations,
            )
        )
    )


def _print_result(result: MigrationRunResult, output: TextIO) -> None:
    _print_selection(result.selection, output)
    for kind, singular, migrations in (
        ("Functions", "Function", result.function_migrations),
        ("Views", "View", result.view_migrations),
        ("Procedures", "Procedure", result.procedure_migrations),
    ):
        if migrations:
            print(f"\nMigração de {kind}:", file=output)
            for migration in migrations:
                if migration.status is MigrationStatus.CREATED:
                    target_kind = migration.target_kind.value if migration.target_kind else singular
                    qualifier = f" como {target_kind}" if target_kind != singular else ""
                    print(f"  {migration.name}: criada{qualifier}.", file=output)
                elif migration.status is MigrationStatus.SKIPPED:
                    target_kind = migration.target_kind.value if migration.target_kind else singular
                    qualifier = f" como {target_kind}" if target_kind != singular else ""
                    print(
                        f"  {migration.name}: já existe no destino{qualifier}; não foi substituída.",
                        file=output,
                    )
                else:
                    print(
                        f"  Falha na {singular} '{migration.name}': {migration.error}",
                        file=output,
                    )
                    if migration.sql is not None:
                        print(f"  SQL convertido:\n{migration.sql}", file=output)


def _print_selection(selection: MigrationSelection, output: TextIO) -> None:
    print("\nSeleção concluída:", file=output)
    for label, names in (
        ("Functions", selection.functions),
        ("Views", selection.views),
        ("Procedures", selection.procedures),
    ):
        rendered_names = ", ".join(names) if names else "nenhum"
        print(f"  {label}: {rendered_names}", file=output)
