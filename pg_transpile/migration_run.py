"""The operator-facing workflow for connecting and selecting source objects."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ContextManager, Protocol, Sequence

from .credentials import MigrationCredentials, load_credentials
from .errors import MigrationError
from .transpiler import DependencyKind, ObjectKind, SourceObject, read_source_object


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

    def get_result_columns(
        self, kind: ObjectKind, name: str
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

    def dependency_exists(self, kind: DependencyKind, schema: str, name: str) -> bool:
        """Whether a relation (table or View), Function or Procedure exists."""
        ...


class DatabaseConnector(Protocol):
    def connect(
        self, credentials: MigrationCredentials
    ) -> ContextManager[tuple[SourceCatalog, TargetCatalog]]: ...


class ObjectSelector(Protocol):
    def select(
        self, kind: ObjectKind, names: Sequence[str], existing_count: int = 0
    ) -> Sequence[str]:
        """Choose among ``names``; ``existing_count`` more were left out
        because they already exist in the destination."""
        ...


class MigrationRun:
    """Connect, select objects, and migrate them in dependency order (ADR 0001)."""

    def __init__(
        self,
        credentials_path: str | Path,
        connector: DatabaseConnector,
        selector: ObjectSelector,
    ) -> None:
        self._credentials_path = credentials_path
        self._connector = connector
        self._selector = selector

    def execute(self, kinds: Sequence[ObjectKind] | None = None) -> MigrationRunResult:
        """Select and migrate ``kinds`` (all, in dependency-friendly order, by default)."""
        credentials = load_credentials(self._credentials_path)
        with self._connector.connect(credentials) as (source, target):
            source.validate()
            target.validate()
            selected: dict[ObjectKind, tuple[str, ...]] = {kind: () for kind in _KINDS}
            for kind in _KINDS if kinds is None else kinds:
                names = tuple(source.list_objects(kind))
                # Existing objects are not replaced (ADR 0001): only the
                # others are offered.
                pending = tuple(
                    name for name in names if not _exists_in_target(kind, name, source, target)
                )
                choices = (
                    tuple(self._selector.select(kind, pending, len(names) - len(pending)))
                    if names
                    else ()
                )
                _validate_selection(kind, pending, choices)
                selected[kind] = choices
            results = _migrate_batch(selected, source, target, credentials)

        def migrations(kind: ObjectKind) -> tuple[ObjectMigrationResult, ...]:
            return tuple(results[kind, name] for name in selected[kind])

        return MigrationRunResult(
            selection=MigrationSelection(
                functions=selected[ObjectKind.FUNCTION],
                views=selected[ObjectKind.VIEW],
                procedures=selected[ObjectKind.PROCEDURE],
            ),
            function_migrations=migrations(ObjectKind.FUNCTION),
            view_migrations=migrations(ObjectKind.VIEW),
            procedure_migrations=migrations(ObjectKind.PROCEDURE),
        )


_KINDS = (ObjectKind.FUNCTION, ObjectKind.VIEW, ObjectKind.PROCEDURE)


@dataclass(frozen=True)
class _TargetDependency:
    """A Dependência named as it must exist in the PostgreSQL destination."""

    kind: DependencyKind
    schema: str
    name: str

    def __str__(self) -> str:
        label = {
            DependencyKind.RELATION: "tabela ou View",
            DependencyKind.FUNCTION: "Function",
            DependencyKind.PROCEDURE: "Procedure",
        }[self.kind]
        return f'"{self.schema}"."{self.name}" ({label})'


@dataclass(frozen=True)
class _ConvertedObject:
    """A selected object converted and waiting for its Dependências."""

    kind: ObjectKind
    name: str
    target_kind: ObjectKind
    sql: str
    target_name: tuple[str, str]
    dependencies: tuple[_TargetDependency, ...]


def _migrate_batch(
    selected: dict[ObjectKind, tuple[str, ...]],
    source: SourceCatalog,
    target: TargetCatalog,
    credentials: MigrationCredentials,
) -> dict[tuple[ObjectKind, str], ObjectMigrationResult]:
    """Convert every selected object, then create them in dependency order.

    An object whose Dependências are missing in the destination is blocked and
    gets one more attempt at the end, in dependency order; nothing is created
    while a Dependência is missing.
    """
    results: dict[tuple[ObjectKind, str], ObjectMigrationResult] = {}
    converted = []
    for kind in _KINDS:
        for name in selected[kind]:
            outcome = _convert_object(kind, name, source, target, credentials)
            if isinstance(outcome, ObjectMigrationResult):
                results[kind, name] = outcome
            else:
                converted.append(outcome)

    blocked = []
    for item in _dependency_order(converted):
        if _missing_dependencies(target, item):
            blocked.append(item)
        else:
            results[item.kind, item.name] = _create(target, item)
    for item in blocked:
        missing = _missing_dependencies(target, item)
        if missing:
            results[item.kind, item.name] = ObjectMigrationResult(
                item.name,
                MigrationStatus.FAILED,
                error="Dependências pendentes no destino após nova tentativa: "
                + ", ".join(str(dependency) for dependency in missing),
                target_kind=item.target_kind,
            )
        else:
            results[item.kind, item.name] = _create(target, item)
    return results


def _convert_object(
    kind: ObjectKind,
    name: str,
    source: SourceCatalog,
    target: TargetCatalog,
    credentials: MigrationCredentials,
) -> ObjectMigrationResult | _ConvertedObject:
    target_kind = kind
    try:
        # A Function or View keeps its kind, so an existing one is skipped
        # without reading its definition. A Procedure's Objeto de destino
        # (kind and signature) is only known after reading it (ADR 0005).
        if kind is not ObjectKind.PROCEDURE and _object_exists(target, kind, name):
            return ObjectMigrationResult(name, MigrationStatus.SKIPPED, target_kind=kind)
        definition = _object_definition(source, kind, name)
        if not definition:
            raise MigrationError(f"A definição T-SQL da {kind.value} não está disponível.")
        source_object = read_source_object(definition)
        if source_object.source_kind is not kind:
            raise MigrationError(f"A definição de '{name}' não é uma {kind.value} T-SQL.")
        target_kind = source_object.target_kind
        if kind is ObjectKind.PROCEDURE:
            existing_kind = _existing_routine_kind(target, name, source_object)
            if existing_kind is not None:
                return ObjectMigrationResult(
                    name, MigrationStatus.SKIPPED, target_kind=existing_kind
                )
        other_databases = [
            dependency
            for dependency in source_object.dependencies
            if dependency.database is not None
            and dependency.database.casefold() != credentials.source.database.casefold()
        ]
        if other_databases:
            raise MigrationError(
                "Dependência em outro banco SQL Server não é resolvida na primeira versão: "
                + ", ".join(
                    f"{dependency.database}.{dependency.schema}.{dependency.name}"
                    for dependency in other_databases
                )
            )
        result_columns = None
        if source_object.needs_result_columns:
            describe_result = getattr(source, "get_result_columns", None)
            if describe_result is not None:
                result_columns = describe_result(kind, name)
        sql = source_object.to_target_sql(
            source_database=credentials.source.database,
            source_schema=credentials.source.schema,
            target_schema=credentials.target.schema,
            result_columns=result_columns,
        )
    except Exception as error:
        return ObjectMigrationResult(
            name, MigrationStatus.FAILED, error=str(error), target_kind=target_kind
        )

    def in_target(schema: str | None) -> str:
        if schema is None or schema.casefold() == credentials.source.schema.casefold():
            return credentials.target.schema
        return schema

    return _ConvertedObject(
        kind=kind,
        name=name,
        target_kind=target_kind,
        sql=sql,
        target_name=(in_target(source_object.schema), source_object.name),
        dependencies=tuple(
            dict.fromkeys(
                _TargetDependency(dependency.kind, in_target(dependency.schema), dependency.name)
                for dependency in source_object.dependencies
            )
        ),
    )


def _exists_in_target(
    kind: ObjectKind, name: str, source: SourceCatalog, target: TargetCatalog
) -> bool:
    """Whether the object's Objeto de destino exists, as _convert_object decides."""
    if kind is not ObjectKind.PROCEDURE:
        return _object_exists(target, kind, name)
    try:
        source_object = read_source_object(_object_definition(source, kind, name) or "")
    except Exception:
        return False  # listed, so the migration reports the failure
    return (
        source_object.source_kind is kind
        and _existing_routine_kind(target, name, source_object) is not None
    )


