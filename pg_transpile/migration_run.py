"""The operator-facing workflow for connecting and selecting source objects."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ContextManager, Protocol, Sequence

from .credentials import MigrationCredentials, load_credentials
from .errors import MigrationError
from .transpiler import transpile_sql


class ObjectKind(Enum):
    FUNCTION = "Function"
    VIEW = "View"
    PROCEDURE = "Procedure"


@dataclass(frozen=True)
class MigrationSelection:
    functions: tuple[str, ...]
    views: tuple[str, ...]
    procedures: tuple[str, ...]


class FunctionMigrationStatus(Enum):
    CREATED = "created"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class FunctionMigrationResult:
    name: str
    status: FunctionMigrationStatus
    sql: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class MigrationRunResult:
    selection: MigrationSelection
    function_migrations: tuple[FunctionMigrationResult, ...]


class SourceCatalog(Protocol):
    def validate(self) -> None: ...

    def list_objects(self, kind: ObjectKind) -> Sequence[str]: ...

    def get_function_definition(self, name: str) -> str | None: ...


class TargetCatalog(Protocol):
    def validate(self) -> None: ...

    def function_exists(self, name: str) -> bool: ...

    def create_function(self, sql: str) -> None: ...


class DatabaseConnector(Protocol):
    def connect(
        self, credentials: MigrationCredentials
    ) -> ContextManager[tuple[SourceCatalog, TargetCatalog]]: ...


class ObjectSelector(Protocol):
    def select(self, kind: ObjectKind, names: Sequence[str]) -> Sequence[str]: ...


class MigrationRun:
    """Connect, select objects, and migrate supported Functions independently."""

    def __init__(
        self,
        credentials_path: str | Path,
        connector: DatabaseConnector,
        selector: ObjectSelector,
    ) -> None:
        self._credentials_path = credentials_path
        self._connector = connector
        self._selector = selector

    def execute(self) -> MigrationRunResult:
        credentials = load_credentials(self._credentials_path)
        with self._connector.connect(credentials) as (source, target):
            source.validate()
            target.validate()
            selected: dict[ObjectKind, tuple[str, ...]] = {}
            function_migrations: tuple[FunctionMigrationResult, ...] = ()
            for kind in (ObjectKind.FUNCTION, ObjectKind.VIEW, ObjectKind.PROCEDURE):
                names = tuple(source.list_objects(kind))
                choices = tuple(self._selector.select(kind, names)) if names else ()
                _validate_selection(kind, names, choices)
                selected[kind] = choices
                if kind is ObjectKind.FUNCTION:
                    function_migrations = _migrate_functions(
                        choices, source, target, credentials
                    )

        return MigrationRunResult(
            selection=MigrationSelection(
                functions=selected[ObjectKind.FUNCTION],
                views=selected[ObjectKind.VIEW],
                procedures=selected[ObjectKind.PROCEDURE],
            ),
            function_migrations=function_migrations,
        )


def _migrate_functions(
    names: tuple[str, ...],
    source: SourceCatalog,
    target: TargetCatalog,
    credentials: MigrationCredentials,
) -> tuple[FunctionMigrationResult, ...]:
    results = []
    for name in names:
        converted_sql = None
        try:
            if target.function_exists(name):
                results.append(
                    FunctionMigrationResult(name, FunctionMigrationStatus.SKIPPED)
                )
                continue
            definition = source.get_function_definition(name)
            if not definition:
                raise MigrationError("A definição T-SQL não está disponível.")
            converted_sql = transpile_sql(
                definition,
                source_schema=credentials.source.schema,
                target_schema=credentials.target.schema,
            )
            target.create_function(converted_sql)
            results.append(
                FunctionMigrationResult(name, FunctionMigrationStatus.CREATED)
            )
        except Exception as error:
            results.append(
                FunctionMigrationResult(
                    name, FunctionMigrationStatus.FAILED, sql=converted_sql, error=str(error)
                )
            )
    return tuple(results)


def _validate_selection(
    kind: ObjectKind, available: tuple[str, ...], selected: tuple[str, ...]
) -> None:
    if len(selected) != len(set(selected)):
        raise MigrationError(f"A seleção de {kind.value} contém nomes duplicados.")
    unknown = tuple(name for name in selected if name not in available)
    if unknown:
        raise MigrationError(
            f"A seleção de {kind.value} contém objetos não listados: {', '.join(unknown)}."
        )
