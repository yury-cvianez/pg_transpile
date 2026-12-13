import json
import re
import tempfile
import unittest
from contextlib import contextmanager
from io import StringIO
from pathlib import Path

from pg_transpile.cli import main
from pg_transpile.migration_run import MigrationRun, MigrationStatus, ObjectKind

_CREATED_NAME = re.compile(r'CREATE (FUNCTION|VIEW|PROCEDURE) "([^"]+)"\."([^"]+)"')


class MemorySource:
    def __init__(self, definitions):
        self.definitions = definitions

    def validate(self):
        pass

    def list_objects(self, kind):
        return tuple(self.definitions.get(kind, {}))

    def get_function_definition(self, name):
        return self.definitions[ObjectKind.FUNCTION][name]

    def get_view_definition(self, name):
        return self.definitions[ObjectKind.VIEW][name]

    def get_procedure_definition(self, name):
        return self.definitions[ObjectKind.PROCEDURE][name]

    def get_result_columns(self, _kind, _name):
        return None


class MemoryTarget:
    """PostgreSQL destination holding pre-existing tables and created objects."""

    def __init__(self, tables=(("app", "Item"),)):
        self.relations = set(tables)
        self.routines = set()
        self.created = []
        self.dependency_checks = []

    def validate(self):
        pass

    def function_exists(self, _name, _argument_types=None):
        return False

    def view_exists(self, _name):
        return False

    def procedure_exists(self, _name, _argument_types):
        return False

    def dependency_exists(self, kind, schema, name):
        self.dependency_checks.append((kind.value, schema, name))
        if kind.value == "relation":
            return (schema, name) in self.relations
        return (kind.value, schema, name) in self.routines

    def _create(self, sql):
        kind, schema, name = _CREATED_NAME.search(sql).groups()
        self.created.append(name)
        if kind == "VIEW":
            self.relations.add((schema, name))
        else:
            self.routines.add((kind.lower(), schema, name))

    create_function = create_view = create_procedure = _create


class MemoryConnector:
    def __init__(self, source, target):
        self.source = source
        self.target = target

    @contextmanager
    def connect(self, _credentials):
        yield self.source, self.target


class SelectAll:
    def select(self, _kind, names, existing_count=0):
        return names


def view(name, body):
    return f"CREATE VIEW dbo.{name} AS {body}"


def procedure(name, body):
    return f"CREATE PROCEDURE dbo.{name} AS BEGIN {body} END"


