import unittest
from unittest import mock

from pg_transpile.adapters import DatabaseConnector, PostgresTarget, SqlServerCatalog
from pg_transpile.credentials import (
    MigrationCredentials,
    SourceCredentials,
    TargetCredentials,
)
from pg_transpile.errors import MigrationError
from pg_transpile.transpiler import DependencyKind, ObjectKind


class FakeCursor:
    def __init__(self, row=None, execute_error=None, rows=()):
        self.row = row
        self.execute_error = execute_error
        self.rows = rows
        self.query = None
        self.parameters = None
        self.closed = False

    def execute(self, query, parameters=None):
        self.query = query
        self.parameters = parameters
        if self.execute_error:
            raise self.execute_error

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, cursor):
        self.test_cursor = cursor
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return self.test_cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class LockTimeoutError(Exception):
    """Shaped like the mssql-python error for SQL Server error 1222."""

    native_error = 1222


def _locked_source():
    return SqlServerCatalog(
        FakeConnection(FakeCursor(execute_error=LockTimeoutError("Lock request time out"))),
        SourceCredentials("server", "database", "dbo", "reader", "secret"),
    )


class CatalogAdapterTests(unittest.TestCase):
    def test_sql_server_reads_definition_by_schema_and_name(self):
        cursor = FakeCursor(row=("CREATE FUNCTION dbo.Calculate() ...",))
        source = SqlServerCatalog(
            FakeConnection(cursor),
            SourceCredentials("server", "database", "dbo", "reader", "secret"),
        )

        definition = source.get_function_definition("Calculate")

        self.assertEqual(definition, "CREATE FUNCTION dbo.Calculate() ...")
        self.assertIn("sys.sql_modules", cursor.query)
        self.assertIn("sys.schemas", cursor.query)
        self.assertEqual(cursor.parameters[:2], ("dbo", "Calculate"))
        self.assertTrue(cursor.closed)

    def test_sql_server_reads_view_definition_by_schema_and_name(self):
        cursor = FakeCursor(row=("CREATE VIEW dbo.Active AS SELECT 1 AS value",))
        source = SqlServerCatalog(
            FakeConnection(cursor),
            SourceCredentials("server", "database", "dbo", "reader", "secret"),
        )

        definition = source.get_view_definition("Active")

        self.assertEqual(definition, "CREATE VIEW dbo.Active AS SELECT 1 AS value")
        self.assertIn("sys.sql_modules", cursor.query)
        self.assertIn("obj.type IN (?)", cursor.query)
        self.assertEqual(cursor.parameters, ("dbo", "Active", "V"))
        self.assertTrue(cursor.closed)

    def test_sql_server_reads_procedure_definition_by_schema_and_name(self):
        cursor = FakeCursor(row=("CREATE PROCEDURE dbo.Refresh AS BEGIN END",))
        source = SqlServerCatalog(
            FakeConnection(cursor),
            SourceCredentials("server", "database", "dbo", "reader", "secret"),
        )

        definition = source.get_procedure_definition("Refresh")

        self.assertEqual(definition, "CREATE PROCEDURE dbo.Refresh AS BEGIN END")
        self.assertIn("sys.sql_modules", cursor.query)
        self.assertIn("obj.type IN (?, ?, ?)", cursor.query)
        self.assertEqual(cursor.parameters, ("dbo", "Refresh", "P", "PC", "X"))
        self.assertTrue(cursor.closed)

    def test_sql_server_reads_result_columns_when_metadata_is_available(self):
        cursor = FakeCursor(rows=[(1, "value", "int", None, None)])
        source = SqlServerCatalog(
            FakeConnection(cursor),
            SourceCredentials("server", "database", "dbo", "reader", "secret"),
        )

        columns = source.get_result_columns(ObjectKind.PROCEDURE, "ReadValue")

        self.assertEqual(columns, (("value", "int"),))
        self.assertIn("sys.dm_exec_describe_first_result_set_for_object", cursor.query)
        self.assertEqual(cursor.parameters, ("dbo", "ReadValue"))
        self.assertTrue(cursor.closed)

    def test_sql_server_describes_table_function_columns_by_a_call_with_null_arguments(self):
        cursor = FakeCursor(rows=[(1, "total", "decimal(18,2)", None, None)])
        source = SqlServerCatalog(
            FakeConnection(cursor),
            SourceCredentials("server", "database", "dbo", "reader", "secret"),
        )

        columns = source.get_result_columns(ObjectKind.FUNCTION, "Totais")

        self.assertEqual(columns, (("total", "decimal(18,2)"),))
        self.assertIn("sys.dm_exec_describe_first_result_set(", cursor.query)
        self.assertIn("sys.parameters", cursor.query)
        self.assertEqual(cursor.parameters, ("dbo", "Totais", "dbo", "Totais"))
        self.assertTrue(cursor.closed)

    def test_sql_server_reports_a_locked_catalog_when_listing_objects(self):
        source = _locked_source()

        with self.assertRaisesRegex(MigrationError, "bloqueado por uma transação aberta"):
            source.list_objects(ObjectKind.FUNCTION)

    def test_sql_server_reports_a_locked_catalog_when_validating(self):
        with self.assertRaisesRegex(MigrationError, "bloqueado por uma transação aberta"):
            _locked_source().validate()

    def test_sql_server_reports_a_locked_catalog_when_reading_a_definition(self):
        with self.assertRaisesRegex(MigrationError, "bloqueado por uma transação aberta"):
            _locked_source().get_view_definition("Active")

    def test_sql_server_does_not_mistake_a_locked_catalog_for_missing_result_columns(self):
        with self.assertRaisesRegex(MigrationError, "bloqueado por uma transação aberta"):
            _locked_source().get_result_columns(ObjectKind.PROCEDURE, "ReadValue")

    def test_postgres_finds_function_and_view_by_name_in_configured_schema(self):
        credentials = TargetCredentials("host", 5432, "database", "app", "writer", "secret")
        for kind, fragment, parameters in (
            (ObjectKind.FUNCTION, "proc.prokind = %s", ("app", "Calculate", "f")),
            (ObjectKind.VIEW, "relation.relkind = 'v'", ("app", "Calculate")),
        ):
            with self.subTest(kind=kind):
                cursor = FakeCursor(row=(True,))
                target = PostgresTarget(FakeConnection(cursor), credentials)

                self.assertIs(target.existing_kind(kind, "Calculate"), kind)
                self.assertIn(fragment, cursor.query)
                self.assertEqual(cursor.parameters, parameters)
                self.assertTrue(cursor.closed)

    def test_postgres_finds_routine_of_either_kind_by_signature(self):
        # Function and Procedure share pg_proc's (name, argument types) key.
        credentials = TargetCredentials("host", 5432, "database", "app", "writer", "secret")
        for row, expected in ((("p",), ObjectKind.PROCEDURE), (("f",), ObjectKind.FUNCTION), (None, None)):
            with self.subTest(row=row):
                cursor = FakeCursor(row=row)
                target = PostgresTarget(FakeConnection(cursor), credentials)

                self.assertIs(target.existing_kind(ObjectKind.FUNCTION, "ReadValue", ("INTEGER",)), expected)
                self.assertIn("proc.prokind IN ('f', 'p')", cursor.query)
                self.assertIn("proc.proargtypes::text", cursor.query)
                self.assertEqual(cursor.parameters, ("app", "ReadValue", 1, ["INTEGER"]))
                self.assertTrue(cursor.closed)

    def test_postgres_checks_dependency_by_kind_in_its_own_schema(self):
        credentials = TargetCredentials("host", 5432, "database", "app", "writer", "secret")
        for kind, fragment, parameters in (
            (DependencyKind.RELATION, "relation.relkind IN ('r', 'p', 'v', 'm', 'f')", ("sales", "Orders")),
            (DependencyKind.FUNCTION, "proc.prokind = %s", ("sales", "Orders", "f")),
            (DependencyKind.PROCEDURE, "proc.prokind = %s", ("sales", "Orders", "p")),
        ):
            with self.subTest(kind=kind):
                cursor = FakeCursor(row=(False,))
                target = PostgresTarget(FakeConnection(cursor), credentials)

                self.assertFalse(target.dependency_exists(kind, "sales", "Orders"))
                self.assertIn(fragment, cursor.query)
                self.assertEqual(cursor.parameters, parameters)
                self.assertTrue(cursor.closed)

    def test_postgres_commits_each_created_object(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        target = PostgresTarget(
            connection,
            TargetCredentials("host", 5432, "database", "app", "writer", "secret"),
        )

        target.create('CREATE FUNCTION "app"."Calculate"() RETURNS INT')

        self.assertEqual(cursor.query, 'CREATE FUNCTION "app"."Calculate"() RETURNS INT')
        self.assertEqual(connection.commits, 1)
        self.assertEqual(connection.rollbacks, 0)
        self.assertTrue(cursor.closed)

    def test_postgres_rolls_back_failed_creation(self):
        cursor = FakeCursor(execute_error=RuntimeError("syntax error"))
        connection = FakeConnection(cursor)
        target = PostgresTarget(
            connection,
            TargetCredentials("host", 5432, "database", "app", "writer", "secret"),
        )

        with self.assertRaisesRegex(RuntimeError, "syntax error"):
            target.create("broken SQL")

        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)
        self.assertTrue(cursor.closed)


class SourceConnectionTests(unittest.TestCase):
    def test_source_session_fails_lock_waits_after_30_seconds(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        target = FakeConnection(FakeCursor())
        credentials = MigrationCredentials(
            SourceCredentials("server", "database", "dbo", "reader", "secret"),
            TargetCredentials("host", 5432, "database", "public", "writer", "secret"),
        )

        with mock.patch("mssql_python.connect", return_value=connection), mock.patch(
            "psycopg2.connect", return_value=target
        ):
            with DatabaseConnector().connect(credentials):
                pass

        self.assertEqual(cursor.query, "SET LOCK_TIMEOUT 30000")
        self.assertTrue(cursor.closed)


if __name__ == "__main__":
    unittest.main()
