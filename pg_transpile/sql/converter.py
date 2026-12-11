"""Render supported SQL syntax trees as PostgreSQL definitions."""

from . import ast
from .errors import TranspileError


_TYPE_NAMES = {
    "BIGINT": "BIGINT",
    "BIT": "SMALLINT",
    "CHAR": "CHAR",
    "DATE": "DATE",
    "DECIMAL": "NUMERIC",
    "INT": "INTEGER",
    "INTEGER": "INTEGER",
    "NCHAR": "CHAR",
    "NVARCHAR": "VARCHAR",
    "NUMERIC": "NUMERIC",
    "SMALLINT": "SMALLINT",
    "VARCHAR": "VARCHAR",
}
_FUNCTION_NAMES = {
    "ABS": "abs",
    "AVG": "avg",
    "COALESCE": "coalesce",
    "COUNT": "count",
    "LOWER": "lower",
    "MAX": "max",
    "MIN": "min",
    "NULLIF": "nullif",
    "ROUND": "round",
    "ROW_NUMBER": "row_number",
    "SUM": "sum",
    "UPPER": "upper",
}


def convert(
    definition: ast.Definition,
    source: str = "",
    *,
    source_schema: str | None = None,
    target_schema: str | None = None,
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
            body_lines = _declarations(definition.declarations, source)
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
        cursor_names = _result_cursor_names(definition, result_count)
        result_cursors = _procedure_query_cursors(definition.statements, cursor_names)
        parameters = _parameters(definition.parameters, source)
        if cursor_names:
            output_parameters = ", ".join(
                f'OUT {_quote(name)} REFCURSOR' for name in cursor_names
            )
            parameters += (", " if parameters else "") + output_parameters
        variable_names = _variable_names(definition.parameters, definition.declarations)
        body_lines = _declarations(definition.declarations, source)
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
                        result_cursors=result_cursors,
                        defer_temp_cleanup=defer_temp_cleanup,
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
                            result_cursors=result_cursors,
                            defer_temp_cleanup=defer_temp_cleanup,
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


def _parameter(parameter: ast.Parameter, source: str) -> str:
    return f"{_quote(parameter.name)} {_data_type(parameter.data_type, source)}"


def postgres_data_type(data_type: ast.DataType, source: str = "") -> str:
    """Render one supported source type as its PostgreSQL type."""
    return _data_type(data_type, source)


def _parameters(parameters: tuple[ast.Parameter, ...], source: str) -> str:
    return ", ".join(_parameter(parameter, source) for parameter in parameters)


def _variable_names(
    parameters: tuple[ast.Parameter, ...],
    declarations: tuple[ast.LocalVariable, ...],
) -> set[str]:
    return {
        variable.name.casefold()
        for variable in (*parameters, *declarations)
    }


def _declarations(declarations: tuple[ast.LocalVariable, ...], source: str) -> list[str]:
    if not declarations:
        return []
    return [
        "DECLARE",
        *(
            f"    {_quote(variable.name)} {_data_type(variable.data_type, source)};"
            for variable in declarations
        ),
    ]


def _data_type(data_type: ast.DataType, source: str) -> str:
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
) -> str:
    items = []
    for item in query.items:
        rendered = _expression(
            item.expression,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
        )
        if item.alias is not None:
            rendered += f" AS {_quote(item.alias)}"
        items.append(rendered)
    result = "SELECT " + ", ".join(items)
    if query.source is not None:
        result += "\nFROM " + _table_reference(query.source, source, source_schema, target_schema)
    for join in query.joins:
        result += f"\n{join.kind} JOIN " + _table_reference(
            join.table, source, source_schema, target_schema
        )
        result += " ON " + _expression(
            join.condition,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
        )
    if query.predicate is not None:
        result += "\nWHERE " + _expression(
            query.predicate,
            source,
            variable_names=variable_names,
            source_schema=source_schema,
            target_schema=target_schema,
            variable_qualifier=variable_qualifier,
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
            ) + (f" {item.direction}" if item.direction else "")
            for item in query.order_by
        )
    return result


def _table_reference(
    table: ast.TableReference,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
) -> str:
    rendered = _identifier(
        table.name, source_schema, target_schema, source=source, qualify=True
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
        rendered = _quote(expression.name)
        if variable_qualifier is not None:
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
            )
        branches = "".join(
            " WHEN "
            + _expression(condition, source, variable_names=variable_names, source_schema=source_schema, target_schema=target_schema, variable_qualifier=variable_qualifier)
            + " THEN "
            + _expression(result, source, variable_names=variable_names, source_schema=source_schema, target_schema=target_schema, variable_qualifier=variable_qualifier)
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
        )
        return f"{expression.operator} {operand}" if expression.operator == "NOT" else f"{expression.operator}{operand}"
    if isinstance(expression, ast.BinaryExpression):
        precedence = ast.BINARY_PRECEDENCE[expression.operator]
        rendered = (
            f"{_expression(expression.left, source, precedence, variable_names, source_schema, target_schema, variable_qualifier)} {expression.operator} "
            f"{_expression(expression.right, source, precedence + 1, variable_names, source_schema, target_schema, variable_qualifier)}"
        )
        return f"({rendered})" if precedence < minimum_precedence else rendered
    if isinstance(expression, ast.BetweenExpression):
        return (
            f"{_expression(expression.expression, source, 3, variable_names, source_schema, target_schema, variable_qualifier)} "
            f"BETWEEN {_expression(expression.lower, source, 4, variable_names, source_schema, target_schema, variable_qualifier)} "
            f"AND {_expression(expression.upper, source, 4, variable_names, source_schema, target_schema, variable_qualifier)}"
        )
    if isinstance(expression, ast.FunctionCall):
        args = ", ".join(
            _expression(
                argument,
                source,
                variable_names=variable_names,
                source_schema=source_schema,
                target_schema=target_schema,
                variable_qualifier=variable_qualifier,
            )
            for argument in expression.arguments
        )
        if len(expression.name.parts) == 1:
            builtin = _FUNCTION_NAMES.get(expression.name.parts[0].upper())
            if builtin is not None:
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
