import json
import tempfile
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from io import StringIO
from unittest import mock

from pg_transpile.cli import main
from pg_transpile.console import InputTimeout, TimedInput
from pg_transpile.credentials import CredentialError
from pg_transpile.errors import MigrationError
from pg_transpile.migration_run import MigrationRun, ObjectKind, MigrationSelection
from pg_transpile.selection import ConsoleSelector


class FakeSource:
    def __init__(self, objects=None, validation_error=None):
        self.objects = objects or {}
        self.validation_error = validation_error
        self.validated = False
        self.listed_kinds = []
        self.read_names = []
        self.definitions = {
            name: f"CREATE FUNCTION dbo.{name}() RETURNS INT AS BEGIN RETURN 1; END"
            for names in self.objects.values()
            for name in names
        }

    def validate(self):
        self.validated = True
        if self.validation_error:
            raise self.validation_error

    def list_objects(self, kind):
        self.listed_kinds.append(kind)
        return self.objects.get(kind, ())

    def get_function_definition(self, name):
        self.read_names.append(name)
        return self.definitions.get(name)

    def get_view_definition(self, name):
        return f"CREATE VIEW dbo.{name} AS SELECT 1 AS value"

    def get_procedure_definition(self, name):
        return f"CREATE PROCEDURE dbo.{name} AS BEGIN END"


class FakeTarget:
    def __init__(self, validation_error=None):
        self.validation_error = validation_error
        self.validated = False
        self.created_functions = []

    def validate(self):
        self.validated = True
        if self.validation_error:
            raise self.validation_error

    def function_exists(self, _name, _argument_types=None):
        return False

    def view_exists(self, _name):
        return False

    def procedure_exists(self, _name, _argument_types):
        return False

    def create_function(self, sql):
        self.created_functions.append(sql)

    def create_view(self, _sql):
        pass

    def create_procedure(self, _sql):
        pass


class FakeConnector:
    def __init__(self, source, target):
        self.source = source
        self.target = target
        self.config = None
        self.closed = False

    @contextmanager
    def connect(self, config):
        self.config = config
        try:
            yield self.source, self.target
        finally:
            self.closed = True


class FakeSelector:
    def __init__(self, selections):
        self.selections = selections
        self.calls = []

    def select(self, kind, names, existing_count=0):
        self.calls.append((kind, tuple(names)))
        return self.selections.get(kind, ())


class MigrationRunTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.credentials_path = Path(self.directory.name) / "credentials.json"
        self.credentials_path.write_text(
            json.dumps(
                {
                    "source": {
                        "server": "sql.example.test",
                        "database": "source_db",
                        "schema": "app",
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

    def test_connects_validates_and_selects_in_function_view_procedure_order(self):
        source = FakeSource(
            {
                ObjectKind.FUNCTION: ("calculate_total", "format_code"),
                ObjectKind.VIEW: ("active_orders",),
                ObjectKind.PROCEDURE: ("refresh_orders",),
            }
        )
        target = FakeTarget()
        connector = FakeConnector(source, target)
        selector = FakeSelector(
            {
                ObjectKind.FUNCTION: ("calculate_total",),
                ObjectKind.VIEW: ("active_orders",),
                ObjectKind.PROCEDURE: (),
            }
        )

        result = MigrationRun(self.credentials_path, connector, selector).execute()

        self.assertTrue(source.validated)
        self.assertTrue(target.validated)
        self.assertEqual(
            source.listed_kinds,
            [ObjectKind.FUNCTION, ObjectKind.VIEW, ObjectKind.PROCEDURE],
        )
        self.assertEqual(
            selector.calls,
            [
                (ObjectKind.FUNCTION, ("calculate_total", "format_code")),
                (ObjectKind.VIEW, ("active_orders",)),
                (ObjectKind.PROCEDURE, ("refresh_orders",)),
            ],
        )
        self.assertEqual(
            result.selection,
            MigrationSelection(
                functions=("calculate_total",),
                views=("active_orders",),
                procedures=(),
            ),
        )
        self.assertEqual(connector.config.source.database, "source_db")
        self.assertEqual(connector.config.target.database, "target_db")
        self.assertTrue(connector.closed)

    def test_invalid_destination_configuration_fails_before_connecting(self):
        data = json.loads(self.credentials_path.read_text(encoding="utf-8"))
        del data["target"]["schema"]
        self.credentials_path.write_text(json.dumps(data), encoding="utf-8")
        connector = FakeConnector(FakeSource(), FakeTarget())
        selector = FakeSelector({})

        with self.assertRaisesRegex(CredentialError, "target.schema"):
            MigrationRun(self.credentials_path, connector, selector).execute()

        self.assertIsNone(connector.config)
        self.assertEqual(selector.calls, [])

    def test_destination_validation_failure_stops_before_object_selection(self):
        source = FakeSource({ObjectKind.FUNCTION: ("calculate_total",)})
        target = FakeTarget(RuntimeError("destination schema is missing"))
        connector = FakeConnector(source, target)
        selector = FakeSelector({})

        with self.assertRaisesRegex(RuntimeError, "destination schema is missing"):
            MigrationRun(self.credentials_path, connector, selector).execute()

        self.assertEqual(source.listed_kinds, [])
        self.assertEqual(selector.calls, [])
        self.assertTrue(connector.closed)

    def test_console_selection_supports_all_specific_and_none_through_migration_run(self):
        source = FakeSource(
            {
                ObjectKind.FUNCTION: ("calculate_total", "format_code"),
                ObjectKind.VIEW: ("active_orders", "archived_orders"),
                ObjectKind.PROCEDURE: ("refresh_orders",),
            }
        )
        connector = FakeConnector(source, FakeTarget())
        responses = iter(("*", "", "2", "", ""))
        output = StringIO()
        selector = ConsoleSelector(lambda _prompt: next(responses), output)

        result = MigrationRun(self.credentials_path, connector, selector).execute()

        self.assertEqual(result.selection.functions, ("calculate_total", "format_code"))
        self.assertEqual(result.selection.views, ("archived_orders",))
        self.assertEqual(result.selection.procedures, ())
        self.assertLess(output.getvalue().index("Functions disponíveis"), output.getvalue().index("Views disponíveis"))
        self.assertLess(output.getvalue().index("Views disponíveis"), output.getvalue().index("Procedures disponíveis"))

    def test_console_selection_accepts_ranges_and_reprompts_on_invalid_input(self):
        names = ("a", "b", "c", "d", "e")
        for responses, expected in (
            (("2-4", ""), ("b", "c", "d")),
            (("3-4, 1", ""), ("a", "c", "d")),
            (("1,1-2", ""), ("a", "b")),
            (("*", ""), names),
            (("*", "-2-4", ""), ("a", "e")),
        ):
            with self.subTest(responses=responses):
                iterator = iter(responses)
                output = StringIO()
                selected = ConsoleSelector(lambda _prompt: next(iterator), output).select(
                    ObjectKind.VIEW, names
                )
                self.assertEqual(selected, expected)
                self.assertIn(f"→ {len(expected)} selecionadas", output.getvalue())

    def test_connection_setup_failure_is_reported_before_object_selection(self):
        class FailingConnector:
            def connect(self, _credentials):
                raise MigrationError("Não foi possível conectar ao PostgreSQL de destino.")

        selector = FakeSelector({})
        output = StringIO()
        error_output = StringIO()

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=FailingConnector(),
            selector=selector,
            output=output,
            error_output=error_output,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("Não foi possível conectar ao PostgreSQL", error_output.getvalue())
        self.assertEqual(selector.calls, [])

    def test_cli_reports_successful_selection(self):
        source = FakeSource(
            {
                ObjectKind.FUNCTION: ("calculate_total",),
                ObjectKind.VIEW: (),
                ObjectKind.PROCEDURE: ("refresh_orders",),
            }
        )
        connector = FakeConnector(source, FakeTarget())
        selector = FakeSelector(
            {ObjectKind.FUNCTION: ("calculate_total",), ObjectKind.PROCEDURE: ()}
        )
        output = StringIO()
        error_output = StringIO()

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=connector,
            selector=selector,
            output=output,
            error_output=error_output,
            input_fn=scripted_input("sair"),
        )

        self.assertEqual(exit_code, 0)
        self.assertIn("  Functions   calculate_total", output.getvalue())
        self.assertIn("  Views       nenhuma", output.getvalue())
        self.assertIn("  Procedures  nenhuma", output.getvalue())
        self.assertIn("✔ calculate_total  criada", output.getvalue())
        self.assertIn("Total: 1 criada · 0 já existiam · 0 falhas", output.getvalue())
        self.assertEqual(error_output.getvalue(), "")


class InteractiveSessionTests(unittest.TestCase):
    """After a migration the session waits for the next kind to migrate."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.credentials_path = Path(self.directory.name) / "credentials.json"
        self.credentials_path.write_text(
            json.dumps(
                {
                    "source": {"server": "s", "database": "d", "schema": "dbo", "user": "u", "password": "p"},
                    "target": {"host": "h", "port": 5432, "database": "d", "schema": "public", "user": "u", "password": "p"},
                }
            )
        )
        self.source = FakeSource(
            {
                ObjectKind.FUNCTION: ("f1", "f2"),
                ObjectKind.VIEW: ("v1",),
                ObjectKind.PROCEDURE: ("p1",),
            }
        )
        self.selector = FakeSelector({ObjectKind.FUNCTION: ("f1",)})
        self.output = StringIO()
        self.error_output = StringIO()

    def run_session(self, *responses):
        return main(
            ["--credentials", str(self.credentials_path)],
            connector=FakeConnector(self.source, FakeTarget()),
            selector=self.selector,
            output=self.output,
            error_output=self.error_output,
            input_fn=scripted_input(*responses),
        )

    def test_typing_a_kind_selects_and_migrates_only_that_kind_again(self):
        self.selector.selections = {ObjectKind.FUNCTION: ("f1",)}
        exit_code = self.run_session("function", "sair")

        self.assertEqual(exit_code, 0)
        self.assertEqual(
            [kind for kind, _ in self.selector.calls],
            [ObjectKind.FUNCTION, ObjectKind.VIEW, ObjectKind.PROCEDURE, ObjectKind.FUNCTION],
        )
        self.assertEqual(self.output.getvalue().count("Total: 1 criada"), 2)
        self.assertIn("Sessão encerrada.", self.output.getvalue())

    def test_kind_commands_ignore_case_and_accept_plurals(self):
        self.run_session("VIEWS", "Procedure", "sair")

        self.assertEqual(
            [kind for kind, _ in self.selector.calls][3:], [ObjectKind.VIEW, ObjectKind.PROCEDURE]
        )

    def test_unknown_or_empty_command_asks_again(self):
        self.run_session("", "tabela", "sair")

        self.assertEqual(len(self.selector.calls), 3)
        self.assertIn("Comando inválido", self.output.getvalue())

    def test_end_of_input_ends_the_session(self):
        self.assertEqual(self.run_session(), 0)
        self.assertIn("Sessão encerrada.", self.output.getvalue())

    def test_twenty_minutes_without_input_ends_the_session(self):
        def idle(_prompt):
            raise InputTimeout

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=FakeConnector(self.source, FakeTarget()),
            selector=self.selector,
            output=self.output,
            error_output=self.error_output,
            input_fn=idle,
        )

        self.assertEqual(exit_code, 0)
        self.assertIn("Sem interação há 20 minutos; sessão encerrada.", self.output.getvalue())

    def test_timeout_during_selection_ends_the_session(self):
        class IdleSelector:
            def select(self, _kind, _names, existing_count=0):
                raise InputTimeout

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=FakeConnector(self.source, FakeTarget()),
            selector=IdleSelector(),
            output=self.output,
            error_output=self.error_output,
            input_fn=scripted_input(),
        )

        self.assertEqual(exit_code, 0)
        self.assertIn("Sem interação há 20 minutos; sessão encerrada.", self.output.getvalue())

    def test_exit_code_reports_a_failure_in_any_round(self):
        self.source.definitions["f2"] = "CREATE FUNCTION dbo.f2( AS"
        self.selector.selections = {ObjectKind.FUNCTION: ("f2",)}

        exit_code = self.run_session("view", "sair")

        self.assertEqual(exit_code, 1)


class TimedInputTests(unittest.TestCase):
    def test_reads_the_line_once_one_is_ready(self):
        output = StringIO()
        prompts = []
        read = TimedInput(
            5,
            read_line=lambda prompt: prompts.append(prompt) or "view",
            wait_for_line=lambda timeout: timeout == 5,
            output=output,
        )

        self.assertEqual(read("> "), "view")
        self.assertEqual(output.getvalue(), "> ")
        self.assertEqual(prompts, [""])

    def test_raises_timeout_when_no_line_arrives(self):
        def unexpected_read(_prompt):
            raise AssertionError("must not read after a timeout")

        read = TimedInput(5, read_line=unexpected_read, wait_for_line=lambda _t: False, output=StringIO())
        with self.assertRaises(InputTimeout):
            read("> ")

    def test_off_a_terminal_reads_without_limit(self):
        with mock.patch.object(sys, "stdin", StringIO("x\n")):
            read = TimedInput(5, read_line=lambda prompt: prompt + "ok")
        self.assertEqual(read("> "), "> ok")


def scripted_input(*responses):
    """input() that answers with ``responses`` and then reaches end of input."""
    iterator = iter(responses)

    def read(_prompt):
        try:
            return next(iterator)
        except StopIteration:
            raise EOFError from None

    return read


if __name__ == "__main__":
    unittest.main()
