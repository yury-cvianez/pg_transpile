"""T-SQL date functions rendered as PostgreSQL expressions.

Conventions follow the source server: us_english names and DATEFIRST 7
(weeks start on Sunday). See docs/adr/0006-funcoes-de-data.md.
"""

import re
from collections.abc import Callable

from . import ast
from .errors import TranspileError

DATE_FUNCTIONS = frozenset(
    {
        "DATEADD",
        "DATEDIFF",
        "DATEPART",
        "DATENAME",
        "YEAR",
        "MONTH",
        "DAY",
        "DATEFROMPARTS",
        "EOMONTH",
        "GETUTCDATE",
        "FORMAT",
    }
)

_PART_ALIASES = {
    "YEAR": ("YEAR", "YY", "YYYY"),
    "QUARTER": ("QUARTER", "QQ", "Q"),
    "MONTH": ("MONTH", "MM", "M"),
    "DAYOFYEAR": ("DAYOFYEAR", "DY", "Y"),
    "DAY": ("DAY", "DD", "D"),
    "WEEK": ("WEEK", "WK", "WW"),
    "WEEKDAY": ("WEEKDAY", "DW", "W"),
    "HOUR": ("HOUR", "HH"),
    "MINUTE": ("MINUTE", "MI", "N"),
    "SECOND": ("SECOND", "SS", "S"),
}
_PARTS = {alias: part for part, aliases in _PART_ALIASES.items() for alias in aliases}

_ADD_INTERVALS = {
    "YEAR": "1 year",
    "QUARTER": "3 months",
    "MONTH": "1 month",
    "DAYOFYEAR": "1 day",
    "DAY": "1 day",
    "WEEKDAY": "1 day",
    "WEEK": "7 days",
    "HOUR": "1 hour",
    "MINUTE": "1 minute",
    "SECOND": "1 second",
}
_DIFF_SECONDS = {"HOUR": 3600, "MINUTE": 60, "SECOND": 1}
_EXTRACT_FIELDS = {
    "YEAR": "YEAR",
    "QUARTER": "QUARTER",
    "MONTH": "MONTH",
    "DAYOFYEAR": "DOY",
    "DAY": "DAY",
    "HOUR": "HOUR",
    "MINUTE": "MINUTE",
}
_ARITY = {
    "DATEADD": (3,),
    "DATEDIFF": (3,),
    "DATEPART": (2,),
    "DATENAME": (2,),
    "YEAR": (1,),
    "MONTH": (1,),
    "DAY": (1,),
    "DATEFROMPARTS": (3,),
    "EOMONTH": (1, 2),
    "GETUTCDATE": (0,),
    "FORMAT": (2, 3),
}
# .NET custom date format tokens with a PostgreSQL to_char equivalent.
_FORMAT_TOKENS = {
    "yyyy": "YYYY",
    "yy": "YY",
    "MM": "MM",
    "dd": "DD",
    "HH": "HH24",
    "hh": "HH12",
    "mm": "MI",
    "ss": "SS",
    "fff": "MS",
}
_FORMAT_SEPARATORS = set(" /-:.,")

Render = Callable[[ast.Expression], str]


def is_date_function(name: ast.Identifier) -> bool:
    return len(name.parts) == 1 and name.parts[0].upper() in DATE_FUNCTIONS


def _is_string(argument: ast.Expression) -> bool:
    return isinstance(argument, ast.Literal) and argument.value.startswith("'")


