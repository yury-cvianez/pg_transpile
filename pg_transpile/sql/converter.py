"""Render supported SQL syntax trees as PostgreSQL definitions."""

import dataclasses
import re

from . import ast
from .dates import date_function_type, is_date_function, render_date_function, style_to_char
from .errors import TranspileError


_TYPE_NAMES = {
    "BIGINT": "BIGINT",
    "BIT": "SMALLINT",
    "CHAR": "CHAR",
    "DATE": "DATE",
    "DECIMAL": "NUMERIC",
    "DATETIME": "TIMESTAMP",
    "DATETIME2": "TIMESTAMP",
    "FLOAT": "DOUBLE PRECISION",
    "INT": "INTEGER",
    "INTEGER": "INTEGER",
    "NCHAR": "CHAR",
    "NVARCHAR": "VARCHAR",
    "NUMERIC": "NUMERIC",
    "REAL": "REAL",
    "SMALLDATETIME": "TIMESTAMP",
    "SMALLINT": "SMALLINT",
    "SMALLMONEY": "NUMERIC",
    "MONEY": "NUMERIC",
    "TIME": "TIME",
    "TEXT": "TEXT",
    "NTEXT": "TEXT",
    "XML": "XML",
    "TINYINT": "SMALLINT",
    "UNIQUEIDENTIFIER": "UUID",
    "BINARY": "BYTEA",
    "VARBINARY": "BYTEA",
    "VARCHAR": "VARCHAR",
}
_FUNCTION_NAMES = {
    "ABS": "abs",
    "AVG": "avg",
    "CEILING": "ceiling",
    "COALESCE": "coalesce",
    "COUNT": "count",
    "DENSE_RANK": "dense_rank",
    "FLOOR": "floor",
    "LAG": "lag",
    "LEAD": "lead",
    "LOWER": "lower",
    "MAX": "max",
    "MIN": "min",
    "NTILE": "ntile",
    "NULLIF": "nullif",
    "RANK": "rank",
    "REPLACE": "replace",
    "ROUND": "round",
    "ROW_NUMBER": "row_number",
    "SUBSTRING": "substring",
    "SUM": "sum",
    "TRIM": "trim",
    "UPPER": "upper",
    "ISNULL": "coalesce",
    "LEN": "length",
    "GETDATE": "now",
    "SYSDATETIME": "now",
    "CHARINDEX": "strpos",
    "CONCAT": "concat",
    "LTRIM": "ltrim",
    "RTRIM": "rtrim",
}
_LOCAL_VARIABLE_BLOCK = "__locals"
_ROW_COUNT_VARIABLE = "__row_count"
_ASSIGNMENT_ROW_VARIABLE = "__assignment_row"
_COPY_PREFIX = "__copy_"
_FETCH_ROW_VARIABLE = "__fetch_row"
_FETCH_STATUS_VARIABLE = "__fetch_status"

def _rewrite_charindex(args: list[str], source: str) -> str:
    if len(args) not in (2, 3):
        raise TranspileError("CHARINDEX exige 2 ou 3 argumentos", source, 0)
    if len(args) == 3:
        raise TranspileError("CHARINDEX com posição inicial não suportado", source, 0)
    return f"STRPOS({args[1]}, {args[0]})"
def _rewrite_object_id(args: list[str], source: str) -> str:
    """OBJECT_ID('tempdb..#name') IS [NOT] NULL: does the session temp table exist?"""
    match = re.fullmatch(r"'tempdb\.\.#([^#'][^']*)'", args[0]) if len(args) == 1 else None
    if match is None:
        raise TranspileError(
            "OBJECT_ID só é suportado como OBJECT_ID('tempdb..#tabela')", source, 0
        )
    return f"to_regclass({_literal('pg_temp.' + _quote(match.group(1)))})"


def _rewrite_error_message(args: list[str], source: str) -> str:
    """ERROR_MESSAGE() in BEGIN CATCH: the message of the error being handled."""
    if args:
        raise TranspileError("ERROR_MESSAGE não recebe argumentos", source, 0)
    return "SQLERRM"


_FUNCTION_REWRITES = {
    "CHARINDEX": _rewrite_charindex,
    "ERROR_MESSAGE": _rewrite_error_message,
    "OBJECT_ID": _rewrite_object_id,
}


def is_builtin_function(name: ast.Identifier) -> bool:
    """A T-SQL function the converter maps to PostgreSQL, not a user Function."""
    return len(name.parts) == 1 and (
        name.parts[0].upper() in _FUNCTION_NAMES
        or name.parts[0].upper() in _FUNCTION_REWRITES
        or is_date_function(name)
    )


def convert(
    definition: ast.Definition,
    source: str = "",
    *,
    source_schema: str | None = None,
    target_schema: str | None = None,
    result_columns: tuple[tuple[str, str], ...] | None = None,
) -> str:
    if isinstance(definition, ast.FunctionDefinition):
        parameters = _parameters(definition.parameters, source)
        variable_names = _variable_names(definition.parameters, definition.declarations)
        return_type = _data_type(definition.return_type, source)
        if (
            not definition.declarations
            and len(definition.statements) == 1
            and isinstance(definition.statements[0], ast.Return)
        ):
            body = "SELECT " + _expression(
                definition.statements[0].value,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
            )
            language = "SQL"
        else:
            local_variable_names = {
                variable.name.casefold() for variable in definition.declarations
            }
            body_lines = _routine_header(
                definition.parameters, definition.declarations, definition.statements, source
            )
            body_lines.append("BEGIN")
            body_lines.extend(
                _statements(
                    definition.statements,
                    source,
                    variable_names,
                    1,
                    source_schema,
                    target_schema,
                    variable_qualifier=definition.name.parts[-1],
                    local_variable_names=local_variable_names,
                )
            )
            body_lines.append("END;")
            body = "\n".join(body_lines)
            language = "plpgsql"
        delimiter = _dollar_delimiter("function", body)
        return (
            f"CREATE FUNCTION {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)}({parameters})\n"
            f"RETURNS {return_type}\n"
            f"LANGUAGE {language}\n"
            f"AS {delimiter}\n"
            f"{body}\n"
            f"{delimiter};"
        )
    if isinstance(definition, ast.TableFunctionDefinition):
        return _table_function(
            definition, source, source_schema, target_schema, result_columns
        )
    if isinstance(definition, ast.ViewDefinition):
        return (
            f"CREATE VIEW {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)} AS\n"
            f"{_select(definition.query, source, source_schema, target_schema)};"
        )
    if isinstance(definition, ast.ProcedureDefinition):
        if procedure_returns_table(definition):
            return _procedure_as_function(
                definition,
                source,
                source_schema,
                target_schema,
                result_columns,
            )
        cursor_names = _result_cursor_names(
            definition, _procedure_query_count(definition.statements)
        )
        result_cursors = _procedure_query_cursors(definition.statements, cursor_names)
        parameters = _parameters(definition.parameters, source)
        if cursor_names:
            output_parameters = ", ".join(
                f'OUT {_quote(name)} REFCURSOR' for name in cursor_names
            )
            parameters += (", " if parameters else "") + output_parameters
        variable_names = _variable_names(definition.parameters, definition.declarations)
        local_variable_names = {
            variable.name.casefold() for variable in definition.declarations
        }
        body_lines = _routine_header(
            definition.parameters, definition.declarations, definition.statements, source
        )
        body_lines.append("BEGIN")
        if definition.statements:
            body_lines.extend(
                _statements(
                    definition.statements,
                    source,
                    variable_names,
                    1,
                    source_schema,
                    target_schema,
                    procedure=True,
                    variable_qualifier=definition.name.parts[-1],
                    local_variable_names=local_variable_names,
                    result_cursors=result_cursors,
                    defer_temp_cleanup=bool(cursor_names),
                )
            )
        else:
            body_lines.append("    NULL;")
        body_lines.append("END;")
        name = _identifier(definition.name, source_schema, target_schema, source=source, qualify=True)
        body = "\n".join(body_lines)
        if cursor_names:
            # Result sets with OUTPUT values, or several result sets: a Function
            # whose OUT REFCURSOR parameters carry the results (ADR 0005).
            delimiter = _dollar_delimiter("function", body)
            return (
                f"CREATE FUNCTION {name}({parameters})\n"
                "LANGUAGE plpgsql\n"
                f"AS {delimiter}\n{body}\n{delimiter};"
            )
        return (
            f"CREATE PROCEDURE {name}({parameters})\n"
            "LANGUAGE plpgsql\n"
            f"AS $procedure$\n{body}\n$procedure$;"
        )
    raise TypeError(f"Unsupported AST node: {type(definition).__name__}")


