"""Syntax tree for the supported SQL Server definition subset."""

from __future__ import annotations

import dataclasses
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
    max_length: bool = False  # VARCHAR(MAX), NVARCHAR(MAX), VARBINARY(MAX)


@dataclass(frozen=True)
class Parameter:
    name: str
    data_type: DataType
    position: int = 0
    output: bool = False
    default: Literal | UnaryExpression | None = None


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
class FetchStatus:
    """T-SQL @@FETCH_STATUS: 0 when the last FETCH returned a row, else -1."""

    position: int = 0


@dataclass(frozen=True)
class ScopeIdentity:
    """SCOPE_IDENTITY() read right after an INSERT ... VALUES into table."""

    table: Identifier
    position: int = 0


@dataclass(frozen=True)
class Cast:
    expression: Expression
    data_type: DataType
    style: int | None = None  # CONVERT(type, value, style)
    style_source_type: DataType | None = None  # the value's type, which the style formats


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
    window_order: tuple[OrderByItem, ...] | None = None  # None: no OVER
    distinct: bool = False
    window_partition: tuple[Expression, ...] = ()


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


@dataclass(frozen=True)
class Subquery:
    """A subquery in an expression; it may be correlated.

    Scalar (one column, at most one row) unless ``exists``: then it is the
    predicate EXISTS (subquery), whose columns are never read.
    """

    select: SelectStatement
    position: int = 0
    # CTEs of the enclosing query, bound when it is rendered.
    outer_ctes: frozenset[str] = frozenset()
    exists: bool = False


Expression = (
    Literal
    | Identifier
    | ParameterReference
    | RowCount
    | FetchStatus
    | ScopeIdentity
    | Cast
    | UnaryExpression
    | BinaryExpression
    | BetweenExpression
    | InExpression
    | FunctionCall
    | IsNull
    | CaseExpression
    | Wildcard
    | Subquery
    | None
)


@dataclass(frozen=True)
class SelectItem:
    expression: Expression
    alias: str | None = None


@dataclass(frozen=True)
class Top:
    """TOP n [WITH TIES]: at most ``count`` rows, in the query's ORDER BY."""

    count: Expression
    with_ties: bool = False


@dataclass(frozen=True)
class SelectStatement:
    items: tuple[SelectItem, ...]
    source: TableReference | None = None
    joins: tuple[Join, ...] = ()
    predicate: Expression | None = None
    group_by: tuple[Expression, ...] = ()
    order_by: tuple[OrderByItem, ...] = ()
    ctes: tuple[CommonTableExpression, ...] = ()
    distinct: bool = False
    top: Top | None = None  # None also for TOP 100 PERCENT: every row
    # UNION [ALL] / EXCEPT / INTERSECT, left to right (INTERSECT binds first in
    # both databases). ``top`` limits only this first branch; ``order_by``,
    # with set operations, orders the whole result.
    set_operations: tuple["SetOperation", ...] = ()


@dataclass(frozen=True)
class SetOperation:
    operator: str  # UNION, UNION ALL, EXCEPT or INTERSECT
    query: SelectStatement


@dataclass(frozen=True)
class CommonTableExpression:
    name: Identifier
    query: SelectStatement
    columns: tuple[Identifier, ...] = ()


@dataclass(frozen=True)
class TableReference:
    name: Identifier
    alias: str | None = None
    update_lock: bool = False  # WITH (UPDLOCK[, HOLDLOCK]) (ADR 0009)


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
class While:
    condition: Expression
    statements: tuple[Statement, ...]


@dataclass(frozen=True)
class DeclareCursor:
    name: str
    select: SelectStatement
    position: int = 0


@dataclass(frozen=True)
class OpenCursor:
    """OPEN right after DECLARE CURSOR; carries the cursor query."""

    name: str
    select: SelectStatement


@dataclass(frozen=True)
class Fetch:
    """FETCH NEXT FROM cursor INTO targets; targets[i] receives column i."""

    cursor: str
    targets: tuple[ParameterReference, ...]


