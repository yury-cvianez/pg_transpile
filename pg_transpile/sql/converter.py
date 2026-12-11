"""Render supported SQL syntax trees as PostgreSQL definitions."""

import re

from . import ast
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
}
_LOCAL_VARIABLE_BLOCK = "__locals"

def _rewrite_charindex(args: list[str], source: str) -> str:
    if len(args) not in (2, 3):
        raise TranspileError("CHARINDEX exige 2 ou 3 argumentos", source, 0)
    if len(args) == 3:
        raise TranspileError("CHARINDEX com posição inicial não suportado", source, 0)
    return f"STRPOS({args[1]}, {args[0]})"
_FUNCTION_REWRITES = {
    "CHARINDEX": _rewrite_charindex,
}


def convert(
    definition: ast.Definition,
    source: str = "",
    *,
    source_schema: str | None = None,
    target_schema: str | None = None,
    procedure_results_as_function: bool | None = None,
    procedure_result_columns: tuple[tuple[str, str], ...] | None = None,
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
            body_lines = _declarations(definition.declarations, source)
            if local_variable_names:
                body_lines.insert(0, f"<<{_LOCAL_VARIABLE_BLOCK}>>")
            body_lines.append("BEGIN")
            for statement in definition.statements:
                body_lines.extend(
                    _statement(
                        statement,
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
    if isinstance(definition, ast.ViewDefinition):
        return (
            f"CREATE VIEW {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)} AS\n"
            f"{_select(definition.query, source, source_schema, target_schema)};"
        )
    if isinstance(definition, ast.ProcedureDefinition):
        result_count = _procedure_query_count(definition.statements)
        if procedure_results_as_function is None:
            procedure_results_as_function = result_count > 0
        if procedure_results_as_function and result_count:
            return _procedure_as_function(
                definition,
                source,
                source_schema,
                target_schema,
                procedure_result_columns,
            )
        cursor_names = _result_cursor_names(definition, result_count)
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
        body_lines = _declarations(definition.declarations, source)
        if local_variable_names:
            body_lines.insert(0, f"<<{_LOCAL_VARIABLE_BLOCK}>>")
        body_lines.append("BEGIN")
        if definition.statements:
            for statement in definition.statements:
                body_lines.extend(
                    _statement(
                        statement,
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
        return (
            f"CREATE PROCEDURE {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)}({parameters})\n"
            "LANGUAGE plpgsql\n"
            "AS $procedure$\n"
            + "\n".join(body_lines)
            + "\n"
            "$procedure$;"
        )
    raise TypeError(f"Unsupported AST node: {type(definition).__name__}")


def _procedure_as_function(
    definition: ast.ProcedureDefinition,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
    result_metadata: tuple[tuple[str, str], ...] | None,
) -> str:
    if _procedure_query_count(definition.statements) > 1:
        raise TranspileError(
            "Procedure com múltiplos conjuntos de resultados não pode virar uma Function",
            source,
            0,
        )
    queries = _procedure_result_queries(definition.statements)
    if not queries:
        raise TranspileError("Function de Procedure exige um SELECT de resultado", source, 0)

    if result_metadata is not None:
        if not result_metadata or any(not type_name for _, type_name in result_metadata):
            raise TranspileError("Metadados incompletos para o resultado da Procedure", source, 0)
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
    else:
        columns = _infer_procedure_result_columns(definition, queries[0], source)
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

    parameter_renames = _result_function_parameter_renames(definition, columns)
    parameters = _parameters(definition.parameters, source, parameter_renames)
    return_columns = ", ".join(
        f"{_quote(name)} {type_name}" for name, type_name in columns
    )
    variable_names = _variable_names(definition.parameters, definition.declarations)
    local_variable_names = {
        variable.name.casefold() for variable in definition.declarations
    }
    body_lines = _declarations(
        definition.declarations, source, parameter_renames
    )
    if local_variable_names:
        body_lines.insert(0, f"<<{_LOCAL_VARIABLE_BLOCK}>>")
    body_lines.append("BEGIN")
    for statement in definition.statements:
        body_lines.extend(
            _statement(
                statement,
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
) -> list[str]:
    pad = "    " * indent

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

    if isinstance(statement, ast.Assignment):
        return [
            f"{pad}{render_expression(statement.target)} := "
            f"{render_expression(statement.value)};"
        ]
    if isinstance(statement, ast.Return):
        if procedure:
            raise TranspileError("RETURN com valor em Procedure não é suportado", source, 0)
        return [f"{pad}RETURN {render_expression(statement.value)};"]
    if isinstance(statement, ast.Declaration):
        return []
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
            if not column.nullable:
                rendered += " NOT NULL"
            columns.append(rendered)
        on_commit = " ON COMMIT DROP" if defer_temp_cleanup else ""
        table = _identifier(statement.table, source=source)
        lines = []
        if defer_temp_cleanup:
            lines.append(f"{pad}DROP TABLE IF EXISTS pg_temp.{table};")
        lines.append(f"{pad}CREATE TEMP TABLE {table} ({', '.join(columns)}){on_commit};")
        return lines
    if isinstance(statement, ast.DropTable):
        if defer_temp_cleanup and statement.table.parts[-1].startswith("#"):
            return []
        table = _identifier(
            statement.table, source_schema, target_schema, source=source, qualify=True
        )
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
            for child in branch.then_statements:
                lines.extend(
                    _statement(
                        child,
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
                )
            first = False
            if (
                len(branch.else_statements) == 1
                and isinstance(branch.else_statements[0], ast.Conditional)
            ):
                branch = branch.else_statements[0]
                continue
            if branch.else_statements:
                lines.append(f"{pad}ELSE")
                for child in branch.else_statements:
                    lines.extend(
                        _statement(
                            child,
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
                    )
            break
        lines.append(f"{pad}END IF;")
        return lines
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
        table = _identifier(
            statement.table, source_schema, target_schema, source=source, qualify=True
        )
        assignments = ", ".join(
            _identifier(column, source_schema, target_schema, source=source) + " = "
            + render_expression(value)
            for column, value in statement.assignments
        )
        rendered = f"{pad}UPDATE {table} SET {assignments}"
        if statement.predicate is not None:
            rendered += " WHERE " + render_expression(statement.predicate)
        return [rendered + ";"]
    if isinstance(statement, ast.Delete):
        table = _identifier(
            statement.table, source_schema, target_schema, source=source, qualify=True
        )
        rendered = f"{pad}DELETE FROM {table}"
        if statement.predicate is not None:
            rendered += " WHERE " + render_expression(statement.predicate)
        return [rendered + ";"]
    raise TranspileError(f"Comando não suportado: {type(statement).__name__}", source, 0)


def _parameter(
    parameter: ast.Parameter,
    source: str,
    name_overrides: dict[str, str] | None = None,
) -> str:
    name = (name_overrides or {}).get(parameter.name.casefold(), parameter.name)
    return f"{_quote(name)} {_data_type(parameter.data_type, source)}"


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
    if name in {"DATETIME2", "TIME"}:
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
    return ", ".join(
        _parameter(parameter, source, name_overrides) for parameter in parameters
    )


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
    if data_type.name == "DATETIME2":
        precision = data_type.arguments[0] if data_type.arguments else 7
        if precision > 6:
            raise TranspileError(
                f"Precisão do tipo SQL Server não suportada: DATETIME2({precision})",
                source,
                data_type.position,
            )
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
    cte_clause = ""
    visible_cte_names = set(cte_names or ())
    if query.ctes:
        definitions = []
        for cte in query.ctes:
            columns = (
                " (" + ", ".join(_quote(column.parts[-1]) for column in cte.columns) + ")"
                if cte.columns
                else ""
            )
            cte_query = _select(
                cte.query,
                source,
                source_schema,
                target_schema,
                variable_names=variable_names,
                variable_qualifier=variable_qualifier,
                variable_renames=variable_renames,
                local_variable_names=local_variable_names,
                cte_names=visible_cte_names,
            )
            definitions.append(
                f'{_quote(cte.name.parts[-1])}{columns} AS (\n'
                f'{cte_query}\n'
                ")"
            )
            visible_cte_names.add(cte.name.parts[-1].casefold())
        cte_clause = "WITH " + ", ".join(definitions) + "\n"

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
    result = cte_clause + "SELECT " + ", ".join(items)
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
    return result


def _is_boolean_expression(expression: ast.Expression) -> bool:
    if isinstance(expression, (ast.BetweenExpression, ast.IsNull)):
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
        args = ", ".join(rendered_args)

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
            ordering = ", ".join(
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
                for item in expression.window_order
            )
            rendered += f" OVER (ORDER BY {ordering})"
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
    return count


def _result_function_parameter_renames(
    definition: ast.ProcedureDefinition,
    columns: tuple[tuple[str, str], ...],
) -> dict[str, str]:
    output_names = {name.casefold() for name, _ in columns}
    used_names = {
        item.name.casefold() for item in (*definition.parameters, *definition.declarations)
    } | output_names
    renames = {}
    for variable in (*definition.parameters, *definition.declarations):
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


def procedure_returns_rows(definition: ast.ProcedureDefinition) -> bool:
    """Whether a source Procedure has a SELECT result set for its caller."""
    return _procedure_query_count(definition.statements) > 0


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
        elif isinstance(statement, ast.Conditional):
            queries.extend(_procedure_result_queries(statement.then_statements))
            queries.extend(_procedure_result_queries(statement.else_statements))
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
    source_name = (
        query.source.name.parts[-1].lstrip("#").casefold()
        if query.source is not None
        else None
    )
    source_columns = temporary_tables.get(source_name or "", ())
    columns_by_name = {column.name.parts[-1].casefold(): column for column in source_columns}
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
            type_name = _infer_result_expression_type(
                expression, columns_by_name, variable_types, source
            )
            if name.casefold() in {column_name.casefold() for column_name, _ in result}:
                raise TranspileError(f"Coluna de resultado duplicada: {name}", source, 0)
            result.append((name, type_name))
    if not result:
        raise TranspileError("SELECT de resultado não contém colunas", source, 0)
    return tuple(result)


def _infer_result_expression_type(
    expression: ast.Expression,
    columns: dict[str, ast.ColumnDefinition],
    variables: dict[str, ast.DataType],
    source: str,
) -> str:
    if isinstance(expression, ast.Identifier):
        column = columns.get(expression.parts[-1].casefold())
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
        if name == "ROW_NUMBER":
            return "BIGINT"
        if name == "COUNT":
            return "INTEGER"
        if name in {"SUM", "AVG", "MIN", "MAX", "ABS", "ROUND", "COALESCE", "ISNULL"} and expression.arguments:
            return _infer_result_expression_type(
                expression.arguments[0], columns, variables, source
            )
    if isinstance(expression, (ast.BetweenExpression, ast.IsNull)):
        return "SMALLINT"
    if isinstance(expression, ast.BinaryExpression):
        if expression.operator in {"=", "<>", "!=", "<", ">", "<=", ">=", "AND", "OR"}:
            return "SMALLINT"
        return _infer_result_expression_type(expression.left, columns, variables, source)
    if isinstance(expression, ast.UnaryExpression):
        return "SMALLINT" if expression.operator == "NOT" else _infer_result_expression_type(
            expression.operand, columns, variables, source
        )
    if isinstance(expression, ast.CaseExpression) and expression.branches:
        return _infer_result_expression_type(
            expression.branches[0][1], columns, variables, source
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
        return offset

    assign(statements, 0)
    return cursors


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _dollar_delimiter(label: str, body: str) -> str:
    delimiter = f"${label}$"
    suffix = 1
    while delimiter in body:
        delimiter = f"${label}_{suffix}$"
        suffix += 1
    return delimiter
