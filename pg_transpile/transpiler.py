"""Public SQL Server to PostgreSQL transpilation interface."""

from dataclasses import dataclass
from enum import Enum

from .sql import ast
from .sql.converter import (
    convert,
    postgres_data_type,
    procedure_converts_to_function,
    procedure_returns_table,
)
from .sql.errors import TranspileError
from .sql.parser import parse
from .sql.references import Dependency, DependencyKind, dependencies, without_database


class ObjectKind(Enum):
    FUNCTION = "Function"
    VIEW = "View"
    PROCEDURE = "Procedure"


_SOURCE_KINDS = {
    ast.FunctionDefinition: ObjectKind.FUNCTION,
    ast.TableFunctionDefinition: ObjectKind.FUNCTION,
    ast.ViewDefinition: ObjectKind.VIEW,
    ast.ProcedureDefinition: ObjectKind.PROCEDURE,
}


@dataclass(frozen=True)
class SourceObject:
    """An Objeto de origem read once, knowing the shape of its Objeto de destino.

    A Procedure with a result set becomes a Function (ADR 0005): a table
    Function for one result set without OUTPUT parameters, otherwise one with
    INOUT and OUT REFCURSOR parameters. ``target_argument_types`` identifies the
    Objeto de destino: PostgreSQL types of the input and INOUT parameters.
    ``schema`` and ``name`` are the source name (schema None when unqualified);
    ``dependencies`` are the objects it references, named as in the source.
    """

    source_kind: ObjectKind
    target_kind: ObjectKind
    target_argument_types: tuple[str, ...]
    schema: str | None
    name: str
    dependencies: tuple[Dependency, ...]
    _definition: ast.Definition
    _source: str

    @property
    def needs_result_columns(self) -> bool:
        """True when the Objeto de destino is a table Function whose result
        columns the SQL Server catalog describes: an inline table Function
        (required) or a Procedure with one result set (more precise than
        inference)."""
        if isinstance(self._definition, ast.TableFunctionDefinition):
            return True
        return isinstance(self._definition, ast.ProcedureDefinition) and procedure_returns_table(
            self._definition
        )

    def to_target_sql(
        self,
        *,
        source_database: str | None = None,
        source_schema: str | None = None,
        target_schema: str | None = None,
        result_columns: tuple[tuple[str, str], ...] | None = None,
    ) -> str:
        """The PostgreSQL definition of the Objeto de destino.

        Names qualified by ``source_database`` map like the source schema; a
        reference to another database raises TranspileError.
        """
        definition = self._definition
        if source_database:
            definition = without_database(definition, source_database)
        return convert(
            definition,
            self._source,
            source_schema=source_schema,
            target_schema=target_schema,
            result_columns=result_columns,
        )


def read_source_object(source: str) -> SourceObject:
    """Parse one supported T-SQL object definition; raises TranspileError."""
    definition = parse(source)
    source_kind = _SOURCE_KINDS[type(definition)]
    target_kind = source_kind
    if source_kind is ObjectKind.PROCEDURE and procedure_converts_to_function(definition):
        target_kind = ObjectKind.FUNCTION
    return SourceObject(
        source_kind=source_kind,
        target_kind=target_kind,
        target_argument_types=tuple(
            postgres_data_type(parameter.data_type, source)
            for parameter in getattr(definition, "parameters", ())
        ),
        schema=definition.name.parts[-2] if len(definition.name.parts) > 1 else None,
        name=definition.name.parts[-1],
        dependencies=dependencies(definition),
        _definition=definition,
        _source=source,
    )


def transpile_sql(
    source: str,
    *,
    source_schema: str | None = None,
    target_schema: str | None = None,
    result_columns: tuple[tuple[str, str], ...] | None = None,
) -> str:
    """Convert one supported T-SQL object definition to PostgreSQL SQL."""
    return convert(
        parse(source),
        source,
        source_schema=source_schema,
        target_schema=target_schema,
        result_columns=result_columns,
    )


__all__ = [
    "Dependency",
    "DependencyKind",
    "ObjectKind",
    "SourceObject",
    "TranspileError",
    "read_source_object",
    "transpile_sql",
]
