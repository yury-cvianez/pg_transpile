"""Public SQL Server to PostgreSQL transpilation interface."""

from .sql.converter import convert
from .sql.errors import TranspileError
from .sql.parser import parse


def transpile_sql(
    source: str,
    *,
    source_schema: str | None = None,
    target_schema: str | None = None,
) -> str:
    """Convert one supported T-SQL object definition to PostgreSQL SQL."""
    return convert(
        parse(source),
        source,
        source_schema=source_schema,
        target_schema=target_schema,
    )


__all__ = ["TranspileError", "transpile_sql"]
