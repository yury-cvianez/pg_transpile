# pg_transpile

Reads SQL Server Procedures, Views, and Functions and translates supported definitions to PostgreSQL, with the goal of preserving observable behavior (behavioral equivalence). The work object is the SQL definition, not the data.

## How it works

A run goes through these steps, in order:

1. **Credentials.** Reads the JSON file with the source (SQL Server) and target (PostgreSQL) connections and schemas.
2. **Validation.** Checks SQL Server 2022, PostgreSQL 17 or 18, the source schema, and the existing target schema with `USAGE` and `CREATE` privileges. Any failure stops the run before selection. Source queries wait at most 30 seconds for a lock (`SET LOCK_TIMEOUT`): an open transaction with uncommitted DDL in another session (for example an editor in manual-commit mode) locks the catalog, and the run fails asking for a `COMMIT` or `ROLLBACK` in that session instead of waiting forever.
3. **Selection.** Lists the source schema's Functions, Views, and Procedures, in that order, and the operator marks what to migrate (see [Selecting objects](#selecting-objects)).
4. **Read and convert.** Each selected object's definition is read and transpiled: lexer → parser (syntax tree) → PostgreSQL converter. The transpiler also decides the target object: a Procedure with a result `SELECT` becomes a Function; without one it stays a Procedure (docs/adr/0005). A conversion failure marks only that object as failed; a partial conversion is never created.
5. **Skip existing objects.** An object already present in the target (same kind, name, and argument types) is not replaced.
6. **Dependency order.** Selected objects are created after the selected objects they reference; without a dependency between them, selection order is kept.
7. **Dependency check.** Before creating an object, every object it references (tables, Views, Functions, Procedures) must exist in PostgreSQL. References to the source database and schema use the target schema; references to other schemas are checked under the same schema name. An object with a missing reference waits and gets one more attempt at the end, in dependency order; if a reference is still missing, it fails with the pending references. A reference to another SQL Server database (`other_db.schema.object`) is reported as unresolved and is not rewritten.
8. **Creation.** Each object is created in its own transaction (commit on success, rollback on failure), so one failure does not stop independent objects (docs/adr/0001).
9. **Report.** Groups objects by kind (`✔` created, `↷` already in the target, `✘` failed), details each failure with its converted SQL when there is one, and ends with the totals. The exit code is `1` when any object failed, `130` when the selection is cancelled (Ctrl+C / EOF).

