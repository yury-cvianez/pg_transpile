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

    def test_postgres_checks_function_in_configured_schema(self):
        cursor = FakeCursor(row=(True,))
        target = PostgresTarget(
            FakeConnection(cursor),
            TargetCredentials("host", 5432, "database", "app", "writer", "secret"),
        )

        self.assertTrue(target.function_exists("Calculate"))
        self.assertIn("pg_catalog.pg_proc", cursor.query)
        self.assertEqual(cursor.parameters, ("app", "Calculate"))
        self.assertTrue(cursor.closed)

    def test_postgres_checks_function_signature_for_migrated_procedures(self):
        cursor = FakeCursor(row=(True,))
        target = PostgresTarget(
            FakeConnection(cursor),
            TargetCredentials("host", 5432, "database", "app", "writer", "secret"),
        )

        self.assertTrue(target.function_exists("ReadValue", ("INTEGER",)))

        self.assertIn("proc.prokind = 'f'", cursor.query)
        self.assertIn("proc.proargtypes::text", cursor.query)
        self.assertEqual(cursor.parameters, ("app", "ReadValue", 1, ["INTEGER"]))
        self.assertTrue(cursor.closed)

    def test_postgres_checks_dependency_by_kind_in_its_own_schema(self):
        credentials = TargetCredentials("host", 5432, "database", "app", "writer", "secret")
        for kind, fragment in (
            (DependencyKind.RELATION, "relation.relkind IN ('r', 'p', 'v', 'm', 'f')"),
            (DependencyKind.FUNCTION, "proc.prokind = 'f'"),
            (DependencyKind.PROCEDURE, "proc.prokind = 'p'"),
        ):
            with self.subTest(kind=kind):
                cursor = FakeCursor(row=(False,))
                target = PostgresTarget(FakeConnection(cursor), credentials)

                self.assertFalse(target.dependency_exists(kind, "sales", "Orders"))
                self.assertIn(fragment, cursor.query)
                self.assertEqual(cursor.parameters, ("sales", "Orders"))
                self.assertTrue(cursor.closed)

    def test_postgres_checks_view_and_procedure_in_configured_schema(self):
        view_cursor = FakeCursor(row=(True,))
        procedure_cursor = FakeCursor(row=(True,))
        credentials = TargetCredentials("host", 5432, "database", "app", "writer", "secret")
        target = PostgresTarget(FakeConnection(view_cursor), credentials)

        self.assertTrue(target.view_exists("Active"))
        self.assertIn("pg_catalog.pg_class", view_cursor.query)
        self.assertIn("relation.relkind = 'v'", view_cursor.query)
        self.assertEqual(view_cursor.parameters, ("app", "Active"))

        target = PostgresTarget(FakeConnection(procedure_cursor), credentials)
        self.assertTrue(target.procedure_exists("Refresh", ("INTEGER",)))
        self.assertIn("pg_catalog.pg_proc", procedure_cursor.query)
        self.assertIn("proc.prokind = 'p'", procedure_cursor.query)
        self.assertIn("proc.proargtypes::text", procedure_cursor.query)
        self.assertEqual(
            procedure_cursor.parameters,
            ("app", "Refresh", 1, ["INTEGER"]),
        )
        self.assertTrue(view_cursor.closed)
        self.assertTrue(procedure_cursor.closed)

    def test_postgres_commits_each_created_function(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        target = PostgresTarget(
            connection,
            TargetCredentials("host", 5432, "database", "app", "writer", "secret"),
        )

        target.create_function('CREATE FUNCTION "app"."Calculate"() RETURNS INT')

        self.assertEqual(cursor.query, 'CREATE FUNCTION "app"."Calculate"() RETURNS INT')
        self.assertEqual(connection.commits, 1)
        self.assertEqual(connection.rollbacks, 0)
        self.assertTrue(cursor.closed)

    def test_postgres_commits_each_created_view_and_procedure(self):
        view_cursor = FakeCursor()
        procedure_cursor = FakeCursor()
        view_connection = FakeConnection(view_cursor)
        procedure_connection = FakeConnection(procedure_cursor)
        target_credentials = TargetCredentials(
            "host", 5432, "database", "app", "writer", "secret"
        )

        PostgresTarget(view_connection, target_credentials).create_view("CREATE VIEW app.v AS SELECT 1")
        PostgresTarget(procedure_connection, target_credentials).create_procedure(
            "CREATE PROCEDURE app.p() LANGUAGE plpgsql AS $$ BEGIN NULL; END $$"
        )

        self.assertEqual(view_cursor.query, "CREATE VIEW app.v AS SELECT 1")
        self.assertEqual(procedure_cursor.query, "CREATE PROCEDURE app.p() LANGUAGE plpgsql AS $$ BEGIN NULL; END $$")
        self.assertEqual(view_connection.commits, 1)
        self.assertEqual(procedure_connection.commits, 1)
        self.assertEqual(view_connection.rollbacks, 0)
        self.assertEqual(procedure_connection.rollbacks, 0)
        self.assertTrue(view_cursor.closed)
        self.assertTrue(procedure_cursor.closed)

    def test_postgres_rolls_back_failed_function_creation(self):
        cursor = FakeCursor(execute_error=RuntimeError("syntax error"))
        connection = FakeConnection(cursor)
        target = PostgresTarget(
            connection,
            TargetCredentials("host", 5432, "database", "app", "writer", "secret"),
        )

        with self.assertRaisesRegex(RuntimeError, "syntax error"):
            target.create_function("broken SQL")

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
