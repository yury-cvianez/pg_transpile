import unittest

from pg_transpile.adapters import PostgresTarget, SqlServerCatalog
from pg_transpile.credentials import SourceCredentials, TargetCredentials


class FakeCursor:
    def __init__(self, row=None, execute_error=None):
        self.row = row
        self.execute_error = execute_error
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


class FunctionAdapterTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
