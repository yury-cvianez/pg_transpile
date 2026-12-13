import json
import tempfile
import unittest
from contextlib import contextmanager
from io import StringIO
from pathlib import Path

from pg_transpile.cli import main
from pg_transpile.migration_run import MigrationRun, MigrationStatus, ObjectKind
from tests.memory_target import MemoryTarget


class MemorySource:
    def __init__(self):
        self.definitions = {
            ObjectKind.VIEW: {
                "unsupported_view": "CREATE VIEW dbo.Unsupported AS SELECT id FROM dbo.Item JOIN dbo.Other ON Item.id = Other.id",
                "db_error_view": "CREATE VIEW dbo.db_error_view AS SELECT 1 AS value",
                "good_view": (
                    "CREATE VIEW dbo.GoodView AS WITH Items AS "
                    "(SELECT id FROM dbo.Item) SELECT id FROM Items"
                ),
            },
            ObjectKind.PROCEDURE: {
                "unsupported_proc": "CREATE PROCEDURE dbo.Unsupported AS BEGIN PRINT 'other'; END",
                "db_error_proc": "CREATE PROCEDURE dbo.db_error_proc AS BEGIN END",
                "good_proc": "CREATE PROCEDURE dbo.GoodProc AS BEGIN END",
                "already_proc": "CREATE PROCEDURE dbo.already_proc AS BEGIN END",
                "overloaded_proc": "CREATE PROCEDURE dbo.overloaded_proc @id INT AS BEGIN END",
            },
        }
        self.reads = []

    def validate(self):
        pass

    def list_objects(self, kind):
        if kind is ObjectKind.VIEW:
            return ("unsupported_view", "db_error_view", "good_view", "already_view")
        if kind is ObjectKind.PROCEDURE:
            return (
                "unsupported_proc",
                "db_error_proc",
                "good_proc",
                "already_proc",
                "overloaded_proc",
            )
        return ()

    def get_function_definition(self, _name):
        raise AssertionError("Function was not selected")

    def get_view_definition(self, name):
        self.reads.append((ObjectKind.VIEW, name))
        return self.definitions[ObjectKind.VIEW].get(name)

    def get_procedure_definition(self, name):
        self.reads.append((ObjectKind.PROCEDURE, name))
        return self.definitions[ObjectKind.PROCEDURE].get(name)


class ResultMemorySource(MemorySource):
    def __init__(self):
        super().__init__()
        self.definitions[ObjectKind.PROCEDURE].update(
            {
                "result_proc": (
                    "CREATE PROCEDURE dbo.result_proc @value INT AS BEGIN "
                    "SELECT @value AS value; END"
                ),
                "no_result_proc": "CREATE PROCEDURE dbo.no_result_proc AS BEGIN END",
            }
        )

    def list_objects(self, kind):
        if kind is ObjectKind.PROCEDURE:
            return ("result_proc", "no_result_proc")
        return super().list_objects(kind)

    def get_result_columns(self, _kind, name):
        return (("value", "int"),) if name == "result_proc" else None


def view_procedure_target():
    """A destination with "already_view", "already_proc" and an overload of
    "overloaded_proc"; creating "db_error_view" or "db_error_proc" fails."""
    target = MemoryTarget(
        tables=(("app", "Item"), ("app", "Other")),
        failures={
            '"db_error_view"': RuntimeError("view creation failed"),
            '"db_error_proc"': RuntimeError("procedure creation failed"),
        },
    )
    target.add_view("already_view")
    target.add_routine(ObjectKind.PROCEDURE, "already_proc", ())
    target.add_routine(ObjectKind.PROCEDURE, "overloaded_proc", ("TEXT",))
    return target


class MemoryConnector:
    def __init__(self, source, target):
        self.source = source
        self.target = target

    @contextmanager
    def connect(self, _credentials):
        yield self.source, self.target


class SelectAll:
    def __init__(self):
        self.calls = []

    def select(self, kind, names, existing_count=0):
        self.calls.append((kind, tuple(names), existing_count))
        return names