def render_date_function(
    call: ast.FunctionCall, render: Render, source: str
) -> str:
    """PostgreSQL for one call whose name is in DATE_FUNCTIONS.

    ``render`` renders an argument so it can be an operand of +, - or *.
    """
    name = call.name.parts[0].upper()
    arguments = call.arguments
    if len(arguments) not in _ARITY[name]:
        raise TranspileError(f"Quantidade de argumentos inválida em {name}", source, call.position)
    operand = render  # amounts and date parts render as they are

    def render(argument: ast.Expression) -> str:  # a date argument
        # T-SQL reads a string date argument as DATETIME; in PostgreSQL an
        # untyped literal would be ambiguous between the date/time overloads.
        if _is_string(argument):
            return f"CAST({argument.value} AS TIMESTAMP)"
        return operand(argument)
    if name == "DATEADD":
        part = _part(name, arguments[0], _ADD_INTERVALS, source)
        return f"({render(arguments[2])} + {operand(arguments[1])} * INTERVAL '{_ADD_INTERVALS[part]}')"
    if name == "DATEDIFF":
        part = _part(name, arguments[0], {*_ADD_INTERVALS, *_DIFF_SECONDS}, source)
        return _datediff(part, render(arguments[1]), render(arguments[2]))
    if name == "DATEPART":
        part = _part(name, arguments[0], _PARTS.values(), source)
        return _datepart(part, render(arguments[1]))
    if name == "DATENAME":
        part = _part(name, arguments[0], _PARTS.values(), source)
        value = render(arguments[1])
        if part == "MONTH":
            return f"to_char({value}, 'FMMonth')"
        if part == "WEEKDAY":
            return f"to_char({value}, 'FMDay')"
        return f"CAST({_datepart(part, value)} AS TEXT)"
    if name in {"YEAR", "MONTH", "DAY"}:
        return _datepart(name, render(arguments[0]))
    if name == "DATEFROMPARTS":
        return "make_date(" + ", ".join(operand(argument) for argument in arguments) + ")"
    if name == "EOMONTH":
        month_start = f"date_trunc('month', CAST({render(arguments[0])} AS TIMESTAMP))"
        if len(arguments) == 1:
            return f"CAST({month_start} + INTERVAL '1 month - 1 day' AS DATE)"
        return (
            f"CAST({month_start} + ({operand(arguments[1])} + 1) * INTERVAL '1 month'"
            " - INTERVAL '1 day' AS DATE)"
        )
    if name == "GETUTCDATE":
        return "(now() AT TIME ZONE 'UTC')"
    return _format(call, render, source)


def date_function_type(call: ast.FunctionCall, infer: Callable[[ast.Expression], str]) -> str:
    """PostgreSQL type of a call whose name is in DATE_FUNCTIONS, as T-SQL types it."""
    name = call.name.parts[0].upper()
    if name == "DATEADD" and len(call.arguments) == 3:
        return "TIMESTAMP" if _is_string(call.arguments[2]) else infer(call.arguments[2])
    if name in {"DATENAME", "FORMAT"}:
        return "TEXT"
    if name in {"DATEFROMPARTS", "EOMONTH"}:
        return "DATE"
    if name == "GETUTCDATE":
        return "TIMESTAMP"
    return "INTEGER"


def _part(function: str, argument: ast.Expression, supported, source: str) -> str:
    text = (
        argument.parts[0]
        if isinstance(argument, ast.Identifier) and len(argument.parts) == 1
        else None
    )
    part = _PARTS.get(text.upper()) if text is not None else None
    if part is None or part not in supported:
        position = argument.position if isinstance(argument, ast.Identifier) else 0
        shown = text.upper() if text is not None else type(argument).__name__
        raise TranspileError(
            f"Parte de data não suportada em {function}: {shown}", source, position
        )
    return part


def _datediff(part: str, start: str, end: str) -> str:
    """Count part boundaries crossed between start and end, as T-SQL does."""
    if part in {"DAY", "DAYOFYEAR", "WEEKDAY"}:
        return f"(CAST({end} AS DATE) - CAST({start} AS DATE))"
    if part == "YEAR":
        return f"CAST(EXTRACT(YEAR FROM {end}) - EXTRACT(YEAR FROM {start}) AS INTEGER)"
    if part in {"QUARTER", "MONTH"}:
        per_year = 4 if part == "QUARTER" else 12
        return (
            f"CAST((EXTRACT(YEAR FROM {end}) - EXTRACT(YEAR FROM {start})) * {per_year}"
            f" + EXTRACT({part} FROM {end}) - EXTRACT({part} FROM {start}) AS INTEGER)"
        )
    if part == "WEEK":
        # Sunday-based weeks regardless of DATEFIRST: compare the preceding Sundays.
        def sunday(value: str) -> str:
            return f"(CAST({value} AS DATE) - CAST(EXTRACT(DOW FROM {value}) AS INTEGER))"

        return f"(({sunday(end)} - {sunday(start)}) / 7)"
    unit = part.lower()
    return (
        f"CAST(EXTRACT(EPOCH FROM date_trunc('{unit}', CAST({end} AS TIMESTAMP))"
        f" - date_trunc('{unit}', CAST({start} AS TIMESTAMP))) / {_DIFF_SECONDS[part]} AS INTEGER)"
    )


