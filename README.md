# pg_transpile

Reads SQL Server procedures, views, and functions and translates supported definitions for PostgreSQL, with the goal of preserving observable behavior.

## Connect and select objects

Install the declared dependencies:

```sh
python -m pip install -r requirements.txt
```

Create a private JSON credentials file. It contains both the source and target database and schema; the transpilador reads it but does not create or delete it.

```json
{
  "source": {
    "server": "sqlserver.example.test,1433",
    "database": "app_source",
    "schema": "dbo",
    "user": "migration_reader",
    "password": "replace-me"
  },
  "target": {
    "host": "postgres.example.test",
    "port": 5432,
    "database": "app_target",
    "schema": "public",
    "user": "migration_writer",
    "password": "replace-me"
  }
}
```

Run the interactive connection and selection flow:

```sh
python -m pg_transpile --credentials /path/to/credentials.json
```

The tool verifies SQL Server 2022, PostgreSQL 17 or 18, the configured source schema, and the existing target schema with `USAGE` and `CREATE` privileges. It lists Functions, Views, and Procedures in that order. For each non-empty list, enter object numbers separated by commas, `todos` to select all, or press Enter to select none. Selected Functions are read, converted, and created in the configured PostgreSQL schema. Existing Functions are skipped; conversion or creation failures are reported per Function and do not stop subsequent Functions. Views and Procedures are currently only selected, pending their migration tickets.

## Transpile supported definitions

The initial SQL parser and converter can be called without database connections:

```python
from pg_transpile import transpile_sql

postgres_sql = transpile_sql(
    "CREATE FUNCTION dbo.AddOne(@value INT) "
    "RETURNS INT AS BEGIN RETURN @value + 1; END"
)
```

The parser converts scalar Functions with expressions, local variables, assignments, nested `IF` blocks, and `RETURN`; Views with `CASE`, null checks, aliases, and `INNER JOIN`/`LEFT JOIN`; and Procedures with local variables, conditional blocks, and single-row `INSERT`, `UPDATE`, and `DELETE` statements. Unsupported syntax raises `TranspileError` with a source position; no SQL is returned for a partial conversion. The lexer and parser are implemented in this project and use the local keyword vocabulary without `sqlparse` or another parsing library. The interactive migration flow currently creates selected Functions; Views and Procedures can be transpiled through `transpile_sql` but are not yet created by that flow.

Run the automated tests with:

```sh
python -m unittest discover -v
```

