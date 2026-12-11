"""Render supported SQL syntax trees as PostgreSQL definitions."""

from . import ast
from .errors import TranspileError


_TYPE_NAMES = {
    "BIGINT": "BIGINT",
    "BIT": "SMALLINT",
    "CHAR": "CHAR",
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
        parameters = _parameters(definition.parameters, source)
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
) -> str:
    items = []
    for item in query.items:
        rendered = _expression(
            item.expression,
            source,
            source_schema=source_schema,
            target_schema=target_schema,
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
            join.condition, source, source_schema=source_schema, target_schema=target_schema
        )
    if query.predicate is not None:
        result += "\nWHERE " + _expression(
            query.predicate,
            source,
            source_schema=source_schema,
            target_schema=target_schema,
        )
    if query.group_by:
        result += "\nGROUP BY " + ", ".join(
            _expression(
                expression,
                source,
                source_schema=source_schema,
                target_schema=target_schema,
            )
            for expression in query.group_by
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
    if qualify and target_schema and len(parts) == 1:
        parts.insert(0, target_schema)
    return ".".join(_quote(part) for part in parts)


def _column_reference(
    identifier: ast.Identifier,
    source: str,
    source_schema: str | None,
    target_schema: str | None,
) -> str:
    parts = list(identifier.parts)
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


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _dollar_delimiter(label: str, body: str) -> str:
    delimiter = f"${label}$"
    suffix = 1
    while delimiter in body:
        delimiter = f"${label}_{suffix}$"
        suffix += 1
    return delimiter