def _metadata_result_columns(
    result_metadata: tuple[tuple[str, str], ...],
    queries: tuple[ast.SelectStatement, ...] | list[ast.SelectStatement],
    source: str,
) -> tuple[tuple[str, str], ...]:
    """PostgreSQL result columns from the SQL Server catalog's description."""
    if not result_metadata or any(not type_name for _, type_name in result_metadata):
        raise TranspileError("Metadados incompletos para o resultado", source, 0)
    columns = tuple(
        (name or f"column_{index}", postgres_data_type_from_sqlserver(type_name, source))
        for index, (name, type_name) in enumerate(result_metadata, start=1)
    )
    if any(
        len(query.items) != len(columns)
        and not (len(query.items) == 1 and isinstance(query.items[0].expression, ast.Wildcard))
        for query in queries
    ):
        raise TranspileError(
            "A quantidade de colunas do SELECT diverge dos metadados SQL Server",
            source,
            0,
        )
    return columns


def _table_function(
    definition: ast.TableFunctionDefinition,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
    result_metadata: tuple[tuple[str, str], ...] | None,
) -> str:
    """An inline table Function becomes a SQL table Function.

    Its result types come from the SQL Server catalog: inference from the
    query alone would guess wrong for CASE, windows and aggregates.
    """
    if result_metadata is None:
        raise TranspileError(
            "Metadados SQL Server necessários para as colunas da Function de tabela", source, 0
        )
    columns = _metadata_result_columns(result_metadata, (definition.query,), source)
    column_names = tuple(name.casefold() for name, _ in columns)
    if len(column_names) != len(set(column_names)):
        raise TranspileError("Colunas de resultado duplicadas não são suportadas", source, 0)
    # A parameter named like a result column would be the same OUT/IN name.
    parameter_renames = _result_function_parameter_renames(definition.parameters, columns)
    name = definition.name.parts[-1]
    body = _select(
        definition.query,
        source,
        source_schema,
        target_schema,
        variable_names=_variable_names(definition.parameters, ()),
        # Qualified, so a source column never shadows a parameter.
        variable_qualifier=name,
        variable_renames=parameter_renames,
        result_columns=columns,
    )
    return_columns = ", ".join(f"{_quote(column)} {type_name}" for column, type_name in columns)
    delimiter = _dollar_delimiter("function", body)
    return (
        f"CREATE FUNCTION {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)}"
        f"({_parameters(definition.parameters, source, parameter_renames)})\n"
        f"RETURNS TABLE ({return_columns})\n"
        "LANGUAGE SQL\n"
        f"AS {delimiter}\n{body}\n{delimiter};"
    )


def _procedure_as_function(
    definition: ast.ProcedureDefinition,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
    result_metadata: tuple[tuple[str, str], ...] | None,
) -> str:
    queries = _procedure_result_queries(definition.statements)

    if result_metadata is not None:
        columns = _metadata_result_columns(result_metadata, queries, source)
    else:
        columns = _infer_procedure_result_columns(definition, queries[0], source)
        for query in queries:
            for operation in query.set_operations:
                # Every branch is cast to the result types: a narrower guess
                # from one branch would truncate another branch's values.
                if _infer_procedure_result_columns(definition, operation.query, source) != columns:
                    raise TranspileError(
                        "Os ramos de UNION, EXCEPT ou INTERSECT têm tipos de resultado diferentes; "
                        "são necessários os metadados SQL Server",
                        source,
                        0,
                    )
        for query in queries[1:]:
            branch_columns = _infer_procedure_result_columns(definition, query, source)
            if branch_columns != columns:
                raise TranspileError(
                    "SELECTs alternativos da Procedure têm formatos de resultado diferentes",
                    source,
                    0,
                )
    column_names = tuple(name.casefold() for name, _ in columns)
    if len(column_names) != len(set(column_names)):
        raise TranspileError("Colunas de resultado duplicadas não são suportadas", source, 0)

    parameter_renames = _result_function_parameter_renames(
        (*definition.parameters, *definition.declarations), columns
    )
    parameters = _parameters(definition.parameters, source, parameter_renames)
    return_columns = ", ".join(
        f"{_quote(name)} {type_name}" for name, type_name in columns
    )
    variable_names = _variable_names(definition.parameters, definition.declarations)
    local_variable_names = {
        variable.name.casefold() for variable in definition.declarations
    }
    body_lines = _routine_header(
        definition.parameters, definition.declarations, definition.statements, source, parameter_renames
    )
    body_lines.append("BEGIN")
    body_lines.extend(
        _statements(
            definition.statements,
            source,
            variable_names,
            1,
            source_schema,
            target_schema,
            procedure=True,
            variable_qualifier=definition.name.parts[-1],
            local_variable_names=local_variable_names,
            function_result=True,
            variable_renames=parameter_renames,
            function_result_columns=columns,
        )
    )
    body_lines.append("    RETURN;")
    body_lines.append("END;")
    body = "\n".join(body_lines)
    delimiter = _dollar_delimiter("function", body)
    return (
        f"CREATE FUNCTION {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)}({parameters})\n"
        f"RETURNS TABLE ({return_columns})\n"
        "LANGUAGE plpgsql\n"
        f"AS {delimiter}\n{body}\n{delimiter};"
    )


def _statements(
    statements: tuple[ast.Statement, ...],
    source: str,
    variable_names: set[str],
    indent: int,
    source_schema: str | None = None,
    target_schema: str | None = None,
    **options,
) -> list[str]:
    """Render a block, capturing @@ROWCOUNT where the next statement reads it."""
    row_count = _local(_ROW_COUNT_VARIABLE)
    lines = []
    for index, statement in enumerate(statements):
        following = statements[index + 1] if index + 1 < len(statements) else None
        capture = following is not None and _reads_row_count(following)
        if isinstance(statement, ast.LOCKING_STATEMENTS) and ast.locked_tables(statement.select):
            lines.extend(
                _row_lock(statement.select, source, variable_names, indent, source_schema, target_schema, options)
            )
        lines.extend(
            _statement(
                statement,
                source,
                variable_names,
                indent,
                source_schema,
                target_schema,
                capture_row_count=capture,
                **options,
            )
        )
        if capture and isinstance(statement, (ast.Insert, ast.Update, ast.Delete)):
            lines.append(f"{'    ' * indent}GET DIAGNOSTICS {row_count} = ROW_COUNT;")
    return lines


def _row_lock(
    select: ast.SelectStatement,
    source: str,
    variable_names: set[str],
    indent: int,
    source_schema: str | None,
    target_schema: str | None,
    options: dict,
) -> list[str]:
    """Lock the rows a SELECT WITH (UPDLOCK) reads, before it runs (ADR 0009).

    A separate PERFORM keeps the SELECT as it is: PostgreSQL rejects FOR
    UPDATE together with aggregates, GROUP BY or DISTINCT.
    """
    if select.ctes:
        raise TranspileError("UPDLOCK em SELECT com WITH não é suportado", source, 0)
    if select.top is not None:
        # The lock would cover every matching row, not just the TOP ones.
        raise TranspileError("UPDLOCK em SELECT com TOP não é suportado", source, 0)
    lock_query = ast.SelectStatement(
        (ast.SelectItem(ast.Literal("1")),), select.source, select.joins, select.predicate
    )
    rendered = _select(
        lock_query,
        source,
        source_schema,
        target_schema,
        variable_names=variable_names,
        variable_qualifier=options.get("variable_qualifier"),
        variable_renames=options.get("variable_renames"),
        local_variable_names=options.get("local_variable_names"),
    )
    tables = ", ".join(
        _quote(table.alias or table.name.parts[-1].lstrip("#")) for table in ast.locked_tables(select)
    )
    pad = "    " * indent
    query = "PERFORM" + rendered.removeprefix("SELECT")
    return [pad + query.replace("\n", "\n" + pad) + f"\n{pad}FOR UPDATE OF {tables};"]


