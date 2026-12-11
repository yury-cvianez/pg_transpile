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
        parameter_names = {
            parameter.name.casefold()
            for parameter in (*definition.parameters, *definition.declarations)
        }
        return_type = _data_type(definition.return_type, source)
        if not definition.declarations and len(definition.statements) == 1 and isinstance(definition.statements[0], ast.Return):
            body = "SELECT " + _expression(
                definition.statements[0].value,
                source,
                parameter_names=parameter_names,
                source_schema=source_schema,
                target_schema=target_schema,
            )
            language = "SQL"
        else:
            body_lines = []
            for declaration in definition.declarations:
                body_lines.append(f"DECLARE {_quote(declaration.name)} {_data_type(declaration.data_type, source)};")
            body_lines.append("BEGIN")
            for statement in definition.statements:
                body_lines.extend(_function_statement(statement, source, parameter_names, 1))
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
        return (
            f"CREATE PROCEDURE {_identifier(definition.name, source_schema, target_schema, source=source, qualify=True)}({parameters})\n"
            "LANGUAGE plpgsql\n"
            "AS $procedure$\n"
            "BEGIN\n"
            "    NULL;\n"
            "END;\n"
            "$procedure$;"
        )
    raise TypeError(f"Unsupported AST node: {type(definition).__name__}")


def _function_statement(
    statement: ast.FunctionStatement, source: str, variable_names: set[str], indent: int
) -> list[str]:
    pad = "    " * indent
    if isinstance(statement, ast.Assignment):
        target = _expression(statement.target, source, parameter_names=variable_names)
        value = _expression(statement.value, source, parameter_names=variable_names)
        return [f"{pad}{target} := {value};"]
    if isinstance(statement, ast.Return):
        value = _expression(statement.value, source, parameter_names=variable_names)
        return [f"{pad}RETURN {value};"]
    if isinstance(statement, ast.Conditional):
        lines = []
        branch = statement
        first = True
        while True:
            condition = _expression(branch.condition, source, parameter_names=variable_names)
            lines.append(f"{pad}{'IF' if first else 'ELSIF'} {condition} THEN")
            for child in branch.then_statements:
                lines.extend(_function_statement(child, source, variable_names, indent + 1))
            first = False
            if len(branch.else_statements) == 1 and isinstance(branch.else_statements[0], ast.Conditional):
                branch = branch.else_statements[0]
                continue
            if branch.else_statements:
                lines.append(f"{pad}ELSE")
                for child in branch.else_statements:
                    lines.extend(_function_statement(child, source, variable_names, indent + 1))
            break
        lines.append(f"{pad}END IF;")
        return lines
    raise TranspileError(f"Comando de Function não suportado: {type(statement).__name__}", source, 0)


def _parameter(parameter: ast.Parameter, source: str) -> str:
    return f"{_quote(parameter.name)} {_data_type(parameter.data_type, source)}"


def _parameters(parameters: tuple[ast.Parameter, ...], source: str) -> str:
    return ", ".join(_parameter(parameter, source) for parameter in parameters)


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
        result += "\nFROM " + _identifier(
            query.source, source_schema, target_schema, source=source, qualify=True
        )
    if query.predicate is not None:
        result += "\nWHERE " + _expression(
            query.predicate,
            source,
            source_schema=source_schema,
            target_schema=target_schema,
        )
    return result


def _expression(
    expression: ast.Expression,
    source: str,
    minimum_precedence: int = 0,
    parameter_names: set[str] | None = None,
    source_schema: str | None = None,
    target_schema: str | None = None,
) -> str:
    if isinstance(expression, ast.Literal):
        return expression.value
    if isinstance(expression, ast.Identifier):
        return _identifier(expression, source_schema, target_schema, source=source)
    if isinstance(expression, ast.ParameterReference):
        if parameter_names is None or expression.name.casefold() not in parameter_names:
            raise TranspileError(
                f"Parâmetro não declarado: @{expression.name}", source, expression.position
            )
        return _quote(expression.name)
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
            parameter_names,
            source_schema,
            target_schema,
        )
        return f"{expression.operator} {operand}" if expression.operator == "NOT" else f"{expression.operator}{operand}"
    if isinstance(expression, ast.BinaryExpression):
        precedence = ast.BINARY_PRECEDENCE[expression.operator]
        rendered = (
            f"{_expression(expression.left, source, precedence, parameter_names, source_schema, target_schema)} {expression.operator} "
            f"{_expression(expression.right, source, precedence + 1, parameter_names, source_schema, target_schema)}"
        )
        return f"({rendered})" if precedence < minimum_precedence else rendered
    if isinstance(expression, ast.FunctionCall):
        args = ", ".join(
            _expression(
                argument,
                source,
                parameter_names=parameter_names,
                source_schema=source_schema,
                target_schema=target_schema,
            )
            for argument in expression.arguments
        )
        if len(expression.name.parts) == 1:
            builtin = _FUNCTION_NAMES.get(expression.name.parts[0].upper())
            if builtin is not None:
                return f"{builtin}({args})"
        return f"{_identifier(expression.name, source_schema, target_schema, source=source, qualify=True)}({args})"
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


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _dollar_delimiter(label: str, body: str) -> str:
    delimiter = f"${label}$"
    suffix = 1
    while delimiter in body:
        delimiter = f"${label}_{suffix}$"
        suffix += 1
    return delimiter
