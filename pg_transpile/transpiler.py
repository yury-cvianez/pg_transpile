"""Public SQL Server to PostgreSQL transpilation interface."""

from .sql.converter import convert
from .sql.errors import TranspileError
from .sql.parser import parse


def transpile_sql(source: str) -> str:
    """Convert one supported T-SQL object definition to PostgreSQL SQL."""
    return convert(parse(source), source)


__all__ = ["TranspileError", "transpile_sql"]
