import json
import tempfile
import unittest
from contextlib import contextmanager
from io import StringIO
from pathlib import Path

from pg_transpile.cli import main
from pg_transpile.migration_run import (
    FunctionMigrationStatus,
    MigrationRun,
    ObjectKind,
)
from tests.memory_target import MemoryTarget


class MemorySource:
    def __init__(self, definitions):
        self.definitions = definitions
        self.read_names = []

    def validate(self):
        pass

    def list_objects(self, kind):
        return ("unsupported", "db_error", "good", "already") if kind is ObjectKind.FUNCTION else ()

    def get_function_definition(self, name):
        self.read_names.append(name)
        return self.definitions.get(name)


def function_target():
    """A destination where "already" exists and creating "db_error" fails."""
    target = MemoryTarget(failures={'"db_error"': RuntimeError('syntax error near "db_error"')})
    target.add_routine(ObjectKind.FUNCTION, "already")
    return target


class MemoryConnector:
    def __init__(self, source, target):
        self.source = source
        self.target = target

    @contextmanager
    def connect(self, _credentials):
        yield self.source, self.target


class SelectFunctions:
    def select(self, kind, names, existing_count=0):
        if kind is ObjectKind.FUNCTION:
            return names
        return ()


class FunctionMigrationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.credentials_path = Path(self.directory.name) / "credentials.json"
        self.credentials_path.write_text(
            json.dumps(
                {
                    "source": {
                        "server": "sql.example.test",
                        "database": "source_db",
                        "schema": "dbo",
                        "user": "reader",
                        "password": "source-secret",
                    },
                    "target": {
                        "host": "postgres.example.test",
                        "port": 5432,
                        "database": "target_db",
                        "schema": "app",
                        "user": "writer",
                        "password": "target-secret",
                    },
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.directory.cleanup()

    def test_migrates_supported_functions_omits_existing_and_continues_after_failures(self):
        source = MemorySource(
            {
                "unsupported": "CREATE FUNCTION dbo.Unsupported() RETURNS CURSOR AS BEGIN RETURN 1; END",
                "db_error": "CREATE FUNCTION dbo.db_error() RETURNS INT AS BEGIN RETURN 1; END",
                "good": "CREATE FUNCTION dbo.Good() RETURNS INT AS BEGIN RETURN 1; END",
            }
        )
        target = function_target()
        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            SelectFunctions(),
        ).execute()

        statuses = {outcome.name: outcome.status for outcome in result.function_migrations}
        self.assertEqual(
            statuses,
            {
                "unsupported": FunctionMigrationStatus.FAILED,
                "db_error": FunctionMigrationStatus.FAILED,
                "good": FunctionMigrationStatus.CREATED,
            },
        )
        self.assertEqual(source.read_names, ["unsupported", "db_error", "good"])
        self.assertEqual(len(target.created_sql(ObjectKind.FUNCTION)), 1)
        self.assertIn('CREATE FUNCTION "app"."Good"()', target.created_sql(ObjectKind.FUNCTION)[0])
        self.assertIn("CURSOR", result.function_migrations[0].error)
        self.assertIn('CREATE FUNCTION "app"."db_error"()', result.function_migrations[1].sql)
        self.assertIn("syntax error near", result.function_migrations[1].error)

    def test_migrates_inline_table_function_with_catalog_result_columns(self):
        source = MemorySource(
            {"good": "CREATE FUNCTION dbo.Good() RETURNS TABLE AS RETURN (SELECT 1 AS a)"}
        )
        described = []

        def get_result_columns(kind, name):
            described.append((kind, name))
            return (("a", "int"),)

        source.get_result_columns = get_result_columns
        target = function_target()
        result = MigrationRun(
            self.credentials_path, MemoryConnector(source, target), SelectFunctions()
        ).execute()

        statuses = {outcome.name: outcome.status for outcome in result.function_migrations}
        self.assertEqual(statuses["good"], FunctionMigrationStatus.CREATED)
        self.assertEqual(described, [(ObjectKind.FUNCTION, "good")])
        self.assertIn('RETURNS TABLE ("a" INTEGER)', target.created_sql(ObjectKind.FUNCTION)[0])

    def test_cli_reports_function_failure_sql_and_nonzero_status(self):
        source = MemorySource(
            {
                "db_error": "CREATE FUNCTION dbo.db_error() RETURNS INT AS BEGIN RETURN 1; END",
                "good": "CREATE FUNCTION dbo.Good() RETURNS INT AS BEGIN RETURN 1; END",
            }
        )
        target = function_target()
        output = StringIO()
        error_output = StringIO()

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=MemoryConnector(source, target),
            selector=SelectFunctions(),
            output=output,
            error_output=error_output,
            input_fn=end_of_input,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("✘ Function db_error\n    syntax error near", output.getvalue())
        self.assertIn('    SQL convertido:\n      CREATE FUNCTION "app"."db_error"()', output.getvalue())
        self.assertIn("syntax error near", output.getvalue())
        self.assertEqual(len(target.created_sql(ObjectKind.FUNCTION)), 1)
        self.assertEqual(error_output.getvalue(), "")


def end_of_input(_prompt):
    """The operator ends the session after the first run (Ctrl+D)."""
    raise EOFError


if __name__ == "__main__":
    unittest.main()