def _existing_routine_kind(
    target: TargetCatalog, name: str, source_object: SourceObject
) -> ObjectKind | None:
    """The kind of the routine holding the Objeto de destino's signature.

    Function and Procedure share pg_proc: one of the other kind with the same
    argument types (an earlier conversion, ADR 0005) also holds it.
    """
    target_kind = source_object.target_kind
    other_kind = (
        ObjectKind.FUNCTION if target_kind is ObjectKind.PROCEDURE else ObjectKind.PROCEDURE
    )
    for kind in (target_kind, other_kind):
        if _object_exists(target, kind, name, source_object.target_argument_types):
            return kind
    return None


def _dependency_order(items: list[_ConvertedObject]) -> list[_ConvertedObject]:
    """Selected objects after the selected objects they depend on, otherwise in
    selection order; a cycle keeps selection order."""

    def key(schema: str, name: str) -> tuple[str, str]:
        return schema.casefold(), name.casefold()

    providers: dict[tuple[str, str], list[_ConvertedObject]] = {}
    for item in items:
        providers.setdefault(key(*item.target_name), []).append(item)

    def waits_for(item: _ConvertedObject) -> list[_ConvertedObject]:
        return [
            provider
            for dependency in item.dependencies
            for provider in providers.get(key(dependency.schema, dependency.name), ())
            if provider is not item
        ]

    ordered: list[_ConvertedObject] = []
    remaining = list(items)
    while remaining:
        ready = next(
            (
                item
                for item in remaining
                if all(any(provider is done for done in ordered) for provider in waits_for(item))
            ),
            remaining[0],
        )
        ordered.append(ready)
        remaining.remove(ready)
    return ordered


def _missing_dependencies(
    target: TargetCatalog, item: _ConvertedObject
) -> list[_TargetDependency]:
    return [
        dependency
        for dependency in item.dependencies
        if not target.dependency_exists(dependency.kind, dependency.schema, dependency.name)
    ]


def _create(target: TargetCatalog, item: _ConvertedObject) -> ObjectMigrationResult:
    try:
        _create_object(target, item.target_kind, item.sql)
    except Exception as error:
        return ObjectMigrationResult(
            item.name,
            MigrationStatus.FAILED,
            sql=item.sql,
            error=str(error),
            target_kind=item.target_kind,
        )
    return ObjectMigrationResult(item.name, MigrationStatus.CREATED, target_kind=item.target_kind)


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
    argument_types: tuple[str, ...] | None = None,
) -> bool:
    """With ``argument_types`` None, any routine with the name counts."""
    if kind is ObjectKind.FUNCTION:
        if argument_types is None:
            return target.function_exists(name)
        return target.function_exists(name, argument_types)
    if kind is ObjectKind.VIEW:
        return target.view_exists(name)
    if kind is ObjectKind.PROCEDURE:
        return target.procedure_exists(name, argument_types or ())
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