@dataclass(frozen=True)
class CloseCursor:
    name: str


@dataclass(frozen=True)
class DeallocateCursor:
    name: str


@dataclass(frozen=True)
class ExecuteArgument:
    value: Expression
    name: str | None = None
    output: bool = False


@dataclass(frozen=True)
class Execute:
    """EXEC of another Procedure; T-SQL copies back only OUTPUT arguments."""

    procedure: Identifier
    arguments: tuple[ExecuteArgument, ...]


@dataclass(frozen=True)
class TryCatch:
    """BEGIN TRY/CATCH; transaction control of the ADR 0002 pattern is removed."""

    try_statements: tuple[Statement, ...]
    catch_statements: tuple[Statement, ...]


@dataclass(frozen=True)
class BeginTransaction:
    position: int = 0


@dataclass(frozen=True)
class CommitTransaction:
    position: int = 0


@dataclass(frozen=True)
class RollbackTransaction:
    position: int = 0
    guarded: bool = False  # under IF @@TRANCOUNT > 0 or IF XACT_STATE() <> 0


@dataclass(frozen=True)
class Rethrow:
    """THROW; without arguments inside BEGIN CATCH."""


@dataclass(frozen=True)
class Return:
    """RETURN; value is None only for a bare RETURN in a Procedure."""

    value: Expression


@dataclass(frozen=True)
class Declaration:
    variables: tuple[LocalVariable, ...]
    # DECLARE @x T = value: assigned where the DECLARE runs, in source order.
    initializers: tuple[Assignment, ...] = ()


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
    primary_key: bool = False


@dataclass(frozen=True)
class CreateTempTable:
    table: Identifier
    columns: tuple[ColumnDefinition, ...]


@dataclass(frozen=True)
class CreateTempTableAs:
    """SELECT ... INTO #table."""

    table: Identifier
    select: SelectStatement


@dataclass(frozen=True)
class DropTable:
    table: Identifier
    if_exists: bool = False


@dataclass(frozen=True)
class Insert:
    table: Identifier
    columns: tuple[Identifier, ...]
    values: tuple[Expression, ...] = ()
    query: SelectStatement | None = None
    row_count_read: bool = False  # its row count is read by the next statement (@@ROWCOUNT)


@dataclass(frozen=True)
class Update:
    """UPDATE; with source, it is UPDATE alias ... FROM source INNER JOIN joins."""

    table: Identifier
    assignments: tuple[tuple[Identifier, Expression], ...]
    predicate: Expression | None = None
    source: TableReference | None = None
    joins: tuple[Join, ...] = ()
    ctes: tuple[CommonTableExpression, ...] = ()
    row_count_read: bool = False  # its row count is read by the next statement (@@ROWCOUNT)


@dataclass(frozen=True)
class Delete:
    table: Identifier
    predicate: Expression | None = None
    row_count_read: bool = False  # its row count is read by the next statement (@@ROWCOUNT)


@dataclass(frozen=True)
class Query:
    select: SelectStatement


@dataclass(frozen=True)
class SelectAssignment:
    """SELECT @a = x, @b = y FROM ...; targets[i] receives select.items[i]."""

    targets: tuple[ParameterReference, ...]
    select: SelectStatement
    row_count_read: bool = False  # its row count is read by the next statement (@@ROWCOUNT)


Statement = (
    Assignment | Conditional | While | Return | Declaration | NoOp | Throw | CreateTempTable
    | CreateTempTableAs
    | DropTable | Insert | Update | Delete | Query | SelectAssignment | Execute
    | DeclareCursor | OpenCursor | Fetch | CloseCursor | DeallocateCursor
    | TryCatch | BeginTransaction | CommitTransaction | RollbackTransaction | Rethrow
)

TRANSACTION_STATEMENTS = (BeginTransaction, CommitTransaction, RollbackTransaction)

