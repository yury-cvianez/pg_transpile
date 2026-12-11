"""Syntax tree for the supported SQL Server definition subset."""

from __future__ import annotations

from dataclasses import dataclass


BINARY_PRECEDENCE = {
    "OR": 1,
    "AND": 2,
    "=": 3,
    "<>": 3,
    "!=": 3,
    "<": 3,
    ">": 3,
    "<=": 3,
    ">=": 3,
    "+": 4,
    "-": 4,
    "*": 5,
    "/": 5,
    "%": 5,
}


@dataclass(frozen=True)
class DataType:
    name: str
    arguments: tuple[int, ...] = ()
    position: int = 0


@dataclass(frozen=True)
class Parameter:
    name: str
    data_type: DataType
    position: int = 0


@dataclass(frozen=True)
class Literal:
    value: str


@dataclass(frozen=True)
class Identifier:
    parts: tuple[str, ...]
    position: int = 0


@dataclass(frozen=True)
class ParameterReference:
    name: str
    position: int = 0


@dataclass(frozen=True)
class UnaryExpression:
    operator: str
    operand: Expression


@dataclass(frozen=True)
class BinaryExpression:
    left: Expression
    operator: str
    right: Expression


@dataclass(frozen=True)
class FunctionCall:
    name: Identifier
    arguments: tuple[Expression, ...]
    position: int = 0


@dataclass(frozen=True)
class Wildcard:
    qualifier: Identifier | None = None


Expression = (
    Literal
    | Identifier
    | ParameterReference
    | UnaryExpression
    | BinaryExpression
    | FunctionCall
    | Wildcard
    | None
)


@dataclass(frozen=True)
class SelectItem:
    expression: Expression
    alias: str | None = None


@dataclass(frozen=True)
class SelectStatement:
    items: tuple[SelectItem, ...]
    source: Identifier | None = None
    predicate: Expression | None = None


@dataclass(frozen=True)
class FunctionDefinition:
    name: Identifier
    parameters: tuple[Parameter, ...]
    return_type: DataType
    declarations: tuple[Parameter, ...]
    statements: tuple[FunctionStatement, ...]


@dataclass(frozen=True)
class Assignment:
    target: ParameterReference
    value: Expression


@dataclass(frozen=True)
class Conditional:
    condition: Expression
    then_statements: tuple[FunctionStatement, ...]
    else_statements: tuple[FunctionStatement, ...] = ()


@dataclass(frozen=True)
class Return:
    value: Expression


FunctionStatement = Assignment | Conditional | Return


@dataclass(frozen=True)
class ViewDefinition:
    name: Identifier
    query: SelectStatement


@dataclass(frozen=True)
class ProcedureDefinition:
    name: Identifier
    parameters: tuple[Parameter, ...]


Definition = None | FunctionDefinition | ViewDefinition | ProcedureDefinition