class DependencyMigrationTests(unittest.TestCase):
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

    def migrate(self, definitions, target=None):
        target = MemoryTarget() if target is None else target
        result = MigrationRun(
            self.credentials_path,
            MemoryConnector(MemorySource(definitions), target),
            SelectAll(),
        ).execute()
        outcomes = {
            item.name: item
            for item in (
                *result.function_migrations,
                *result.view_migrations,
                *result.procedure_migrations,
            )
        }
        return outcomes, target

    def test_creates_selected_dependencies_first_across_kinds(self):
        outcomes, target = self.migrate(
            {
                ObjectKind.FUNCTION: {
                    "Total": (
                        "CREATE FUNCTION dbo.Total(@id INT) RETURNS INT AS BEGIN "
                        "DECLARE @n INT; SELECT @n = id FROM dbo.ActiveItems WHERE id = @id; "
                        "RETURN @n; END"
                    ),
                },
                ObjectKind.VIEW: {
                    "ActiveItems": view("ActiveItems", "SELECT id FROM dbo.BaseItems"),
                    "BaseItems": view("BaseItems", "SELECT id FROM dbo.Item"),
                },
                ObjectKind.PROCEDURE: {
                    "Refresh": procedure("Refresh", "EXEC dbo.Purge;"),
                    "Purge": procedure("Purge", "DELETE FROM dbo.Item WHERE id = dbo.Total(1);"),
                },
            }
        )

        self.assertEqual(
            {name: outcome.status for name, outcome in outcomes.items()},
            dict.fromkeys(
                ("Total", "ActiveItems", "BaseItems", "Refresh", "Purge"), MigrationStatus.CREATED
            ),
        )
        self.assertEqual(target.created, ["BaseItems", "ActiveItems", "Total", "Purge", "Refresh"])


    def test_blocked_object_is_retried_once_and_reports_pending_dependency(self):
        outcomes, target = self.migrate(
            {
                ObjectKind.VIEW: {
                    "Orphan": view("Orphan", "SELECT id FROM dbo.Missing"),
                    "OnOrphan": view("OnOrphan", "SELECT id FROM dbo.Orphan"),
                    "Broken": view("Broken", "SELECT id FROM dbo.Item JOIN dbo.Item AS i ON 1 = 1"),
                    "OnBroken": view("OnBroken", "SELECT id FROM dbo.Broken"),
                    "Independent": view("Independent", "SELECT id FROM dbo.Item"),
                },
            }
        )

        self.assertEqual(target.created, ["Independent"])
        self.assertEqual(outcomes["Independent"].status, MigrationStatus.CREATED)
        for name, pending in (
            ("Orphan", '"app"."Missing" (tabela ou View)'),
            ("OnOrphan", '"app"."Orphan" (tabela ou View)'),
            ("OnBroken", '"app"."Broken" (tabela ou View)'),
        ):
            with self.subTest(name=name):
                self.assertIs(outcomes[name].status, MigrationStatus.FAILED)
                self.assertIn(f"Dependências pendentes no destino após nova tentativa: {pending}", outcomes[name].error)
                self.assertIsNone(outcomes[name].sql)
        self.assertIn("JOIN sem tipo explícito", outcomes["Broken"].error)
        # One check before creating and one retry, in dependency order.
        self.assertEqual(
            [check for check in target.dependency_checks if check[2] in {"Missing", "Orphan", "Broken"}],
            [
                ("relation", "app", "Missing"),
                ("relation", "app", "Orphan"),
                ("relation", "app", "Broken"),
                ("relation", "app", "Missing"),
                ("relation", "app", "Orphan"),
                ("relation", "app", "Broken"),
            ],
        )


    def test_maps_source_database_and_schema_and_flags_other_databases(self):
        outcomes, target = self.migrate(
            {
                ObjectKind.VIEW: {
                    "SameDatabase": view("SameDatabase", "SELECT id FROM source_db.dbo.Item"),
                    "OtherSchema": view("OtherSchema", "SELECT id FROM sales.Orders"),
                    "OtherDatabase": view("OtherDatabase", "SELECT id FROM legacy_db.dbo.Item"),
                },
                ObjectKind.PROCEDURE: {
                    "RemoteCall": procedure("RemoteCall", "EXEC legacy_db.dbo.Archive;"),
                },
            },
            MemoryTarget(tables=(("app", "Item"), ("sales", "Orders"))),
        )

        self.assertEqual(target.created, ["SameDatabase", "OtherSchema"])
        self.assertIn(("relation", "app", "Item"), target.dependency_checks)
        self.assertIn(("relation", "sales", "Orders"), target.dependency_checks)
        for name, reference in (
            ("OtherDatabase", "legacy_db.dbo.Item"),
            ("RemoteCall", "legacy_db.dbo.Archive"),
        ):
            with self.subTest(name=name):
                self.assertIs(outcomes[name].status, MigrationStatus.FAILED)
                self.assertIn(
                    f"Dependência em outro banco SQL Server não é resolvida na primeira versão: {reference}",
                    outcomes[name].error,
                )
        self.assertFalse(any(check[2] == "Archive" for check in target.dependency_checks))

    def test_cycle_between_selected_objects_fails_with_pending_dependencies(self):
        outcomes, target = self.migrate(
            {
                ObjectKind.PROCEDURE: {
                    "Ping": procedure("Ping", "EXEC dbo.Pong;"),
                    "Pong": procedure("Pong", "EXEC dbo.Ping;"),
                },
            }
        )

        self.assertEqual(target.created, [])
        self.assertIn('"app"."Pong" (Procedure)', outcomes["Ping"].error)
        self.assertIn('"app"."Ping" (Procedure)', outcomes["Pong"].error)

    def test_cli_reports_pending_dependency_and_nonzero_status(self):
        output = StringIO()

        exit_code = main(
            ["--credentials", str(self.credentials_path)],
            connector=MemoryConnector(
                MemorySource({ObjectKind.VIEW: {"Orphan": view("Orphan", "SELECT id FROM dbo.Missing")}}),
                MemoryTarget(),
            ),
            selector=SelectAll(),
            output=output,
            error_output=StringIO(),
            input_fn=end_of_input,
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("✘ Orphan  falhou", output.getvalue())
        self.assertIn(
            "  ✘ View Orphan\n"
            "    Dependências pendentes no destino após nova tentativa: "
            '"app"."Missing" (tabela ou View)',
            output.getvalue(),
        )
        self.assertIn("Total: 0 criadas · 0 já existiam · 1 falha", output.getvalue())


def end_of_input(_prompt):
    """The operator ends the session after the first run (Ctrl+D)."""
    raise EOFError


if __name__ == "__main__":
    unittest.main()