def _statement(
    statement: ast.Statement,
    source: str,
    variable_names: set[str],
    indent: int,
    source_schema: str | None = None,
    target_schema: str | None = None,
    *,
    procedure: bool = False,
    variable_qualifier: str | None = None,
    result_cursors: dict[int, str] | None = None,
    defer_temp_cleanup: bool = False,
    function_result: bool = False,
    variable_renames: dict[str, str] | None = None,
    function_result_columns: tuple[tuple[str, str], ...] | None = None,
    local_variable_names: set[str] | None = None,
    capture_row_count: bool = False,
) -> list[str]:
    pad = "    " * indent

    def render_block(statements: tuple[ast.Statement, ...]) -> list[str]:
        return _statements(
            statements,
            source,
            variable_names,
            indent + 1,
            source_schema,
            target_schema,
            procedure=procedure,
            variable_qualifier=variable_qualifier,
            local_variable_names=local_variable_names,
            result_cursors=result_cursors,
            defer_temp_cleanup=defer_temp_cleanup,
            function_result=function_result,
            variable_renames=variable_renames,
            function_result_columns=function_result_columns,
        )

    def render_select(query: ast.SelectStatement) -> str:
        return _select(
            query,
            source,
            source_schema,
            target_schema,
            variable_names=variable_names,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )

    def render_expression(expression: ast.Expression) -> str:
        return _expression(
            expression,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )

    if isinstance(statement, (ast.Assignment, ast.Declaration)):
        assignments = (
            statement.initializers if isinstance(statement, ast.Declaration) else (statement,)
        )
        return [
            f"{pad}{render_expression(assignment.target)} := "
            f"{render_expression(assignment.value)};"
            for assignment in assignments
        ]
    if isinstance(statement, ast.Return):
        if statement.value is None:
            return [f"{pad}RETURN;"]
        if procedure:
            raise TranspileError("RETURN com valor em Procedure não é suportado", source, 0)
        return [f"{pad}RETURN {render_expression(statement.value)};"]
    if isinstance(statement, ast.SelectAssignment):
        return _select_assignment(
            statement,
            source,
            pad,
            render_expression,
            capture_row_count,
            render_select,
        )
    if isinstance(statement, (ast.DeclareCursor, ast.DeallocateCursor)):
        return []
    if isinstance(statement, ast.OpenCursor):
        query, _ = _aliased_select(statement.select)
        rendered = render_select(query)
        inner = pad + "    "
        return [
            f"{pad}OPEN {_local(statement.name)} FOR",
            inner + rendered.replace("\n", "\n" + inner) + ";",
        ]
    if isinstance(statement, ast.Fetch):
        row = _local(_FETCH_ROW_VARIABLE)
        status = _local(_FETCH_STATUS_VARIABLE)
        fields = _value_fields(len(statement.targets))
        return [
            f"{pad}FETCH NEXT FROM {_local(statement.cursor)} INTO {row};",
            # T-SQL leaves the variables untouched when no row is fetched.
            f"{pad}IF FOUND THEN",
            *(
                f"{pad}    {render_expression(target)} := {row}.{_quote(field)};"
                for target, field in zip(statement.targets, fields)
            ),
            f"{pad}    {status} := 0;",
            f"{pad}ELSE",
            f"{pad}    {status} := -1;",
            f"{pad}END IF;",
        ]
    if isinstance(statement, ast.CloseCursor):
        return [f"{pad}CLOSE {_local(statement.name)};"]
    if isinstance(statement, ast.NoOp):
        return []
    if isinstance(statement, ast.Throw):
        if (
            not 50000 <= statement.error_number <= 99999
            or statement.error_number % 1000 == 0
        ):
            raise TranspileError(
                "Número do THROW não pode ser representado como SQLSTATE PostgreSQL",
                source,
                0,
            )
        if not 1 <= statement.state <= 255:
            raise TranspileError("Estado do THROW deve estar entre 1 e 255", source, 0)
        return [
            f"{pad}RAISE SQLSTATE '{statement.error_number:05d}' USING MESSAGE = "
            f"{render_expression(statement.message)}, DETAIL = 'T-SQL state {statement.state}';"
        ]
    if isinstance(statement, ast.CreateTempTable):
        columns = []
        for column in statement.columns:
            rendered = _identifier(column.name, source=source)
            rendered += " " + _data_type(column.data_type, source)
            if column.primary_key:
                rendered += " PRIMARY KEY"  # implies NOT NULL, as in SQL Server
            elif not column.nullable:
                rendered += " NOT NULL"
            columns.append(rendered)
        on_commit = " ON COMMIT DROP" if defer_temp_cleanup else ""
        table = _identifier(statement.table, source=source)
        lines = []
        if defer_temp_cleanup:
            lines.append(f"{pad}DROP TABLE IF EXISTS pg_temp.{table};")
        lines.append(f"{pad}CREATE TEMP TABLE {table} ({', '.join(columns)}){on_commit};")
        return lines
    if isinstance(statement, ast.CreateTempTableAs):
        table = _identifier(statement.table, source=source)
        query = _select(
            statement.select,
            source,
            source_schema,
            target_schema,
            variable_names=variable_names,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        lines = []
        if defer_temp_cleanup:
            lines.append(f"{pad}DROP TABLE IF EXISTS pg_temp.{table};")
        on_commit = " ON COMMIT DROP" if defer_temp_cleanup else ""
        lines.append(
            f"{pad}CREATE TEMP TABLE {table}{on_commit} AS\n"
            f"{pad}{query.replace(chr(10), chr(10) + pad)};"
        )
        return lines
    if isinstance(statement, ast.DropTable):
        if defer_temp_cleanup and statement.table.parts[-1].startswith("#"):
            return []
        table = _identifier(
            statement.table, source_schema, target_schema, source=source, qualify=True
        )
        if statement.if_exists:
            # Qualified so a missing temp table never resolves to a permanent one.
            return [f"{pad}DROP TABLE IF EXISTS pg_temp.{table};"]
        return [f"{pad}DROP TABLE {table};"]
    if isinstance(statement, ast.Query):
        if function_result:
            query = _select(
                statement.select,
                source,
                source_schema,
                target_schema,
                variable_names=variable_names,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
                result_columns=function_result_columns,
            )
            return [f"{pad}RETURN QUERY\n{pad}{query.replace(chr(10), chr(10) + pad)};"]
        cursor_name = (result_cursors or {}).get(id(statement))
        if not procedure or cursor_name is None:
            raise TranspileError("SELECT de resultado exige Procedure com cursor", source, 0)
        query = _select(
            statement.select,
            source,
            source_schema,
            target_schema,
            variable_names=variable_names,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        return [
            f"{pad}{_quote(cursor_name)} := '{cursor_name}';",
            f"{pad}OPEN {_quote(cursor_name)} FOR\n"
            f"{pad}{query.replace(chr(10), chr(10) + pad)};",
        ]
    if isinstance(statement, ast.Conditional):
        lines = []
        branch = statement
        first = True
        while True:
            condition = render_expression(branch.condition)
            lines.append(f"{pad}{'IF' if first else 'ELSIF'} {condition} THEN")
            lines.extend(render_block(branch.then_statements))
            first = False
            if (
                len(branch.else_statements) == 1
                and isinstance(branch.else_statements[0], ast.Conditional)
            ):
                branch = branch.else_statements[0]
                continue
            if branch.else_statements:
                lines.append(f"{pad}ELSE")
                lines.extend(render_block(branch.else_statements))
            break
        lines.append(f"{pad}END IF;")
        return lines
    if isinstance(statement, ast.Execute):
        lines = []
        arguments = []
        for argument in statement.arguments:
            value = render_expression(argument.value)
            if _passed_by_copy(argument):
                # PL/pgSQL CALL writes INOUT results back into any variable argument;
                # T-SQL does so only for OUTPUT ones.
                copy = _local(_COPY_PREFIX + argument.value.name)
                lines.append(f"{pad}{copy} := {value};")
                value = copy
            arguments.append(value if argument.name is None else f"{_quote(argument.name)} => {value}")
        procedure_name = _identifier(
            statement.procedure, source_schema, target_schema, source=source, qualify=True
        )
        lines.append(f"{pad}CALL {procedure_name}({', '.join(arguments)});")
        return lines
    if isinstance(statement, ast.TryCatch):
        return [
            f"{pad}BEGIN",
            *render_block(statement.try_statements),
            f"{pad}EXCEPTION WHEN OTHERS THEN",
            *render_block(statement.catch_statements),
            f"{pad}END;",
        ]
    if isinstance(statement, ast.Rethrow):
        return [f"{pad}RAISE;"]
    if isinstance(statement, ast.While):
        return [
            f"{pad}WHILE {render_expression(statement.condition)} LOOP",
            *render_block(statement.statements),
            f"{pad}END LOOP;",
        ]
    if isinstance(statement, ast.Insert):
        table = _identifier(
            statement.table, source_schema, target_schema, source=source, qualify=True
        )
        columns = ", ".join(
            _identifier(column, source_schema, target_schema, source=source)
            for column in statement.columns
        )
        values = ", ".join(render_expression(value) for value in statement.values)
        if statement.query is not None:
            query = _select(
                statement.query,
                source,
                source_schema,
                target_schema,
                variable_names=variable_names,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
            )
            column_clause = f" ({columns})" if columns else ""
            return [
                f"{pad}INSERT INTO {table}{column_clause}\n"
                f"{pad}{query.replace(chr(10), chr(10) + pad)};"
            ]
        return [f"{pad}INSERT INTO {table} ({columns}) VALUES ({values});"]
    if isinstance(statement, ast.Update):
        cte_clause, cte_names = _cte_clause(
            statement.ctes,
            source,
            source_schema,
            target_schema,
            None,
            variable_names=variable_names,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        assignments = ", ".join(
            _identifier(column, source_schema, target_schema, source=source) + " = "
            + render_expression(value)
            for column, value in statement.assignments
        )
        if statement.source is None:
            table = _identifier(
                statement.table, source_schema, target_schema, source=source, qualify=True
            )
            rendered = f"{cte_clause}UPDATE {table} SET {assignments}"
            if statement.predicate is not None:
                rendered += " WHERE " + render_expression(statement.predicate)
            return [pad + rendered.replace("\n", "\n" + pad) + ";"]
        # T-SQL UPDATE alias ... FROM t alias INNER JOIN x ON c: PostgreSQL takes
        # the joined tables in FROM and their ON conditions in WHERE.
        target = _table_reference(statement.source, source, source_schema, target_schema, cte_names)
        rendered = f"{cte_clause}UPDATE {target} SET {assignments}"
        if statement.joins:
            rendered += "\nFROM " + ", ".join(
                _table_reference(join.table, source, source_schema, target_schema, cte_names)
                for join in statement.joins
            )
        conditions = [join.condition for join in statement.joins]
        if statement.predicate is not None:
            conditions.append(statement.predicate)
        if conditions:
            predicate = conditions[0]
            for condition in conditions[1:]:
                predicate = ast.BinaryExpression(predicate, "AND", condition)
            rendered += "\nWHERE " + render_expression(predicate)
        return [pad + rendered.replace("\n", "\n" + pad) + ";"]
    if isinstance(statement, ast.Delete):
        table = _identifier(
            statement.table, source_schema, target_schema, source=source, qualify=True
        )
        rendered = f"{pad}DELETE FROM {table}"
        if statement.predicate is not None:
            rendered += " WHERE " + render_expression(statement.predicate)
        return [rendered + ";"]
    raise TranspileError(f"Comando não suportado: {type(statement).__name__}", source, 0)


def _select_assignment(
    statement: ast.SelectAssignment,
    source: str,
    pad: str,
    render_expression,
    capture_row_count: bool,
    render_select,
) -> list[str]:
    """Assign like T-SQL: the last row wins and zero rows keep the old values."""
    row = _local(_ASSIGNMENT_ROW_VARIABLE)
    row_count = _local(_ROW_COUNT_VARIABLE)
    query, fields = _aliased_select(statement.select)
    inner = pad + "    "
    lines = [f"{pad}{row_count} := 0;"] if capture_row_count else []
    lines.append(f"{pad}FOR {row} IN")
    lines.append(inner + render_select(query).replace("\n", "\n" + inner))
    lines.append(f"{pad}LOOP")
    for target, field in zip(statement.targets, fields):
        lines.append(f"{inner}{render_expression(target)} := {row}.{_quote(field)};")
    if capture_row_count:
        lines.append(f"{inner}{row_count} := {row_count} + 1;")
    lines.append(f"{pad}END LOOP;")
    return lines


def _passed_by_copy(argument: ast.ExecuteArgument) -> bool:
    return not argument.output and isinstance(argument.value, ast.ParameterReference)


def _value_fields(count: int) -> tuple[str, ...]:
    return tuple(f"__value_{index}" for index in range(1, count + 1))


def _aliased_select(select: ast.SelectStatement) -> tuple[ast.SelectStatement, tuple[str, ...]]:
    """Name the result columns __value_1.. so a RECORD can be read by position."""
    fields = _value_fields(len(select.items))
    items = tuple(ast.SelectItem(item.expression, field) for item, field in zip(select.items, fields))
    return dataclasses.replace(select, items=items), fields


def _routine_header(
    parameters: tuple[ast.Parameter, ...],
    declarations: tuple[ast.LocalVariable, ...],
    statements: tuple[ast.Statement, ...],
    source: str,
    name_overrides: dict[str, str] | None = None,
) -> list[str]:
    """Body start: conflict rule, block label and DECLARE section.

    Every variable reference is rendered qualified, so an unqualified name inside
    a query is always a column; use_column tells PL/pgSQL so.
    """
    hidden = []
    if _any_statement(statements, lambda item: isinstance(item, ast.SelectAssignment)):
        hidden.append((_ASSIGNMENT_ROW_VARIABLE, "RECORD"))
    if _any_statement(statements, _reads_row_count):
        hidden.append((_ROW_COUNT_VARIABLE, "INTEGER"))
    variable_types = {
        variable.name.casefold(): variable.data_type for variable in (*parameters, *declarations)
    }
    copies: dict[str, str] = {}
    for statement in ast.all_statements(statements):
        if isinstance(statement, ast.Execute):
            for argument in statement.arguments:
                if _passed_by_copy(argument):
                    data_type = variable_types.get(argument.value.name.casefold())
                    if data_type is None:
                        raise TranspileError(
                            f"Parâmetro não declarado: @{argument.value.name}",
                            source,
                            argument.value.position,
                        )
                    copies.setdefault(
                        (_COPY_PREFIX + argument.value.name).casefold(),
                        (_COPY_PREFIX + argument.value.name, _data_type(data_type, source)),
                    )
    hidden.extend(copies.values())
    if _any_statement(statements, lambda item: isinstance(item, ast.Fetch)):
        hidden.append((_FETCH_ROW_VARIABLE, "RECORD"))
        hidden.append((_FETCH_STATUS_VARIABLE, "INTEGER := -1"))
    variable_names = {variable.name.casefold() for variable in (*parameters, *declarations)}
    cursors = []
    for statement in ast.all_statements(statements):
        if isinstance(statement, ast.DeclareCursor):
            if statement.name.casefold() in variable_names:
                raise TranspileError(
                    f"Cursor com o mesmo nome de variável: {statement.name}",
                    source,
                    statement.position,
                )
            cursors.append((statement.name, "REFCURSOR"))
    hidden[:0] = cursors
    for variable in (*parameters, *declarations):
        if variable.name.casefold() in {name.casefold() for name, _ in hidden}:
            raise TranspileError(
                f"Nome de variável reservado pelo transpilador: @{variable.name}",
                source,
                variable.position,
            )
    lines = _declarations(declarations, source, name_overrides)
    if hidden:
        lines = lines or ["DECLARE"]
        lines.extend(f"    {_quote(name)} {type_name};" for name, type_name in hidden)
    if lines:
        lines.insert(0, f"<<{_LOCAL_VARIABLE_BLOCK}>>")
    return ["#variable_conflict use_column", *lines]


def _local(name: str) -> str:
    """Reference a variable declared in the routine's labelled block."""
    return _quote(_LOCAL_VARIABLE_BLOCK) + "." + _quote(name)


def _any_statement(statements: tuple[ast.Statement, ...], predicate) -> bool:
    return any(
        predicate(statement)
        or any(_any_statement(block, predicate) for block in ast.nested_blocks(statement))
        for statement in statements
    )


def _reads_row_count(statement: ast.Statement) -> bool:
    if isinstance(statement, ast.Assignment):
        return _contains_row_count(statement.value)
    if isinstance(statement, ast.Conditional):
        return _contains_row_count(statement.condition)
    return False


def _contains_row_count(expression: ast.Expression) -> bool:
    return isinstance(expression, ast.RowCount) or any(
        _contains_row_count(child) for child in ast.child_expressions(expression)
    )


def _parameter(
    parameter: ast.Parameter,
    source: str,
    name_overrides: dict[str, str] | None = None,
    after_default: bool = False,
) -> str:
    """Render one parameter; ``after_default`` marks one after a defaulted one.

    PostgreSQL requires every input parameter after one with DEFAULT to have
    one too, while T-SQL does not; a required parameter there gets DEFAULT
    NULL, which only changes calls that SQL Server would reject.
    """
    name = (name_overrides or {}).get(parameter.name.casefold(), parameter.name)
    mode = "INOUT " if parameter.output else ""
    rendered = f"{mode}{_quote(name)} {_data_type(parameter.data_type, source)}"
    if parameter.default is not None:
        return rendered + " DEFAULT " + _expression(parameter.default, source)
    if after_default:
        return rendered + " DEFAULT NULL"
    return rendered


def postgres_data_type(data_type: ast.DataType, source: str = "") -> str:
    """Render one supported source type as its PostgreSQL type."""
    return _data_type(data_type, source)


def postgres_data_type_from_sqlserver(type_name: str, source: str = "") -> str:
    """Convert a SQL Server result metadata type name to PostgreSQL."""
    max_length = re.fullmatch(r"\s*(?:n?varchar|varbinary)\(max\)\s*", type_name, re.IGNORECASE)
    if max_length:
        return "BYTEA" if "binary" in type_name.casefold() else "TEXT"
    match = re.fullmatch(
        r"\s*([A-Za-z][A-Za-z0-9_]*)(?:\((\d+)(?:\s*,\s*(\d+))?\))?\s*",
        type_name,
    )
    if match is None:
        if type_name.strip().casefold() in {"varchar(max)", "nvarchar(max)"}:
            return "TEXT"
        raise TranspileError(f"Tipo de resultado não suportado: {type_name}", source, 0)
    name = match.group(1).upper()
    arguments = tuple(int(value) for value in match.groups()[1:] if value is not None)
    if name == "MONEY":
        return "NUMERIC(19, 4)"
    if name == "SMALLMONEY":
        return "NUMERIC(10, 4)"
    if name in {"FLOAT", "BINARY", "VARBINARY", "UNIQUEIDENTIFIER", "TINYINT"}:
        arguments = ()
    if name == "TIME":
        precision = arguments[0] if arguments else 7
        if precision > 6:
            raise TranspileError(
                f"Precisão do tipo SQL Server não suportada: {type_name}", source, 0
            )
    return _data_type(ast.DataType(name, arguments), source)


def _parameters(
    parameters: tuple[ast.Parameter, ...],
    source: str,
    name_overrides: dict[str, str] | None = None,
) -> str:
    rendered = []
    after_default = False
    for parameter in parameters:
        rendered.append(_parameter(parameter, source, name_overrides, after_default))
        after_default = after_default or parameter.default is not None
    return ", ".join(rendered)


def _variable_names(
    parameters: tuple[ast.Parameter, ...],
    declarations: tuple[ast.LocalVariable, ...],
) -> set[str]:
    return {
        variable.name.casefold()
        for variable in (*parameters, *declarations)
    }


def _declarations(
    declarations: tuple[ast.LocalVariable, ...],
    source: str,
    name_overrides: dict[str, str] | None = None,
) -> list[str]:
    if not declarations:
        return []
    return [
        "DECLARE",
        *(
            f"    {_quote((name_overrides or {}).get(variable.name.casefold(), variable.name))} "
            f"{_data_type(variable.data_type, source)};"
            for variable in declarations
        ),
    ]


def _data_type(data_type: ast.DataType, source: str) -> str:
    if data_type.name == "DATETIME2" and (not data_type.arguments or data_type.arguments[0] > 6):
        # PostgreSQL keeps microseconds: the 7th digit (100 ns) is dropped (ADR 0007).
        return "TIMESTAMP"
    if data_type.max_length:
        return "BYTEA" if data_type.name == "VARBINARY" else "TEXT"
    if data_type.name in {"BINARY", "VARBINARY"}:
        return "BYTEA"  # BYTEA takes no length
    name = _TYPE_NAMES.get(data_type.name)
    if name is None:
        raise TranspileError(
            f"Tipo de dado não suportado: {data_type.name}", source, data_type.position
        )
    arguments = data_type.arguments
    if data_type.name in {"VARCHAR", "NVARCHAR", "NCHAR", "CHAR"} and not arguments:
        arguments = (1,)
    if data_type.name in {"VARCHAR", "NVARCHAR", "NCHAR", "CHAR"} and len(arguments) != 1:
        raise TranspileError(
            f"Tipo de dado exige tamanho: {data_type.name}", source, data_type.position
        )
    if data_type.name in {"DECIMAL", "NUMERIC"} and not arguments:
        arguments = (18, 0)
    if data_type.name in {"DECIMAL", "NUMERIC"} and len(arguments) not in {1, 2}:
        raise TranspileError(
            f"Tipo de dado exige precisão: {data_type.name}", source, data_type.position
        )
    if arguments:
        args = ", ".join(str(argument) for argument in arguments)
        return f"{name}({args})"
    return name


def _select(
    query: ast.SelectStatement,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
    *,
    variable_names: set[str] | None = None,
    variable_qualifier: str | None = None,
    variable_renames: dict[str, str] | None = None,
    local_variable_names: set[str] | None = None,
    cte_names: set[str] | None = None,
    result_columns: tuple[tuple[str, str], ...] | None = None,
) -> str:
    cte_clause, visible_cte_names = _cte_clause(
        query.ctes,
        source,
        source_schema,
        target_schema,
        cte_names,
        variable_names=variable_names,
        variable_qualifier=variable_qualifier,
        variable_renames=variable_renames,
        local_variable_names=local_variable_names,
    )
    if visible_cte_names:
        query = _bind_subquery_ctes(query, frozenset(visible_cte_names))

    items = []
    use_result_columns = (
        result_columns is not None
        and len(query.items) == len(result_columns)
        and not any(isinstance(item.expression, ast.Wildcard) for item in query.items)
    )
    for index, item in enumerate(query.items):
        rendered = _expression(
            item.expression,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        if use_result_columns:
            output_name, output_type = result_columns[index]
            if output_type == "SMALLINT" and _is_boolean_expression(item.expression):
                rendered = f"CASE ({rendered}) WHEN TRUE THEN 1 WHEN FALSE THEN 0 ELSE NULL END"
            else:
                rendered = f"CAST({rendered} AS {output_type})"
            rendered += f" AS {_quote(output_name)}"
        elif item.alias is not None:
            rendered += f" AS {_quote(item.alias)}"
        items.append(rendered)
    result = cte_clause + ("SELECT DISTINCT " if query.distinct else "SELECT ") + ", ".join(items)
    if query.source is not None:
        result += "\nFROM " + _table_reference(
            query.source, source, source_schema, target_schema, visible_cte_names
        )
    for join in query.joins:
        result += f"\n{join.kind} JOIN " + _table_reference(
            join.table, source, source_schema, target_schema, visible_cte_names
        )
        result += " ON " + _expression(
            join.condition,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
    if query.predicate is not None:
        result += "\nWHERE " + _expression(
            query.predicate,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
    if query.group_by:
        result += "\nGROUP BY " + ", ".join(
            _expression(
                expression,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
            )
            for expression in query.group_by
        )
    limit = ""
    if query.top is not None:
        count = _expression(
            query.top.count,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        if query.top.with_ties:
            limit = f"\nFETCH FIRST {count} ROWS WITH TIES"
        else:
            limit = f"\nLIMIT {count}"
    if query.set_operations:
        # TOP limits only the first branch: PostgreSQL needs it parenthesized.
        first = result.removeprefix(cte_clause)
        result = cte_clause + (f"({first}{limit})" if limit else first)
        limit = ""
        for operation in query.set_operations:
            branch = operation.query
            rendered = _select(
                branch,
                source,
                source_schema,
                target_schema,
                variable_names=variable_names,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
                cte_names=visible_cte_names,
                result_columns=result_columns,
            )
            if branch.top or branch.order_by or branch.set_operations or branch.ctes:
                rendered = f"({rendered})"
            result += f"\n{operation.operator}\n{rendered}"
    if query.order_by:
        result += "\nORDER BY " + ", ".join(
            _expression(
                item.expression,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
            ) + (f" {item.direction}" if item.direction else "")
            for item in query.order_by
        )
    return result + limit


def _bind_subquery_ctes(node, cte_names: frozenset[str]):
    """``node`` with each scalar subquery knowing the CTEs it may read.

    Nested subqueries are left alone: rendering their parent binds them.
    """
    if isinstance(node, ast.Subquery):
        return dataclasses.replace(node, outer_ctes=node.outer_ctes | cte_names)
    if isinstance(node, tuple):
        items = tuple(_bind_subquery_ctes(item, cte_names) for item in node)
        return node if all(new is old for new, old in zip(items, node)) else items
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    changes = {}
    for field in dataclasses.fields(node):
        value = getattr(node, field.name)
        new_value = _bind_subquery_ctes(value, cte_names)
        if new_value is not value:
            changes[field.name] = new_value
    return dataclasses.replace(node, **changes) if changes else node


def _cte_clause(
    ctes: tuple[ast.CommonTableExpression, ...],
    source: str,
    source_schema: str | None,
    target_schema: str | None,
    cte_names: set[str] | None,
    **variables,
) -> tuple[str, set[str]]:
    """WITH clause (empty without CTEs) and the CTE names visible after it."""
    visible_cte_names = set(cte_names or ())
    if not ctes:
        return "", visible_cte_names
    definitions = []
    for cte in ctes:
        columns = (
            " (" + ", ".join(_quote(column.parts[-1]) for column in cte.columns) + ")"
            if cte.columns
            else ""
        )
        cte_query = _select(
            cte.query, source, source_schema, target_schema, cte_names=visible_cte_names, **variables
        )
        definitions.append(f"{_quote(cte.name.parts[-1])}{columns} AS (\n{cte_query}\n)")
        visible_cte_names.add(cte.name.parts[-1].casefold())
    return "WITH " + ", ".join(definitions) + "\n", visible_cte_names


def _is_boolean_expression(expression: ast.Expression) -> bool:
    if isinstance(expression, (ast.BetweenExpression, ast.IsNull, ast.InExpression)):
        return True
    if isinstance(expression, ast.BinaryExpression):
        return expression.operator in {
            "=", "<>", "!=", "<", ">", "<=", ">=", "AND", "OR"
        }
    return isinstance(expression, ast.UnaryExpression) and expression.operator == "NOT"


def _table_reference(
    table: ast.TableReference,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
    cte_names: set[str] | None = None,
) -> str:
    is_cte = (
        len(table.name.parts) == 1
        and table.name.parts[0].casefold() in (cte_names or set())
    )
    rendered = _identifier(
        table.name,
        source_schema,
        target_schema,
        source=source,
        qualify=not is_cte,
    )
    if table.alias is not None:
        rendered += " AS " + _quote(table.alias)
    return rendered


def _expression(
    expression: ast.Expression,
    source: str,
    minimum_precedence: int = 0,
    variable_names: set[str] | None = None,
    source_schema: str | None = None,
    target_schema: str | None = None,
    variable_qualifier: str | None = None,
    variable_renames: dict[str, str] | None = None,
    local_variable_names: set[str] | None = None,
) -> str:
    if isinstance(expression, ast.Literal):
        return expression.value
    if isinstance(expression, ast.Subquery):
        return ("EXISTS (" if expression.exists else "(") + _select(
            expression.select,
            source,
            source_schema,
            target_schema,
            variable_names=variable_names,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
            cte_names=set(expression.outer_ctes),
        ) + ")"
    if isinstance(expression, ast.Identifier):
        return _column_reference(expression, source, source_schema, target_schema)
    if isinstance(expression, ast.ParameterReference):
        if variable_names is None or expression.name.casefold() not in variable_names:
            raise TranspileError(
                f"Parâmetro não declarado: @{expression.name}", source, expression.position
            )
        rendered = _quote(
            (variable_renames or {}).get(expression.name.casefold(), expression.name)
        )
        if expression.name.casefold() in (local_variable_names or set()):
            rendered = _quote(_LOCAL_VARIABLE_BLOCK) + "." + rendered
        elif variable_qualifier is not None:
            rendered = _quote(variable_qualifier) + "." + rendered
        return rendered
    if isinstance(expression, ast.RowCount):
        return _local(_ROW_COUNT_VARIABLE)
    if isinstance(expression, ast.FetchStatus):
        return _local(_FETCH_STATUS_VARIABLE)
    if isinstance(expression, ast.ScopeIdentity):
        table = _identifier(
            expression.table, source_schema, target_schema, source=source, qualify=True
        )
        # currval of the table's identity/serial sequence: like SCOPE_IDENTITY,
        # sequences used by triggers do not interfere.
        sequence = "pg_get_serial_sequence(attribute.attrelid::regclass::text, attribute.attname)"
        return (
            f"(SELECT currval({sequence}) FROM pg_catalog.pg_attribute AS attribute "
            f"WHERE attribute.attrelid = {_literal(table)}::regclass "
            "AND attribute.attnum > 0 AND NOT attribute.attisdropped "
            f"AND {sequence} IS NOT NULL)"
        )
    if isinstance(expression, ast.Cast):
        operand = _expression(
            expression.expression,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        data_type = expression.data_type
        if expression.style is not None:
            operand = style_to_char(operand, expression.style, expression.style_source_type, source)
        if data_type.name in {"CHAR", "NCHAR", "VARCHAR", "NVARCHAR"} and not data_type.arguments:
            # CAST/CONVERT default length in SQL Server is 30, not 1.
            data_type = dataclasses.replace(data_type, arguments=(30,))
        if data_type.name == "BIT":
            # SQL Server maps any non-zero value to 1 and keeps NULL; the
            # comparison evaluates the operand once.
            operand = f"CAST(({operand}) <> 0 AS INTEGER)"
        if data_type.name in {"TINYINT", "SMALLINT", "INT", "INTEGER", "BIGINT"}:
            # SQL Server truncates toward zero; PostgreSQL would round. NUMERIC
            # keeps text and large integers exact (trunc has no text version).
            operand = f"trunc(CAST({operand} AS NUMERIC))"
        return f"CAST({operand} AS {_data_type(data_type, source)})"
    if isinstance(expression, ast.InExpression):
        rendered_values = ", ".join(
            _expression(value, source, 0, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)
            for value in expression.values
        )
        rendered = (
            f"{_expression(expression.expression, source, 4, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)} "
            f"{'NOT ' if expression.negated else ''}IN ({rendered_values})"
        )
        return f"({rendered})" if minimum_precedence > 3 else rendered
    if isinstance(expression, ast.IsNull):
        operand = _expression(
            expression.expression,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
            variable_renames=variable_renames,
            local_variable_names=local_variable_names,
        )
        return f"{operand} IS {'NOT ' if expression.negated else ''}NULL"
    if isinstance(expression, ast.CaseExpression):
        operand = ""
        if expression.operand is not None:
            operand = " " + _expression(
                expression.operand,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
            )
        branches = "".join(
            " WHEN "
            + _expression(condition, source, variable_names=variable_names, source_schema=source_schema, target_schema=target_schema, variable_qualifier=variable_qualifier, variable_renames=variable_renames, local_variable_names=local_variable_names)
            + " THEN "
            + _expression(result, source, variable_names=variable_names, source_schema=source_schema, target_schema=target_schema, variable_qualifier=variable_qualifier, variable_renames=variable_renames, local_variable_names=local_variable_names)
            for condition, result in expression.branches
        )
        otherwise = ""
        if expression.else_expression is not None:
            otherwise = " ELSE " + _expression(
                expression.else_expression,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
            )
        return f"CASE{operand}{branches}{otherwise} END"
    if isinstance(expression, ast.Wildcard):
        if expression.qualifier is None:
            return "*"
        return _identifier(
            expression.qualifier, source_schema, target_schema, source=source
        ) + ".*"
    if isinstance(expression, ast.UnaryExpression):
        operand = _expression(
            expression.operand,
            source,
            6,
            variable_names,
            source_schema,
            target_schema,
            variable_qualifier,
            variable_renames,
            local_variable_names,
        )
        return f"{expression.operator} {operand}" if expression.operator == "NOT" else f"{expression.operator}{operand}"
    if isinstance(expression, ast.BinaryExpression):
        precedence = ast.BINARY_PRECEDENCE[expression.operator]
        rendered = (
            f"{_expression(expression.left, source, precedence, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)} {expression.operator} "
            f"{_expression(expression.right, source, precedence + 1, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)}"
        )
        return f"({rendered})" if precedence < minimum_precedence else rendered
    if isinstance(expression, ast.BetweenExpression):
        return (
            f"{_expression(expression.expression, source, 3, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)} "
            f"BETWEEN {_expression(expression.lower, source, 4, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)} "
            f"AND {_expression(expression.upper, source, 4, variable_names, source_schema, target_schema, variable_qualifier, variable_renames, local_variable_names)}"
        )
    if (
        isinstance(expression, ast.FunctionCall)
        and is_date_function(expression.name)
        and expression.window_order is None
    ):
        return render_date_function(
            expression,
            lambda argument: _expression(
                argument,
                source,
                6,
                variable_names,
                source_schema,
                target_schema,
                variable_qualifier,
                variable_renames,
                local_variable_names,
            ),
            source,
        )
    if isinstance(expression, ast.FunctionCall):
        rendered_args = [
            _expression(
                argument,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
            )
            for argument in expression.arguments
        ]
        args = ("DISTINCT " if expression.distinct else "") + ", ".join(rendered_args)

        if len(expression.name.parts) == 1:
            upper = expression.name.parts[0].upper()
            rewrite = _FUNCTION_REWRITES.get(upper)
            builtin = _FUNCTION_NAMES.get(upper)
            if rewrite is not None:
                rendered = rewrite(rendered_args, source)
            elif builtin is not None:
                rendered = f"{builtin}({args})"
            else:
                function_name = _identifier(
                    expression.name,
                    source_schema,
                    target_schema,
                    source=source,
                    qualify=True,
                )
                rendered = f"{function_name}({args})"
        else:
            function_name = _identifier(
                expression.name,
                source_schema,
                target_schema,
                source=source,
                qualify=True,
            )
            rendered = f"{function_name}({args})"
        if expression.window_order is not None:
            def render(part: ast.Expression) -> str:
                return _expression(
                    part,
                    source,
                    variable_names=variable_names,
                    source_schema=source_schema,
                    target_schema=target_schema,
                    variable_qualifier=variable_qualifier,
                    variable_renames=variable_renames,
                    local_variable_names=local_variable_names,
                )

            window = []
            if expression.window_partition:
                window.append("PARTITION BY " + ", ".join(map(render, expression.window_partition)))
            if expression.window_order:
                window.append("ORDER BY " + ", ".join(
                    render(item.expression) + (f" {item.direction}" if item.direction else "")
                    for item in expression.window_order
                ))
            rendered += f" OVER ({' '.join(window)})"
        return rendered
    raise TranspileError(f"Expressão não suportada: {type(expression).__name__}", source, 0)


def _identifier(
    identifier: ast.Identifier,
    source_schema: str | None = None,
    target_schema: str | None = None,
    *,
    source: str = "",
    qualify: bool = False,
) -> str:
    parts = list(identifier.parts)
    temporary = len(parts) == 1 and parts[0].startswith("#")
    if temporary:
        parts[0] = parts[0][1:]
    if len(parts) > 2:
        raise TranspileError(
            "Referência qualificada por banco de dados não é suportada",
            source,
            identifier.position,
        )
    if source_schema and target_schema and len(parts) >= 2:
        schema_index = len(parts) - 2
        if parts[schema_index].casefold() == source_schema.casefold():
            parts[schema_index] = target_schema
    if qualify and target_schema and len(parts) == 1 and not temporary:
        parts.insert(0, target_schema)
    return ".".join(_quote(part) for part in parts)


def _column_reference(
    identifier: ast.Identifier,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
) -> str:
    parts = list(identifier.parts)
    parts = [part[1:] if part.startswith("#") else part for part in parts]
    if len(parts) > 3:
        raise TranspileError(
            "Referência qualificada por banco de dados não é suportada",
            source,
            identifier.position,
        )
    if (
        len(parts) == 3
        and source_schema
        and target_schema
        and parts[0].casefold() == source_schema.casefold()
    ):
        parts[0] = target_schema
    return ".".join(_quote(part) for part in parts)


def _procedure_query_count(statements: tuple[ast.Statement, ...]) -> int:
    count = 0
    for statement in statements:
        if isinstance(statement, ast.Query):
            count += 1
        elif isinstance(statement, ast.Conditional):
            count += max(
                _procedure_query_count(statement.then_statements),
                _procedure_query_count(statement.else_statements),
            )
        elif isinstance(statement, ast.TryCatch):
            count += _procedure_query_count(statement.try_statements)
    return count


def _result_function_parameter_renames(
    variables: tuple[ast.Parameter | ast.LocalVariable, ...],
    columns: tuple[tuple[str, str], ...],
) -> dict[str, str]:
    output_names = {name.casefold() for name, _ in columns}
    used_names = {item.name.casefold() for item in variables} | output_names
    renames = {}
    for variable in variables:
        if variable.name.casefold() not in output_names:
            continue
        candidate = f"__source_{variable.name}"
        suffix = 1
        while candidate.casefold() in used_names:
            candidate = f"__source_{variable.name}_{suffix}"
            suffix += 1
        used_names.add(candidate.casefold())
        renames[variable.name.casefold()] = candidate
    return renames


def procedure_converts_to_function(definition: ast.ProcedureDefinition) -> bool:
    """A Procedure with a SELECT result set becomes a Function (ADR 0005)."""
    return _procedure_query_count(definition.statements) > 0


def procedure_returns_table(definition: ast.ProcedureDefinition) -> bool:
    """One result set and no OUTPUT parameter: a table Function (RETURNS TABLE).

    Otherwise the Function returns OUTPUT values as INOUT parameters and each
    result set in an OUT REFCURSOR parameter.
    """
    return _procedure_query_count(definition.statements) == 1 and not any(
        parameter.output for parameter in definition.parameters
    )


def _result_cursor_names(
    definition: ast.ProcedureDefinition, count: int
) -> tuple[str, ...]:
    used_names = {
        item.name.casefold()
        for item in (*definition.parameters, *definition.declarations)
    }
    names = []
    suffix = 1
    while len(names) < count:
        candidate = "resultado" if suffix == 1 else f"resultado_{suffix}"
        suffix += 1
        if candidate.casefold() not in used_names:
            names.append(candidate)
            used_names.add(candidate.casefold())
    return tuple(names)


def _procedure_result_queries(
    statements: tuple[ast.Statement, ...]
) -> tuple[ast.SelectStatement, ...]:
    queries = []
    for statement in statements:
        if isinstance(statement, ast.Query):
            queries.append(statement.select)
        for block in ast.nested_blocks(statement):
            queries.extend(_procedure_result_queries(block))
    return tuple(queries)


def _infer_procedure_result_columns(
    definition: ast.ProcedureDefinition,
    query: ast.SelectStatement,
    source: str,
) -> tuple[tuple[str, str], ...]:
    temporary_tables: dict[str, tuple[ast.ColumnDefinition, ...]] = {}

    def collect_tables(statements: tuple[ast.Statement, ...]) -> None:
        for statement in statements:
            if isinstance(statement, ast.CreateTempTable):
                name = statement.table.parts[-1].lstrip("#").casefold()
                temporary_tables[name] = statement.columns
            elif isinstance(statement, ast.Conditional):
                collect_tables(statement.then_statements)
                collect_tables(statement.else_statements)

    collect_tables(definition.statements)
    scope = _ColumnScope.of(query, temporary_tables)
    source_columns = (
        scope.single_table_columns() if query.source is not None and not query.joins else ()
    )
    variable_types = {
        variable.name.casefold(): variable.data_type
        for variable in (*definition.parameters, *definition.declarations)
    }
    result: list[tuple[str, str]] = []

    for item in query.items:
        expressions: tuple[ast.Expression, ...]
        if isinstance(item.expression, ast.Wildcard):
            if not source_columns:
                raise TranspileError(
                    "Não é possível inferir o tipo de SELECT * sem metadados SQL Server",
                    source,
                    0,
                )
            expressions = tuple(
                ast.Identifier((column.name.parts[-1],), column.name.position)
                for column in source_columns
            )
        else:
            expressions = (item.expression,)

        for expression in expressions:
            if item.alias is not None and len(expressions) == 1:
                name = item.alias
            elif isinstance(expression, ast.Identifier):
                name = expression.parts[-1]
            elif isinstance(expression, ast.FunctionCall):
                name = expression.name.parts[-1].lower()
            else:
                name = f"column_{len(result) + 1}"
            type_name = _infer_result_expression_type(expression, scope, variable_types, source)
            if name.casefold() in {column_name.casefold() for column_name, _ in result}:
                raise TranspileError(f"Coluna de resultado duplicada: {name}", source, 0)
            result.append((name, type_name))
    if not result:
        raise TranspileError("SELECT de resultado não contém colunas", source, 0)
    return tuple(result)


@dataclasses.dataclass(frozen=True)
class _ColumnScope:
    """The temporary-table columns a SELECT can read, by table qualifier.

    Only #tables declared with CREATE TABLE have known columns; any other
    table (permanent, CTE, SELECT INTO) is unknown, so a column that may come
    from it needs SQL Server metadata instead of a guess. ``outer`` is the
    enclosing query of a correlated subquery.
    """

    temporary_tables: dict[str, tuple[ast.ColumnDefinition, ...]]
    tables: dict[str, dict[str, ast.ColumnDefinition] | None]
    outer: "_ColumnScope | None" = None

    @classmethod
    def of(cls, select: ast.SelectStatement, temporary_tables, outer=None) -> "_ColumnScope":
        tables: dict[str, dict[str, ast.ColumnDefinition] | None] = {}
        for table in (select.source, *(join.table for join in select.joins)):
            if table is None:
                continue
            name = table.name.parts
            columns = (
                temporary_tables.get(name[0].lstrip("#").casefold())
                if len(name) == 1 and name[0].startswith("#")
                else None
            )
            tables[(table.alias or name[-1]).casefold()] = (
                None
                if columns is None
                else {column.name.parts[-1].casefold(): column for column in columns}
            )
        return cls(temporary_tables, tables, outer)

    def inner(self, select: ast.SelectStatement) -> "_ColumnScope":
        return _ColumnScope.of(select, self.temporary_tables, self)

    def single_table_columns(self) -> tuple[ast.ColumnDefinition, ...]:
        (columns,) = self.tables.values()
        return tuple(columns.values()) if columns else ()

    def column(self, identifier: ast.Identifier) -> ast.ColumnDefinition | None:
        name = identifier.parts[-1].casefold()
        if len(identifier.parts) > 1:
            qualifier = identifier.parts[-2].casefold()
            if qualifier in self.tables:
                columns = self.tables[qualifier]
                return columns.get(name) if columns is not None else None
            return self.outer.column(identifier) if self.outer else None
        if any(columns is None for columns in self.tables.values()):
            return None  # it may belong to a table whose columns are unknown
        found = [columns[name] for columns in self.tables.values() if name in columns]
        if len(found) == 1:
            return found[0]
        if not found and self.outer is not None:
            return self.outer.column(identifier)
        return None


def _infer_result_expression_type(
    expression: ast.Expression,
    scope: "_ColumnScope",
    variables: dict[str, ast.DataType],
    source: str,
) -> str:
    if isinstance(expression, ast.Identifier):
        column = scope.column(expression)
        if column is None:
            raise TranspileError(
                f"Metadados SQL Server necessários para inferir a coluna '{expression.parts[-1]}'",
                source,
                expression.position,
            )
        return _data_type(column.data_type, source)
    if isinstance(expression, ast.ParameterReference):
        data_type = variables.get(expression.name.casefold())
        if data_type is None:
            raise TranspileError(f"Parâmetro não declarado: @{expression.name}", source, expression.position)
        return _data_type(data_type, source)
    if isinstance(expression, ast.Literal):
        if expression.value.startswith("'"):
            return "TEXT"
        if expression.value.upper() == "NULL":
            raise TranspileError("Não é possível inferir o tipo de uma coluna NULL", source, 0)
        return "NUMERIC" if "." in expression.value else "INTEGER"
    if isinstance(expression, ast.FunctionCall):
        name = expression.name.parts[-1].upper()
        if is_date_function(expression.name):
            return date_function_type(
                expression,
                lambda argument: _infer_result_expression_type(argument, scope, variables, source),
            )
        if name == "ROW_NUMBER":
            return "BIGINT"
        if name == "COUNT":
            return "INTEGER"
        if name in {"SUM", "AVG", "MIN", "MAX", "ABS", "ROUND", "COALESCE", "ISNULL"} and expression.arguments:
            return _infer_result_expression_type(
                expression.arguments[0], scope, variables, source
            )
    if isinstance(expression, (ast.BetweenExpression, ast.IsNull, ast.InExpression)):
        return "SMALLINT"
    if isinstance(expression, ast.BinaryExpression):
        if expression.operator in {"=", "<>", "!=", "<", ">", "<=", ">=", "AND", "OR"}:
            return "SMALLINT"
        return _infer_result_expression_type(expression.left, scope, variables, source)
    if isinstance(expression, ast.UnaryExpression):
        return "SMALLINT" if expression.operator == "NOT" else _infer_result_expression_type(
            expression.operand, scope, variables, source
        )
    if isinstance(expression, ast.Subquery):
        return _infer_result_expression_type(
            expression.select.items[0].expression, scope.inner(expression.select), variables, source
        )
    if isinstance(expression, ast.CaseExpression) and expression.branches:
        return _infer_result_expression_type(
            expression.branches[0][1], scope, variables, source
        )
    raise TranspileError(
        f"Não é possível inferir o tipo da expressão de resultado {type(expression).__name__}",
        source,
        0,
    )


def _procedure_query_cursors(
    statements: tuple[ast.Statement, ...], cursor_names: tuple[str, ...]
) -> dict[int, str]:
    cursors: dict[int, str] = {}

    def assign(block: tuple[ast.Statement, ...], start: int) -> int:
        offset = 0
        for statement in block:
            if isinstance(statement, ast.Query):
                cursors[id(statement)] = cursor_names[start + offset]
                offset += 1
            elif isinstance(statement, ast.Conditional):
                then_count = assign(statement.then_statements, start + offset)
                else_count = assign(statement.else_statements, start + offset)
                offset += max(then_count, else_count)
            elif isinstance(statement, ast.TryCatch):
                offset += assign(statement.try_statements, start + offset)
        return offset

    assign(statements, 0)
    return cursors


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _dollar_delimiter(label: str, body: str) -> str:
    delimiter = f"${label}$"
    suffix = 1
    while delimiter in body:
        delimiter = f"${label}_{suffix}$"
        suffix += 1
    return delimiter