class SelectProcedures:
    def select(self, kind, names, existing_count=0):
        return names if kind is ObjectKind.PROCEDURE else ()


class ViewProcedureMigrationTests(unittest.TestCase):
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
                        "password": "secret",
                    },
                    "target": {
                        "host": "postgres.example.test",
                        "port": 5432,
                        "database": "target_db",
                        "schema": "app",
                        "user": "writer",
                        "password": "secret",
                    },
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.directory.cleanup()

    def test_migrates_selected_views_and_procedures_independently(self):
        source = MemorySource()
        target = view_procedure_target()
        selector = SelectAll()
        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            selector,
        ).execute()

        # Objects already in the destination are not offered for selection.
        self.assertEqual(
            selector.calls,
            [
                (ObjectKind.VIEW, ("unsupported_view", "db_error_view", "good_view"), 1),
                (
                    ObjectKind.PROCEDURE,
                    ("unsupported_proc", "db_error_proc", "good_proc", "overloaded_proc"),
                    1,
                ),
            ],
        )
        self.assertEqual(
            {item.name: item.status for item in result.view_migrations},
            {
                "unsupported_view": MigrationStatus.FAILED,
                "db_error_view": MigrationStatus.FAILED,
                "good_view": MigrationStatus.CREATED,
            },
        )
        self.assertEqual(
            {item.name: item.status for item in result.procedure_migrations},
            {
                "unsupported_proc": MigrationStatus.FAILED,
                "db_error_proc": MigrationStatus.FAILED,
                "good_proc": MigrationStatus.CREATED,
                "overloaded_proc": MigrationStatus.CREATED,
            },
        )
        # A View exists by name, without reading its definition; a
        # Procedure's Objeto de destino is only known from its definition
        # (ADR 0005), so the listing reads every Procedure, once: the
        # migration reuses that read.
        listed_procedures = [
            (ObjectKind.PROCEDURE, name) for name in source.list_objects(ObjectKind.PROCEDURE)
        ]
        self.assertEqual(
            source.reads,
            [
                *listed_procedures,
                (ObjectKind.VIEW, "unsupported_view"),
                (ObjectKind.VIEW, "db_error_view"),
                (ObjectKind.VIEW, "good_view"),
            ],
        )
        self.assertEqual(len(target.created_sql(ObjectKind.VIEW)), 1)
        self.assertIn('CREATE VIEW "app"."GoodView"', target.created_sql(ObjectKind.VIEW)[0])
        self.assertIn(
            'WITH "Items" AS (\nSELECT "id"\nFROM "app"."Item"\n)\nSELECT "id"\nFROM "Items"',
            target.created_sql(ObjectKind.VIEW)[0],
        )
        self.assertEqual(len(target.created_sql(ObjectKind.PROCEDURE)), 2)
        self.assertIn('CREATE PROCEDURE "app"."GoodProc"', target.created_sql(ObjectKind.PROCEDURE)[0])
        self.assertIn('CREATE PROCEDURE "app"."overloaded_proc"("id" INTEGER)', target.created_sql(ObjectKind.PROCEDURE)[1])
        self.assertIsNone(result.view_migrations[0].sql)
        self.assertIn("JOIN sem tipo explícito", result.view_migrations[0].error)
        self.assertIn('CREATE VIEW "app"."db_error_view"', result.view_migrations[1].sql)
        self.assertIn("view creation failed", result.view_migrations[1].error)
        self.assertIsNone(result.procedure_migrations[0].sql)
        self.assertIn("Comando ainda não é suportado", result.procedure_migrations[0].error)
        self.assertIn('CREATE PROCEDURE "app"."db_error_proc"', result.procedure_migrations[1].sql)
        self.assertIn("procedure creation failed", result.procedure_migrations[1].error)

    def test_migrates_result_returning_procedure_as_function(self):
        source = ResultMemorySource()
        target = view_procedure_target()

        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            SelectAll(),
        ).execute()

        self.assertEqual(len(target.created_sql(ObjectKind.FUNCTION)), 1)
        self.assertIn('CREATE FUNCTION "app"."result_proc"', target.created_sql(ObjectKind.FUNCTION)[0])
        self.assertIn('RETURNS TABLE ("value" INTEGER)', target.created_sql(ObjectKind.FUNCTION)[0])
        self.assertEqual(len(target.created_sql(ObjectKind.PROCEDURE)), 1)
        self.assertIn('CREATE PROCEDURE "app"."no_result_proc"', target.created_sql(ObjectKind.PROCEDURE)[0])
        self.assertEqual(
            {item.name: item.target_kind for item in result.procedure_migrations},
            {"result_proc": ObjectKind.FUNCTION, "no_result_proc": ObjectKind.PROCEDURE},
        )

    def test_procedure_with_output_and_result_becomes_function_with_cursor(self):
        source = ResultMemorySource()
        source.definitions[ObjectKind.PROCEDURE]["result_proc"] = (
            "CREATE PROCEDURE dbo.result_proc @value INT OUTPUT AS BEGIN "
            "SELECT @value AS value; END"
        )
        described = []
        source.get_result_columns = lambda kind, name: described.append((kind, name))
        target = view_procedure_target()

        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            SelectProcedures(),
        ).execute()

        outcome = next(item for item in result.procedure_migrations if item.name == "result_proc")
        self.assertIs(outcome.status, MigrationStatus.CREATED)
        self.assertIs(outcome.target_kind, ObjectKind.FUNCTION)
        self.assertIn((ObjectKind.FUNCTION, "result_proc", ("INTEGER",)), target.existence_checks)
        self.assertEqual(described, [])
        self.assertIn(
            'CREATE FUNCTION "app"."result_proc"(INOUT "value" INTEGER, OUT "resultado" REFCURSOR)',
            target.created_sql(ObjectKind.FUNCTION)[0],
        )
        self.assertFalse(any('"result_proc"' in sql for sql in target.created_sql(ObjectKind.PROCEDURE)))

    def test_hides_procedure_whose_signature_is_held_by_routine_of_other_kind(self):
        # Function and Procedure share pg_proc: a Procedure left by an earlier
        # conversion holds the signature of the Function it now becomes.
        source = ResultMemorySource()
        source.definitions[ObjectKind.PROCEDURE]["broken_proc"] = "CREATE PROCEDURE dbo.broken_proc AS"
        source.list_objects = lambda kind: (
            ("result_proc", "no_result_proc", "broken_proc") if kind is ObjectKind.PROCEDURE else ()
        )
        target = view_procedure_target()
        target.add_routine(ObjectKind.PROCEDURE, "result_proc", ("INTEGER",))
        selector = SelectAll()

        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            selector,
        ).execute()

        # An unreadable definition stays listed, so its failure is reported.
        self.assertEqual(
            selector.calls[-1], (ObjectKind.PROCEDURE, ("no_result_proc", "broken_proc"), 1)
        )
        outcomes = {item.name: item.status for item in result.procedure_migrations}
        self.assertEqual(
            outcomes,
            {"no_result_proc": MigrationStatus.CREATED, "broken_proc": MigrationStatus.FAILED},
        )

    def test_all_existing_objects_are_reported_without_selection(self):
        source = ResultMemorySource()
        target = view_procedure_target()
        target.add_routine(ObjectKind.PROCEDURE, "result_proc", ("INTEGER",))
        target.add_routine(ObjectKind.PROCEDURE, "no_result_proc", ())
        selector = SelectAll()

        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            selector,
        ).execute((ObjectKind.PROCEDURE,))

        self.assertEqual(selector.calls, [(ObjectKind.PROCEDURE, (), 2)])
        self.assertEqual(result.procedure_migrations, ())

    def test_skips_when_routine_of_other_kind_appears_after_the_listing(self):
        # Created between the listing and the migration: still not replaced.
        source = ResultMemorySource()
        target = view_procedure_target()
        selector = SelectAll()
        select = selector.select

        def select_then_create_elsewhere(*args):
            chosen = select(*args)
            target.add_routine(ObjectKind.PROCEDURE, "result_proc", ("INTEGER",))
            target.add_routine(ObjectKind.FUNCTION, "no_result_proc", ())
            return chosen

        selector.select = select_then_create_elsewhere

        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            selector,
        ).execute((ObjectKind.PROCEDURE,))

        outcomes = {item.name: item for item in result.procedure_migrations}
        # The existing routine is reported with its own kind.
        self.assertIs(outcomes["result_proc"].status, MigrationStatus.SKIPPED)
        self.assertIs(outcomes["result_proc"].target_kind, ObjectKind.PROCEDURE)
        self.assertIs(outcomes["no_result_proc"].status, MigrationStatus.SKIPPED)
        self.assertIs(outcomes["no_result_proc"].target_kind, ObjectKind.FUNCTION)
        self.assertEqual(target.created_sql(ObjectKind.FUNCTION), [])
        self.assertEqual(target.created_sql(ObjectKind.PROCEDURE), [])

    def test_rejects_definition_of_another_object_kind(self):
        source = MemorySource()
        source.definitions[ObjectKind.VIEW]["good_view"] = (
            "CREATE FUNCTION dbo.good_view() RETURNS INT AS BEGIN RETURN 1; END"
        )
        target = view_procedure_target()

        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(source, target),
            SelectAll(),
        ).execute()

        outcome = next(item for item in result.view_migrations if item.name == "good_view")
        self.assertIs(outcome.status, MigrationStatus.FAILED)
        self.assertIn("não é uma View T-SQL", outcome.error)
        self.assertEqual(target.created_sql(ObjectKind.VIEW), [])
        self.assertEqual(target.created_sql(ObjectKind.FUNCTION), [])

    def test_cli_reports_source_procedure_created_as_postgres_function(self):
        output = StringIO()

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=MemoryConnector(ResultMemorySource(), view_procedure_target()),
            selector=SelectProcedures(),
            output=output,
            error_output=StringIO(),
            input_fn=end_of_input,
        )

        self.assertEqual(exit_code, 0)
        self.assertIn("✔ result_proc     criada como Function", output.getvalue())

    def test_cli_reports_view_and_procedure_failures_and_continues(self):
        source = MemorySource()
        target = view_procedure_target()
        output = StringIO()
        error_output = StringIO()

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=MemoryConnector(source, target),
            selector=SelectAll(),
            output=output,
            error_output=error_output,
            input_fn=end_of_input,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("Falhas (4)", output.getvalue())
        self.assertIn("✘ View unsupported_view\n    JOIN sem tipo explícito", output.getvalue())
        self.assertIn("✘ View db_error_view\n    view creation failed", output.getvalue())
        self.assertIn('      CREATE VIEW "app"."db_error_view"', output.getvalue())
        self.assertIn("✘ Procedure unsupported_proc\n    Comando ainda não é suportado", output.getvalue())
        self.assertIn("✘ Procedure db_error_proc\n    procedure creation failed", output.getvalue())
        self.assertIn('      CREATE PROCEDURE "app"."db_error_proc"', output.getvalue())
        self.assertIn("✔ good_view         criada", output.getvalue())
        self.assertNotIn("already_view", output.getvalue())
        self.assertIn("✔ good_proc         criada", output.getvalue())
        self.assertIn("✔ overloaded_proc   criada", output.getvalue())
        self.assertIn("Total: 3 criadas · 0 já existiam · 4 falhas", output.getvalue())
        self.assertEqual(error_output.getvalue(), "")
        self.assertEqual(len(target.created_sql(ObjectKind.VIEW)), 1)
        self.assertEqual(len(target.created_sql(ObjectKind.PROCEDURE)), 2)


def end_of_input(_prompt):
    """The operator ends the session after the first run (Ctrl+D)."""
    raise EOFError


if __name__ == "__main__":
    unittest.main()
