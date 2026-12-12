"""Command-line entry point for the migration workflow."""

import argparse
import sys
import textwrap
from collections.abc import Sequence
from typing import TextIO

from .adapters import DatabaseConnector
from .console import Style
from .errors import MigrationError
from .migration_run import (
    MigrationRun,
    MigrationRunResult,
    MigrationStatus,
    ObjectKind,
    ObjectMigrationResult,
)
from .selection import ConsoleSelector

_SYMBOLS = {
    MigrationStatus.CREATED: ("✔", "green"),
    MigrationStatus.SKIPPED: ("↷", "yellow"),
    MigrationStatus.FAILED: ("✘", "red"),
}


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
    style = Style.for_stream(output)
    error_style = Style.for_stream(error_output)

    print(f"{style.bold('pg_transpile')} {style.dim('· SQL Server → PostgreSQL')}", file=output)
    print(style.dim("Conectando e validando origem e destino…"), file=output)
    run = MigrationRun(
        args.credentials,
        DatabaseConnector() if connector is None else connector,
        ConsoleSelector(output=output) if selector is None else selector,
    )
    try:
        result = run.execute()
    except MigrationError as error:
        print(f"{error_style.red('✘ Erro:')} {error}", file=error_output)
        return 1
    except (EOFError, KeyboardInterrupt):
        print(error_style.yellow("\nSeleção cancelada."), file=error_output)
        return 130

    _print_result(result, output, style)
    return int(any(item.status is MigrationStatus.FAILED for _, item in _migrations(result)))


def _migrations(result: MigrationRunResult) -> list[tuple[ObjectKind, ObjectMigrationResult]]:
    return [
        *((ObjectKind.FUNCTION, item) for item in result.function_migrations),
        *((ObjectKind.VIEW, item) for item in result.view_migrations),
        *((ObjectKind.PROCEDURE, item) for item in result.procedure_migrations),
    ]


def _print_result(result: MigrationRunResult, output: TextIO, style: Style) -> None:
    def line(text: str = "") -> None:
        print(text, file=output)

    selection = result.selection
    line(f"\n{style.bold('Seleção')}")
    for label, names in (
        ("Functions", selection.functions),
        ("Views", selection.views),
        ("Procedures", selection.procedures),
    ):
        line(f"  {label:<11} {', '.join(names) if names else style.dim('nenhuma')}")

    migrations = _migrations(result)
    if not migrations:
        line(style.dim("\nNenhum objeto selecionado para migrar."))
        return

    width = max(len(item.name) for _, item in migrations)
    line(f"\n{style.bold('Resultado')}")
    for kind in ObjectKind:
        items = [item for item_kind, item in migrations if item_kind is kind]
        if not items:
            continue
        line(f"  {kind.value}s")
        for item in items:
            symbol, color = _SYMBOLS[item.status]
            line(
                f"    {getattr(style, color)(symbol)} {item.name:<{width}}  "
                f"{_status_text(kind, item)}"
            )

    failures = [(kind, item) for kind, item in migrations if item.status is MigrationStatus.FAILED]
    if failures:
        line(f"\n{style.bold(style.red(f'Falhas ({len(failures)})'))}")
        for kind, item in failures:
            line(f"  {style.red('✘')} {kind.value} {style.bold(item.name)}")
            line(textwrap.indent(item.error or "", "    "))
            if item.sql is not None:
                line(style.dim("    SQL convertido:"))
                line(textwrap.indent(item.sql, "      "))

    counts = {
        status: sum(1 for _, item in migrations if item.status is status)
        for status in MigrationStatus
    }
    created = counts[MigrationStatus.CREATED]
    skipped = counts[MigrationStatus.SKIPPED]
    failed = counts[MigrationStatus.FAILED]
    totals = [
        style.green(f"{created} criada{'s' if created != 1 else ''}"),
        style.yellow(f"{skipped} já existia{'m' if skipped != 1 else ''}"),
        (style.red if failed else style.dim)(f"{failed} falha{'s' if failed != 1 else ''}"),
    ]
    line(f"\n{style.bold('Total:')} {' · '.join(totals)}")


def _status_text(kind: ObjectKind, item: ObjectMigrationResult) -> str:
    qualifier = (
        f" como {item.target_kind.value}"
        if item.target_kind is not None and item.target_kind is not kind
        else ""
    )
    if item.status is MigrationStatus.CREATED:
        return f"criada{qualifier}"
    if item.status is MigrationStatus.SKIPPED:
        return f"já existe no destino{qualifier}; não foi substituída"
    return "falhou"