The tool does not create databases or schemas, does not replace existing objects, and does not run the created routines to compare results. See [Restrictions and cautions](#restrictions-and-cautions) before migrating.

## Usage

Install the declared dependencies:

```sh
python -m pip install -r requirements.txt
```

Create a private JSON credentials file (keep it out of git). It contains both the source and target database and schema; the tool reads it but does not create or delete it.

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

Run:

```sh
python -m pg_transpile --credentials /path/to/credentials.json
```

### Selecting objects

Each non-empty list (Functions, then Views, then Procedures) is shown in columns that fit the terminal, split into pages when it does not fit, with `[x]` beside the marked objects. Object numbers are positions in the full list and stay the same under a filter. Commands, one per line:

- `1,3` or `1-3` marks objects; `-1,3` unmarks them. Numbers refer to the full list, so they also reach objects hidden by the filter.
- `*` marks every object matching the current filter; `-*` unmarks them.
- `/texto` filters by name (case-insensitive substring); `/` clears the filter.
- `>` and `<` move to the next and previous page; `?` shows the commands.
- Enter confirms the marked objects (none if nothing is marked).

Selected objects keep the order of the list. Colors are used only in an interactive terminal and are turned off by `NO_COLOR`.

### Migrating more in the same session

After the report the session stays open and asks for the next kind to migrate:

```
Migrar mais (view, function, procedure; sair encerra): view
```

Typing `view`, `function` or `procedure` (any case; plural also accepted) shows that kind's list again, with the objects re-read from the source, then migrates the selection. Each round opens and closes its own connections, so an idle session holds none. The session ends on `sair`, at end of input (Ctrl+D), or after 20 minutes without a typed line at any prompt (on a POSIX terminal; on Windows and with piped input there is no time limit). The exit code is 1 if any round had a failure, otherwise 0. Ctrl+C during a selection still cancels with code 130.

## Restrictions and cautions

Read this before migrating. A created object means the definition was converted and accepted by PostgreSQL, not that it behaves like the original in every case. The points below are the ones most likely to break an application or change a result.

### What the tool does not migrate

- **Tables, data, indexes, constraints, sequences, triggers, types and permissions.** They must already exist in the target: every referenced table must be there before a View or routine that uses it (step 7 of [How it works](#how-it-works)).
- **Existing objects are never replaced.** To migrate a fixed or changed object again, drop it in PostgreSQL first. This includes objects created by an older version of this tool with another shape (for example a Procedure that is now migrated as a Function).
- **No execution or result comparison.** The tool does not run the created routines. Test them against the same data in both databases before switching an application over.
- **Only an explicit T-SQL subset converts.** Anything else fails with its position, for example `TOP … PERCENT` (other than `TOP 100 PERCENT`), `OFFSET`/`FETCH`, `MERGE`, `RAISERROR`, `ERROR_NUMBER()`, `COLLATE`, `NOLOCK` and `ROWS`/`RANGE` window frames. A built-in function the tool does not know (such as `NEWID()`) is taken as a user Function and the object fails with that function as a missing reference.

### Callers must change: EXEC no longer works the same way

- **A Procedure that returns rows becomes a Function** (docs/adr/0005). Code that ran `EXEC dbo.usp_Report @a, @b` now has to read it as a Function:
  - one result set and no `OUTPUT`: `SELECT * FROM "dbo"."usp_Report"(a, b)`;
  - `OUTPUT` parameters or several result sets: `SELECT * FROM "dbo"."usp_Report"(…)`, which returns the output values and cursor names, then `FETCH ALL FROM "resultado"` (and `"resultado_2"`, …) **in the same transaction**. Close the cursors (`CLOSE "resultado"`) before calling it again in that transaction: their names are fixed, and a second call fails with "cursor already in use".
- **A Procedure without rows stays a Procedure** and is called with `CALL "dbo"."usp_Cancel"(…)`. Pass `NULL` in the position of each `OUTPUT` parameter; their values come back as the row `CALL` returns.
- **Inside migrated code**, `EXEC` becomes `CALL`. If the called Procedure became a Function, the caller fails with it as a missing reference: that call has to be rewritten by hand.
- **Names keep their case and are quoted.** PostgreSQL folds unquoted names to lowercase, so callers must write `"dbo"."usp_Report"` and `"ColumnName"` exactly, with quotes.
- **Arguments are matched by type.** `BIT` and `TINYINT` parameters become `SMALLINT`, and PostgreSQL does not find the routine for a plain integer: write `0::smallint` (drivers must bind those parameters as `SMALLINT`). Parameters with defaults can be omitted only at the end of the call.

### Transactions and errors

- **A converted routine never commits.** `BEGIN TRANSACTION`/`COMMIT` are removed and the work is committed by the caller's transaction (docs/adr/0002). With autocommit each call is its own transaction; without it, the caller must `COMMIT`. Work that SQL Server had already committed before a later error is rolled back as a whole in PostgreSQL.
- **Guards against an outer transaction disappear.** `@@TRANCOUNT` outside `TRY`/`CATCH` is always 0 (docs/adr/0008), so `IF @@TRANCOUNT > 0 THROW …` never fires.
- **Errors change shape.** `THROW 50001, 'msg', 1` raises SQLSTATE `50001` with the same message; an application that read the SQL Server error number has to read the SQLSTATE. Numbers that do not fit a SQLSTATE are rejected. `ERROR_MESSAGE()` becomes PostgreSQL's message for errors the database itself raises, so its text differs from SQL Server's.

### Results that can differ

- **Text comparison is case-sensitive.** SQL Server databases usually use a case-insensitive collation (`…_CI_AS`, or `…_CI_AI`, which also ignores accents); PostgreSQL's default collation distinguishes both, so `WHERE Status = 'cancelado'` stops matching `'CANCELADO'`. Comparisons with `VARCHAR` also stop ignoring trailing spaces (`'a' = 'a '` is true in SQL Server, false in PostgreSQL). Check filters, joins, `GROUP BY`, `DISTINCT` and `UNION`/`EXCEPT`/`INTERSECT` on text columns: `'a'` and `'A'` are one row in SQL Server and two in PostgreSQL.
- **Current time.** `GETDATE()`/`SYSDATETIME()` become `now()`, which is the start of the current transaction (it does not advance inside it) in the session's `TimeZone`, not the server's local clock. Set `TimeZone` for the application if the values must match.
- **Dates.** The date functions assume the source's `us_english` and `DATEFIRST 7` (docs/adr/0006). `DATEADD` on a `DATE` returns a `TIMESTAMP`. `DATETIME2(7)` keeps 6 fraction digits (docs/adr/0007).
- **Text from other types.** `CONCAT` and implicit conversions write dates and numbers in PostgreSQL's format (ISO dates), not SQL Server's default style. `CONVERT` with a style keeps SQL Server's format.
- **Types.** `NVARCHAR` becomes `VARCHAR` (the target database should use `UTF8`), `MONEY` becomes `NUMERIC`, `VARCHAR(MAX)` becomes `TEXT`, `VARBINARY` becomes `BYTEA`.
- **`TOP (NULL)`.** SQL Server fails on a `NULL` row count; PostgreSQL's `LIMIT NULL` returns every row. A `TOP (@p)` whose parameter may be `NULL` needs a check before the query.
- **Locks.** `WITH (UPDLOCK, HOLDLOCK)` locks the rows read until the end of the caller's transaction, but no longer prevents inserts of new matching rows; outside a transaction the lock is held longer than in SQL Server (docs/adr/0009).

### Permissions

The created routines run with the **caller's** privileges (PostgreSQL's default, `SECURITY INVOKER`). SQL Server's ownership chaining, where permission to `EXEC` a Procedure is enough to touch its tables, does not exist: grant the callers access to the tables, or review the routine and make it `SECURITY DEFINER` by hand. PostgreSQL also grants `EXECUTE` on new Functions and Procedures to `PUBLIC`; revoke it where that matters.

## Architecture

```
cli ──► MigrationRun ──► DatabaseConnector ──► SqlServerCatalog (source)
            │                              └─► PostgresTarget  (target)
            ├──► ObjectSelector (ConsoleSelector)
            └──► transpiler ──► sql: lexer → parser → ast → converter
                                         └─► references (Dependências)
```

| Module | Responsibility |
| --- | --- |
| `cli.py` | Entry point: arguments, the run, the final report and the exit code. |
| `migration_run.py` | The workflow: validates, asks for the selection, converts the batch, orders by dependency, creates, and returns one result per object. Talks to the databases and the operator only through the `SourceCatalog`, `TargetCatalog`, `DatabaseConnector`, and `ObjectSelector` protocols. |
| `adapters.py` | Concrete implementations of those protocols: `SqlServerCatalog` (`mssql-python`) reads catalogs and definitions; `PostgresTarget` (`psycopg2`) validates the target, checks existing objects and dependencies, and creates objects. |
| `selection.py` | `ConsoleSelector`: paginated, filterable selection in the terminal. |
| `console.py` | ANSI styling, enabled only on an interactive terminal without `NO_COLOR`. |
| `credentials.py` | Loading and validation of the credentials file. |
| `transpiler.py` | Public transpilation interface (`transpile_sql`) and `SourceObject`: one read of the source object, with the target object's kind and argument types and its dependencies. |
| `sql/lexer.py`, `sql/parser.py`, `sql/ast.py` | Own lexer and recursive-descent parser for an explicit T-SQL subset, producing a syntax tree with source positions. No parsing library. |
| `sql/converter.py` | Renders the syntax tree as PostgreSQL (PL/pgSQL for routines). |
| `sql/references.py` | Extracts the objects a definition references (its Dependências). |

Design decisions:

- **Fail per object, not per run.** Each object is converted and created independently; unsupported syntax raises `TranspileError` with a source position and nothing partial is installed (docs/adr/0001).
- **The transpiler decides the target object**, so the workflow does not parse SQL; it only orders, checks, and creates.
- **Explicit boundaries.** Databases and the terminal sit behind small protocols; tests replace them with fakes.
- **`TRY`/`CATCH` with a transaction** becomes an `EXCEPTION` block and the converted routine does not commit by itself (docs/adr/0002); **a Procedure with `OUTPUT` and a result set, or several result sets,** becomes a Function that returns each result in a `REFCURSOR` (docs/adr/0005).

Vocabulary follows `GLOSSARY.md`; architecture decisions are in `docs/adr/`.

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

- **Functions:** scalar Functions with expressions, local variables, assignments, nested `IF` blocks, `WHILE` and `RETURN`. Inline table Functions (`RETURNS TABLE AS RETURN (…)`, with CTEs) become SQL table Functions whose column types are read from the SQL Server catalog (docs/adr/0010).
- **Views:** named CTEs, `CASE`, null checks, `IN` lists, `DISTINCT`, aliases, `INNER JOIN`/`LEFT JOIN` and grouping.
- **Any query** (Views, Functions, CTEs, subqueries and Procedure statements): `TOP n`/`TOP (expression)` becomes `LIMIT`, `TOP … WITH TIES` becomes `FETCH FIRST … ROWS WITH TIES`, and `TOP 100 PERCENT` limits nothing; `ORDER BY` is accepted wherever SQL Server accepts it (with `TOP` outside Procedure statements). `UNION`, `UNION ALL`, `EXCEPT` and `INTERSECT` keep T-SQL's precedence (`INTERSECT` first); a `TOP` limits only its own branch, and a final `ORDER BY` orders the whole result.
- **Procedures:**
  - Parameter defaults (`@p INT = 0`, constants only; see ADR 0004), `OUTPUT` parameters, local variables, `IF`/`WHILE` blocks and `RETURN;`.
  - `INSERT` (including `WITH ... INSERT INTO ... SELECT`), `UPDATE` (including `UPDATE alias ... FROM ... INNER JOIN` with a CTE) and `DELETE`.
  - Temporary tables, created with `CREATE TABLE #t` or `SELECT ... INTO #t`.
  - `SELECT @v = ...` assignments, which keep T-SQL semantics: zero rows leave the variables unchanged and the last row wins.
  - `@@ROWCOUNT` right after a statement that affects rows, and `SCOPE_IDENTITY()` right after `INSERT ... VALUES`.
  - `CONVERT(text, date, style)` with styles 23, 103, 112, 120 and 121 for a variable, parameter or `CAST` of known date type, formatted as SQL Server does for that type.
  - `CONCAT`, `LTRIM`/`RTRIM`, `ERROR_MESSAGE()` in `CATCH` and `IF XACT_STATE() <> 0 ROLLBACK`. `CONCAT` turns date, `FLOAT` and `MONEY` arguments into text in PostgreSQL's format (ISO dates), not in SQL Server's default style (`Jan  1 2024 10:00AM`); convert them with `CONVERT(…, style)` when the text matters.
  - `CAST`, `CONVERT`, `OBJECT_ID('tempdb..#t')` and `DROP TABLE IF EXISTS #t` (temporary tables only: on a permanent table it would make the table a required Dependência, exactly when it may be missing).
  - `@@TRANCOUNT` outside `TRY`/`CATCH`, which is always 0 because the converted routine runs in the caller's transaction (docs/adr/0008).
  - `COUNT`/`SUM`/`AVG`/`MIN`/`MAX` with `DISTINCT`, scalar subqueries (one column, possibly correlated) in expressions and `[NOT] EXISTS (subquery)`.
  - Table hint `WITH (UPDLOCK[, HOLDLOCK][, ROWLOCK])` on a statement-level `SELECT`, which becomes a `FOR UPDATE` row lock taken just before it; `HOLDLOCK`'s key-range protection is lost (docs/adr/0009).
  - Window functions with `PARTITION BY` and/or `ORDER BY` (no `ROWS`/`RANGE` frame), and column aliases without `AS`.
  - `VARCHAR(MAX)`/`NVARCHAR(MAX)` become `TEXT`; `BINARY`/`VARBINARY` of any length become `BYTEA`.
  - `DATETIME2` and `DATETIME2(7)` become `TIMESTAMP`, dropping the 7th fraction digit (docs/adr/0007).
  - Date functions `DATEADD`, `DATEDIFF`, `DATEPART`, `DATENAME`, `YEAR`/`MONTH`/`DAY`, `DATEFROMPARTS`, `EOMONTH`, `GETUTCDATE` and `FORMAT` with a date pattern, using the source server's `us_english` and `DATEFIRST 7` (docs/adr/0006).
  - Calls to other Procedures with `EXEC ... OUTPUT`.
  - `LOCAL` cursors with `FETCH NEXT` and `@@FETCH_STATUS`.
  - `TRY`/`CATCH`.
  - Ordered result queries.

`SET NOCOUNT ON` and `SET XACT_ABORT ON` are ignored, and supported `THROW` statements become PostgreSQL exceptions.

During migration, a source Procedure becomes one of three PostgreSQL objects (docs/adr/0005):

- **One result `SELECT`, no `OUTPUT` parameters:** a table-returning Function, provided it has one result shape and its result-column metadata can be determined. Call it with `SELECT`:

  ```sql
  SELECT * FROM "dbo"."RelatorioVendasClientes"('2025-01-01', '2025-01-31');
  ```

- **Result `SELECT` with `OUTPUT` parameters, or several result sets:** a Function. `OUTPUT` parameters become `INOUT` and each result set is returned in an `OUT "resultado"` REFCURSOR (`resultado_2`, …). The caller gets the output values and cursor names in one row, then reads each cursor in the same transaction:

  ```sql
  BEGIN;
  SELECT * FROM "dbo"."usp_ProcessarFechamento"('2025-01-01', '2025-01-31', 'ana', NULL, NULL, NULL, NULL);
  FETCH ALL FROM "resultado";
  COMMIT;
  ```

- **No result `SELECT`:** a PostgreSQL Procedure, called with `CALL`. `OUTPUT` parameters become `INOUT`.

`BEGIN TRY` with `BEGIN TRANSACTION ... COMMIT` and a `BEGIN CATCH` that starts with `ROLLBACK` becomes a PL/pgSQL `EXCEPTION` block. Before `BEGIN TRANSACTION` the `TRY` may hold commands that change no data (such as `IF ... THROW` validation); after `COMMIT`, besides result `SELECT`s and `SET`, a `DROP TABLE #t` is accepted when the `CATCH` ends with `THROW`. The converted Procedure does not commit by itself: its changes are committed by the caller's transaction (docs/adr/0002). An argument passed to `EXEC` without `OUTPUT` is copied first, so the called Procedure cannot change the caller's variable.

Mutually exclusive result queries (in `IF`/`ELSE` branches) count as one result set and must have compatible output columns.

Unsupported syntax raises `TranspileError` with a source position; no SQL is returned for a partial conversion. The lexer and parser are implemented in this project and use the local keyword vocabulary without `sqlparse` or another parsing library.

## Tests

```sh
python -m unittest
```

Tests use the standard library `unittest`, with fake source and target catalogs; they do not need a database.

