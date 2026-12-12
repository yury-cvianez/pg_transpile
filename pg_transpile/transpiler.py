"""Public SQL Server to PostgreSQL transpilation interface."""

from dataclasses import dataclass
from enum import Enum

from .sql import ast
from .sql.converter import convert, postgres_data_type, procedure_converts_to_function
from .sql.errors import TranspileError
from .sql.parser import parse


class ObjectKind(Enum):
    FUNCTION = "Function"
    VIEW = "View"
    PROCEDURE = "Procedure"


_SOURCE_KINDS = {
    ast.FunctionDefinition: ObjectKind.FUNCTION,
    ast.ViewDefinition: ObjectKind.VIEW,
    ast.ProcedureDefinition: ObjectKind.PROCEDURE,
}


@dataclass(frozen=True)
class SourceObject:
    """An Objeto de origem read once, knowing the shape of its Objeto de destino.

    A Procedure with a result set becomes a table Function, unless it also has
    OUTPUT parameters (ADR 0003). ``target_argument_types`` identifies the
    Objeto de destino: PostgreSQL types of the input and INOUT parameters.
    """

    source_kind: ObjectKind
    target_kind: ObjectKind
    target_argument_types: tuple[str, ...]
    _definition: ast.Definition
    _source: str

    @property
    def needs_result_columns(self) -> bool:
        """True when a Procedure becomes a Function whose result columns the
        SQL Server catalog can describe more precisely than inference."""
        return (
            self.source_kind is ObjectKind.PROCEDURE
            and self.target_kind is ObjectKind.FUNCTION
        )

    def to_target_sql(
        self,
        *,
        source_schema: str | None = None,
        target_schema: str | None = None,
        result_columns: tuple[tuple[str, str], ...] | None = None,
    ) -> str:
        """The PostgreSQL definition of the Objeto de destino."""
        return convert(
            self._definition,
            self._source,
            source_schema=source_schema,
            target_schema=target_schema,
            procedure_results_as_function=self.target_kind is ObjectKind.FUNCTION,
            procedure_result_columns=result_columns,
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
        _definition=definition,
        _source=source,
    )


def transpile_sql(
    source: str,
    *,
    source_schema: str | None = None,
    target_schema: str | None = None,
    procedure_results_as_function: bool | None = None,
    procedure_result_columns: tuple[tuple[str, str], ...] | None = None,
) -> str:
    """Convert one supported T-SQL object definition to PostgreSQL SQL."""
    return convert(
        parse(source),
        source,
        source_schema=source_schema,
        target_schema=target_schema,
        procedure_results_as_function=procedure_results_as_function,
        procedure_result_columns=procedure_result_columns,
    )


__all__ = [
    "ObjectKind",
    "SourceObject",
    "TranspileError",
    "read_source_object",
    "transpile_sql",
]
