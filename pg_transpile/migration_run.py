"""The operator-facing workflow for connecting and selecting source objects."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ContextManager, Protocol, Sequence

from .credentials import MigrationCredentials, load_credentials
from .errors import MigrationError
from .sql import ast
from .sql.converter import postgres_data_type, procedure_converts_to_function
from .sql.parser import parse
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


class MigrationStatus(Enum):
    CREATED = "created"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class ObjectMigrationResult:
    name: str
    status: MigrationStatus
    sql: str | None = None
    error: str | None = None
    target_kind: ObjectKind | None = None


FunctionMigrationStatus = MigrationStatus
FunctionMigrationResult = ObjectMigrationResult


@dataclass(frozen=True)
class MigrationRunResult:
    selection: MigrationSelection
    function_migrations: tuple[ObjectMigrationResult, ...]
    view_migrations: tuple[ObjectMigrationResult, ...] = ()
    procedure_migrations: tuple[ObjectMigrationResult, ...] = ()


class SourceCatalog(Protocol):
    def validate(self) -> None: ...

    def list_objects(self, kind: ObjectKind) -> Sequence[str]: ...

    def get_function_definition(self, name: str) -> str | None: ...

    def get_view_definition(self, name: str) -> str | None: ...

    def get_procedure_definition(self, name: str) -> str | None: ...

    def get_procedure_result_columns(
        self, name: str
    ) -> tuple[tuple[str, str], ...] | None: ...


class TargetCatalog(Protocol):
    def validate(self) -> None: ...

    def function_exists(
        self, name: str, argument_types: tuple[str, ...] | None = None
    ) -> bool: ...

    def create_function(self, sql: str) -> None: ...

    def view_exists(self, name: str) -> bool: ...

    def procedure_exists(self, name: str, argument_types: tuple[str, ...]) -> bool: ...

    def create_view(self, sql: str) -> None: ...

    def create_procedure(self, sql: str) -> None: ...


class DatabaseConnector(Protocol):
    def connect(
        self, credentials: MigrationCredentials
    ) -> ContextManager[tuple[SourceCatalog, TargetCatalog]]: ...


class ObjectSelector(Protocol):
    def select(self, kind: ObjectKind, names: Sequence[str]) -> Sequence[str]: ...


class MigrationRun:
    """Connect, select objects, and migrate supported objects independently."""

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
            migrations: dict[ObjectKind, tuple[ObjectMigrationResult, ...]] = {}
            for kind in (ObjectKind.FUNCTION, ObjectKind.VIEW, ObjectKind.PROCEDURE):
                names = tuple(source.list_objects(kind))
                choices = tuple(self._selector.select(kind, names)) if names else ()
                _validate_selection(kind, names, choices)
                selected[kind] = choices
                migrations[kind] = _migrate_objects(
                    choices, kind, source, target, credentials
                )

        return MigrationRunResult(
            selection=MigrationSelection(
                functions=selected[ObjectKind.FUNCTION],
                views=selected[ObjectKind.VIEW],
                procedures=selected[ObjectKind.PROCEDURE],
            ),
            function_migrations=migrations[ObjectKind.FUNCTION],
            view_migrations=migrations[ObjectKind.VIEW],
            procedure_migrations=migrations[ObjectKind.PROCEDURE],
        )


def _migrate_objects(
    names: tuple[str, ...],
    kind: ObjectKind,
    source: SourceCatalog,
    target: TargetCatalog,
    credentials: MigrationCredentials,
) -> tuple[ObjectMigrationResult, ...]:
    results = []
    for name in names:
        converted_sql = None
        target_kind = kind
        try:
            definition = None
            argument_types: tuple[str, ...] = ()
            result_columns: tuple[tuple[str, str], ...] | None = None
            if kind is ObjectKind.PROCEDURE:
                definition = _object_definition(source, kind, name)
                if not definition:
                    raise MigrationError(
                        f"A definição T-SQL da {kind.value} não está disponível."
                    )
                parsed = parse(definition)
                if not isinstance(parsed, ast.ProcedureDefinition):
                    raise MigrationError(
                        f"A definição de '{name}' não é uma Procedure T-SQL."
                    )
                argument_types = tuple(
                    postgres_data_type(parameter.data_type, definition)
                    for parameter in parsed.parameters
                )
                if procedure_converts_to_function(parsed):
                    target_kind = ObjectKind.FUNCTION
            if _object_exists(
                target,
                target_kind,
                name,
                argument_types,
                function_signature=(
                    kind is ObjectKind.PROCEDURE and target_kind is ObjectKind.FUNCTION
                ),
            ):
                results.append(
                    ObjectMigrationResult(
                        name, MigrationStatus.SKIPPED, target_kind=target_kind
                    )
                )
                continue
            if kind is ObjectKind.PROCEDURE and target_kind is ObjectKind.FUNCTION:
                describe_result = getattr(source, "get_procedure_result_columns", None)
                if describe_result is not None:
                    result_columns = describe_result(name)
            if definition is None:
                definition = _object_definition(source, kind, name)
            if not definition:
                raise MigrationError(f"A definição T-SQL da {kind.value} não está disponível.")
            converted_sql = transpile_sql(
                definition,
                source_schema=credentials.source.schema,
                target_schema=credentials.target.schema,
                procedure_results_as_function=(
                    kind is ObjectKind.PROCEDURE and target_kind is ObjectKind.FUNCTION
                ),
                procedure_result_columns=result_columns,
            )
            _create_object(target, target_kind, converted_sql)
            results.append(
                ObjectMigrationResult(
                    name, MigrationStatus.CREATED, target_kind=target_kind
                )
            )
        except Exception as error:
            results.append(
                ObjectMigrationResult(
                    name,
                    MigrationStatus.FAILED,
                    sql=converted_sql,
                    error=str(error),
                    target_kind=target_kind,
                )
            )
    return tuple(results)


def _object_definition(source: SourceCatalog, kind: ObjectKind, name: str) -> str | None:
    if kind is ObjectKind.FUNCTION:
        return source.get_function_definition(name)
    if kind is ObjectKind.VIEW:
        return source.get_view_definition(name)
    if kind is ObjectKind.PROCEDURE:
        return source.get_procedure_definition(name)
    raise ValueError(f"Tipo de objeto não suportado: {kind!r}")


def _object_exists(
    target: TargetCatalog,
    kind: ObjectKind,
    name: str,
    argument_types: tuple[str, ...] = (),
    *,
    function_signature: bool = False,
) -> bool:
    if kind is ObjectKind.FUNCTION:
        if function_signature:
            return target.function_exists(name, argument_types)
        return target.function_exists(name)
    if kind is ObjectKind.VIEW:
        return target.view_exists(name)
    if kind is ObjectKind.PROCEDURE:
        return target.procedure_exists(name, argument_types)
    raise ValueError(f"Tipo de objeto não suportado: {kind!r}")


def _create_object(target: TargetCatalog, kind: ObjectKind, sql: str) -> None:
    if kind is ObjectKind.FUNCTION:
        target.create_function(sql)
    elif kind is ObjectKind.VIEW:
        target.create_view(sql)
    elif kind is ObjectKind.PROCEDURE:
        target.create_procedure(sql)
    else:
        raise ValueError(f"Tipo de objeto não suportado: {kind!r}")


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