ROW_AFFECTING_STATEMENTS = (Insert, Update, Delete, SelectAssignment)
DATA_CHANGING_STATEMENTS = (
    Insert, Update, Delete, Execute, CreateTempTable, CreateTempTableAs, DropTable
)


def is_text_literal(expression: Expression | None) -> bool:
    """A T-SQL string literal ('…' or N'…'), kept quoted in Literal.value."""
    return isinstance(expression, Literal) and expression.value.startswith("'")


def changes_only_temporary_table(statement: Statement) -> bool:
    """A data-changing statement whose effect ends with the session's #table."""
    if isinstance(statement, (CreateTempTable, CreateTempTableAs)):
        return True
    if isinstance(statement, (DropTable, Insert, Update, Delete)):
        return statement.table.parts[-1].startswith("#")
    return False


def nested_blocks(statement: Statement) -> tuple[tuple[Statement, ...], ...]:
    """Statement blocks directly nested in a statement, in source order."""
    if isinstance(statement, Conditional):
        return (statement.then_statements, statement.else_statements)
    if isinstance(statement, While):
        return (statement.statements,)
    if isinstance(statement, TryCatch):
        return (statement.try_statements, statement.catch_statements)
    return ()


def all_statements(statements: tuple[Statement, ...]):
    """Every statement, including nested ones, in source order."""
    for statement in statements:
        yield statement
        for block in nested_blocks(statement):
            yield from all_statements(block)


@dataclass(frozen=True)
class TableFunctionDefinition:
    """An inline table-valued Function: RETURNS TABLE AS RETURN <query>."""

    name: Identifier
    parameters: tuple[Parameter, ...]
    query: SelectStatement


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


Definition = (
    None | FunctionDefinition | TableFunctionDefinition | ViewDefinition | ProcedureDefinition
)


def child_expressions(expression: Expression) -> tuple[Expression, ...]:
    """The expressions directly inside ``expression``, subqueries included."""
    if isinstance(expression, UnaryExpression):
        return (expression.operand,)
    if isinstance(expression, BinaryExpression):
        return (expression.left, expression.right)
    if isinstance(expression, BetweenExpression):
        return (expression.expression, expression.lower, expression.upper)
    if isinstance(expression, InExpression):
        return (expression.expression, *expression.values)
    if isinstance(expression, IsNull):
        return (expression.expression,)
    if isinstance(expression, FunctionCall):
        return (
            *expression.arguments,
            *expression.window_partition,
            *(item.expression for item in expression.window_order or ()),
        )
    if isinstance(expression, Cast):
        return (expression.expression,)
    if isinstance(expression, CaseExpression):
        return (
            expression.operand,
            *(part for branch in expression.branches for part in branch),
            expression.else_expression,
        )
    if isinstance(expression, Subquery):
        return query_expressions(expression.select)
    return ()


def query_expressions(query: SelectStatement) -> tuple[Expression, ...]:
    """The expressions a SELECT evaluates, without those of its CTEs."""
    return (
        *(item.expression for item in query.items),
        *(join.condition for join in query.joins),
        query.predicate,
        *query.group_by,
        *(item.expression for item in query.order_by),
        query.top.count if query.top is not None else None,
        *(
            expression
            for operation in query.set_operations
            for expression in query_expressions(operation.query)
        ),
    )


LOCKING_STATEMENTS = (Query, SelectAssignment, CreateTempTableAs)


def locked_tables(select: SelectStatement) -> tuple[TableReference, ...]:
    """Tables of a statement-level SELECT read WITH (UPDLOCK)."""
    return tuple(
        table
        for table in (select.source, *(join.table for join in select.joins))
        if table is not None and table.update_lock
    )


def walk(node):
    """Every syntax-tree node inside ``node``, depth first."""
    if isinstance(node, tuple):
        for item in node:
            yield from walk(item)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        yield node
        for field in dataclasses.fields(node):
            yield from walk(getattr(node, field.name))
