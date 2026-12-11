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
    "BETWEEN": 3,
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
    output: bool = False


@dataclass(frozen=True)
class LocalVariable:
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
class RowCount:
    """T-SQL @@ROWCOUNT, read right after a statement that affects rows."""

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
class BetweenExpression:
    expression: Expression
    lower: Expression
    upper: Expression


@dataclass(frozen=True)
class InExpression:
    expression: Expression
    values: tuple[Expression, ...]
    negated: bool = False


@dataclass(frozen=True)
class FunctionCall:
    name: Identifier
    arguments: tuple[Expression, ...]
    position: int = 0
    window_order: tuple[OrderByItem, ...] | None = None


@dataclass(frozen=True)
class OrderByItem:
    expression: Expression
    direction: str | None = None


@dataclass(frozen=True)
class IsNull:
    expression: Expression
    negated: bool = False


@dataclass(frozen=True)
class CaseExpression:
    operand: Expression | None
    branches: tuple[tuple[Expression, Expression], ...]
    else_expression: Expression | None = None


@dataclass(frozen=True)
class Wildcard:
    qualifier: Identifier | None = None


Expression = (
    Literal
    | Identifier
    | ParameterReference
    | RowCount
    | UnaryExpression
    | BinaryExpression
    | BetweenExpression
    | InExpression
    | FunctionCall
    | IsNull
    | CaseExpression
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
    source: TableReference | None = None
    joins: tuple[Join, ...] = ()
    predicate: Expression | None = None
    group_by: tuple[Expression, ...] = ()
    order_by: tuple[OrderByItem, ...] = ()
    ctes: tuple[CommonTableExpression, ...] = ()


@dataclass(frozen=True)
class CommonTableExpression:
    name: Identifier
    query: SelectStatement
    columns: tuple[Identifier, ...] = ()


@dataclass(frozen=True)
class TableReference:
    name: Identifier
    alias: str | None = None


@dataclass(frozen=True)
class Join:
    kind: str
    table: TableReference
    condition: Expression


@dataclass(frozen=True)
class FunctionDefinition:
    name: Identifier
    parameters: tuple[Parameter, ...]
    return_type: DataType
    declarations: tuple[LocalVariable, ...]
    statements: tuple[Statement, ...]


@dataclass(frozen=True)
class Assignment:
    target: ParameterReference
    value: Expression


@dataclass(frozen=True)
class Conditional:
    condition: Expression
    then_statements: tuple[Statement, ...]
    else_statements: tuple[Statement, ...] = ()


@dataclass(frozen=True)
class Return:
    """RETURN; value is None only for a bare RETURN in a Procedure."""

    value: Expression


@dataclass(frozen=True)
class Declaration:
    variables: tuple[LocalVariable, ...]


@dataclass(frozen=True)
class NoOp:
    """A supported source command with no PostgreSQL equivalent."""


@dataclass(frozen=True)
class Throw:
    error_number: int
    message: Expression
    state: int


@dataclass(frozen=True)
class ColumnDefinition:
    name: Identifier
    data_type: DataType
    nullable: bool = True


@dataclass(frozen=True)
class CreateTempTable:
    table: Identifier
    columns: tuple[ColumnDefinition, ...]


@dataclass(frozen=True)
class DropTable:
    table: Identifier


@dataclass(frozen=True)
class Insert:
    table: Identifier
    columns: tuple[Identifier, ...]
    values: tuple[Expression, ...] = ()
    query: SelectStatement | None = None


@dataclass(frozen=True)
class Update:
    table: Identifier
    assignments: tuple[tuple[Identifier, Expression], ...]
    predicate: Expression | None = None


@dataclass(frozen=True)
class Delete:
    table: Identifier
    predicate: Expression | None = None


@dataclass(frozen=True)
class Query:
    select: SelectStatement


@dataclass(frozen=True)
class SelectAssignment:
    """SELECT @a = x, @b = y FROM ...; targets[i] receives select.items[i]."""

    targets: tuple[ParameterReference, ...]
    select: SelectStatement


Statement = (
    Assignment | Conditional | Return | Declaration | NoOp | Throw | CreateTempTable
    | DropTable | Insert | Update | Delete | Query | SelectAssignment
)

ROW_AFFECTING_STATEMENTS = (Insert, Update, Delete, SelectAssignment)


@dataclass(frozen=True)
class ViewDefinition:
    name: Identifier
    query: SelectStatement


@dataclass(frozen=True)
class ProcedureDefinition:
    name: Identifier
    parameters: tuple[Parameter, ...]
    declarations: tuple[LocalVariable, ...] = ()
    statements: tuple[Statement, ...] = ()


Definition = None | FunctionDefinition | ViewDefinition | ProcedureDefinition
