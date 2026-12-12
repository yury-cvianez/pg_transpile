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

The tool verifies SQL Server 2022, PostgreSQL 17 or 18, the configured source schema, and the existing target schema with `USAGE` and `CREATE` privileges. It lists Functions, Views, and Procedures in that order. Each non-empty list is shown in columns that fit the terminal, split into pages when it does not fit, with `[x]` beside the marked objects. Object numbers are positions in the full list and stay the same under a filter. Commands, one per line:

- `1,3` or `1-3` marks objects; `-1,3` unmarks them. Numbers refer to the full list, so they also reach objects hidden by the filter.
- `*` marks every object matching the current filter; `-*` unmarks them.
- `/texto` filters by name (case-insensitive substring); `/` clears the filter.
- `>` and `<` move to the next and previous page; `?` shows the commands.
- Enter confirms the marked objects (none if nothing is marked).

Selected objects keep the order of the list. The final report groups objects by kind (`✔` created, `↷` already in the target, `✘` failed), then details each failure with its converted SQL when there is one, and ends with the totals. Colors are used only in an interactive terminal and are turned off by `NO_COLOR`. After all three selections, the selected objects are read, converted, and created in the configured PostgreSQL schema as one batch, ordered so that a selected object is created after the selected objects it references. Objects already present in the target are skipped; conversion or creation failures are reported per object and do not stop independent objects.

Before creating an object, the tool checks that every object it references (tables, Views, Functions, Procedures) exists in PostgreSQL. References to the source database and schema use the target schema; references to other schemas are checked under the same schema name. An object with a missing reference is not created and gets one more attempt at the end, in dependency order; if a reference is still missing, it fails with the pending references. A reference to another SQL Server database (`other_db.schema.object`) is reported as unresolved and is not rewritten.

## Transpile supported definitions

The initial SQL parser and converter can be called without database connections:

```python
from pg_transpile import transpile_sql

postgres_sql = transpile_sql(
    "CREATE FUNCTION dbo.AddOne(@value INT) "
    "RETURNS INT AS BEGIN RETURN @value + 1; END"
)
```

The parser converts:

- **Functions:** scalar Functions with expressions, local variables, assignments, nested `IF` blocks, `WHILE` and `RETURN`.
- **Views:** named CTEs, `CASE`, null checks, `IN` lists, `DISTINCT`, aliases, `INNER JOIN`/`LEFT JOIN` and grouping.
- **Procedures:**
  - `OUTPUT` parameters, local variables, `IF`/`WHILE` blocks and `RETURN;`.
  - `INSERT`, `UPDATE` (including `UPDATE alias ... FROM ... INNER JOIN` with a CTE) and `DELETE`.
  - Temporary tables, created with `CREATE TABLE #t` or `SELECT ... INTO #t`.
  - `SELECT @v = ...` assignments, which keep T-SQL semantics: zero rows leave the variables unchanged and the last row wins.
  - `@@ROWCOUNT` right after a statement that affects rows, and `SCOPE_IDENTITY()` right after `INSERT ... VALUES`.
  - `CONVERT` and `OBJECT_ID('tempdb..#t')`.
  - Calls to other Procedures with `EXEC ... OUTPUT`.
  - `LOCAL` cursors with `FETCH NEXT` and `@@FETCH_STATUS`.
  - `TRY`/`CATCH`.
  - Ordered result queries.

`SET NOCOUNT ON` and `SET XACT_ABORT ON` are ignored, and supported `THROW` statements become PostgreSQL exceptions.

During migration, a source Procedure becomes one of two PostgreSQL objects:

- **Result `SELECT`, no `OUTPUT` parameters:** a table-returning Function, provided it has one result shape and its result-column metadata can be determined. Call it with `SELECT`:

  ```sql
  SELECT * FROM "dbo"."RelatorioVendasClientes"('2025-01-01', '2025-01-31');
  ```

- **All other Procedures:** a PostgreSQL Procedure. `OUTPUT` parameters become `INOUT`. A result `SELECT` is returned in an `OUT "resultado" REFCURSOR`, which the caller reads in the same transaction (docs/adr/0003):

  ```sql
  BEGIN;
  CALL "dbo"."usp_ProcessarFechamento"('2025-01-01', '2025-01-31', 'ana', NULL, NULL, NULL, NULL, NULL);
  FETCH ALL FROM "resultado";
  COMMIT;
  ```

`BEGIN TRY` with `BEGIN TRANSACTION ... COMMIT` and a `BEGIN CATCH` that starts with `ROLLBACK` becomes a PL/pgSQL `EXCEPTION` block. The converted Procedure does not commit by itself: its changes are committed by the caller's transaction (docs/adr/0002). An argument passed to `EXEC` without `OUTPUT` is copied first, so the called Procedure cannot change the caller's variable.

Procedures with multiple sequential result sets cannot be represented as one PostgreSQL table-returning Function and are rejected with an explicit conversion error. Mutually exclusive result queries must have compatible output columns.

Unsupported syntax raises `TranspileError` with a source position; no SQL is returned for a partial conversion. The lexer and parser are implemented in this project and use the local keyword vocabulary without `sqlparse` or another parsing library.

Run the automated tests with:

```sh
python -m unittest discover -v
```