def _datepart(part: str, value: str) -> str:
    if part == "WEEKDAY":
        # DATEFIRST 7: Sunday is 1.
        return f"(CAST(EXTRACT(DOW FROM {value}) AS INTEGER) + 1)"
    if part == "WEEK":
        # Week 1 holds January 1st; each week starts on Sunday.
        return (
            f"(CAST(EXTRACT(DOY FROM {value}) + EXTRACT(DOW FROM date_trunc('year', "
            f"CAST({value} AS TIMESTAMP))) - 1 AS INTEGER) / 7 + 1)"
        )
    if part == "SECOND":
        return f"CAST(floor(EXTRACT(SECOND FROM {value})) AS INTEGER)"
    return f"CAST(EXTRACT({_EXTRACT_FIELDS[part]} FROM {value}) AS INTEGER)"


def _format(call: ast.FunctionCall, render: Render, source: str) -> str:
    """FORMAT(date, 'custom pattern') with the tokens of _FORMAT_TOKENS only."""
    if len(call.arguments) == 3:
        raise TranspileError("FORMAT com cultura não é suportado", source, call.position)
    pattern = call.arguments[1]
    if not (isinstance(pattern, ast.Literal) and pattern.value.startswith("'")):
        raise TranspileError("FORMAT exige um padrão de data literal", source, call.position)
    translated = []
    for match in re.finditer(r"([A-Za-z])\1*|.", pattern.value[1:-1]):
        text = match.group(0)
        if text in _FORMAT_TOKENS:
            translated.append(_FORMAT_TOKENS[text])
        elif text in _FORMAT_SEPARATORS:
            translated.append(text)
        else:
            raise TranspileError(
                f"Padrão de FORMAT não suportado: {pattern.value}", source, call.position
            )
    return f"to_char({render(call.arguments[0])}, '{''.join(translated)}')"


# CONVERT date styles: format with time, and whether the style shows the time.
_STYLE_FORMATS = {
    23: ("YYYY-MM-DD", False),
    103: ("DD/MM/YYYY", False),
    112: ("YYYYMMDD", False),
    120: ("YYYY-MM-DD HH24:MI:SS", True),
    121: ("YYYY-MM-DD HH24:MI:SS", True),
}
_STYLE_SOURCE_TYPES = {"DATE", "DATETIME", "SMALLDATETIME", "DATETIME2"}


def style_to_char(value: str, style: int, source_type: ast.DataType, source: str) -> str:
    """to_char for CONVERT(text, value, style), formatting like SQL Server
    formats a value of ``source_type``; the caller casts to the target text type."""
    if style not in _STYLE_FORMATS:
        raise TranspileError(f"Estilo de CONVERT não suportado: {style}", source, source_type.position)
    if source_type.name not in _STYLE_SOURCE_TYPES:
        raise TranspileError(
            f"CONVERT com estilo não suportado para o tipo {source_type.name}", source, source_type.position
        )
    pattern, shows_time = _STYLE_FORMATS[style]
    if source_type.name == "DATE" and shows_time:
        pattern = "YYYY-MM-DD"  # a DATE has no time to show
    suffix = ""
    if style == 121 and source_type.name != "DATE":
        if source_type.name == "DATETIME":
            # Ticks of 1/300 s (.9966667) show rounded to milliseconds (.997).
            pattern += ".MS"
            value = f"{value} + INTERVAL '500 microseconds'"
        elif source_type.name == "SMALLDATETIME":
            pattern += ".MS"
        else:
            digits = source_type.arguments[0] if source_type.arguments else 7
            if digits == 7:
                pattern += ".US"
                suffix = " || '0'"  # PostgreSQL keeps microseconds (ADR 0007)
            elif digits:
                pattern += f".FF{digits}"
    return f"to_char({value}, '{pattern}'){suffix}"
