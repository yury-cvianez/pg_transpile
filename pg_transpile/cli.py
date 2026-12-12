"""Command-line entry point for the migration workflow."""

import argparse
import sys
import textwrap
from collections.abc import Sequence
from typing import TextIO

from .adapters import DatabaseConnector
from .console import InputTimeout, Style, TimedInput
from .errors import MigrationError
from .migration_run import (
    MigrationRun,
    MigrationRunResult,
    MigrationStatus,
    ObjectKind,
    ObjectMigrationResult,
)
from .selection import ConsoleSelector

IDLE_TIMEOUT_SECONDS = 20 * 60
_NEXT_PROMPT = "Migrar mais (view, function, procedure; sair encerra): "
_KIND_COMMANDS = {
    command: kind
    for kind in ObjectKind
    for command in (kind.value.casefold(), kind.value.casefold() + "s")
}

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
    input_fn=None,
) -> int:
    """Migrate the operator's selection, then keep the session open for more.

    After each migration the operator types a kind to select and migrate again,
    or ``sair``. The session ends there, at end of input, or after
    IDLE_TIMEOUT_SECONDS without a typed line at any prompt.
    """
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
    input_fn = TimedInput(IDLE_TIMEOUT_SECONDS) if input_fn is None else input_fn
    run = MigrationRun(
        args.credentials,
        DatabaseConnector() if connector is None else connector,
        ConsoleSelector(input_fn, output) if selector is None else selector,
    )
    failed = False
    kinds = None  # every kind in the first round
    while True:
        try:
            result = run.execute(kinds)
        except MigrationError as error:
            print(f"{error_style.red('✘ Erro:')} {error}", file=error_output)
            return 1
        except InputTimeout:
            return _end_idle(output, style, failed)
        except (EOFError, KeyboardInterrupt):
            print(error_style.yellow("\nSeleção cancelada."), file=error_output)
            return 130

        _print_result(result, output, style)
        failed |= any(item.status is MigrationStatus.FAILED for _, item in _migrations(result))
        try:
            kind = _next_kind(input_fn, output, style)
        except InputTimeout:
            return _end_idle(output, style, failed)
        if kind is None:
            print(style.dim("Sessão encerrada."), file=output)
            return int(failed)
        kinds = (kind,)


def _next_kind(input_fn, output: TextIO, style: Style) -> ObjectKind | None:
    """The kind the operator wants to migrate next; None to end the session."""
    print(file=output)
    while True:
        try:
            command = input_fn(_NEXT_PROMPT).strip().casefold()
        except (EOFError, KeyboardInterrupt):
            print(file=output)
            return None
        if command == "sair":
            return None
        if command in _KIND_COMMANDS:
            return _KIND_COMMANDS[command]
        if command:
            print(style.red("  Comando inválido."), file=output)


def _end_idle(output: TextIO, style: Style, failed: bool) -> int:
    minutes = IDLE_TIMEOUT_SECONDS // 60
    print(style.yellow(f"\nSem interação há {minutes} minutos; sessão encerrada."), file=output)
    return int(failed)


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
