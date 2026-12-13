"""An in-memory TargetCatalog, the second adapter of the destination seam."""

import re

from pg_transpile.migration_run import DependencyKind, ObjectKind

_CREATED = re.compile(r'CREATE (FUNCTION|VIEW|PROCEDURE) "([^"]+)"\."([^"]+)"')


class MemoryTarget:
    """A PostgreSQL destination schema held in memory.

    Relations are kept by (schema, name), routines by (schema, name) with the
    signature when known. A created object is registered from its CREATE, with
    an unknown signature: it satisfies Dependências and name lookups only.
    ``failures`` maps a text to the error raised by a CREATE containing it.
    """

    def __init__(self, schema="app", tables=(), failures=None, validation_error=None):
        self.schema = schema
        self.relations = {(table_schema, name): "table" for table_schema, name in tables}
        self.routines: dict[tuple[str, str], list[tuple[ObjectKind, tuple[str, ...] | None]]] = {}
        self.failures = dict(failures or {})
        self.validation_error = validation_error
        self.validated = False
        self.created: list[tuple[ObjectKind, str, str]] = []  # (kind, name, sql)
        self.existence_checks: list[tuple[ObjectKind, str, tuple[str, ...] | None]] = []
        self.dependency_checks: list[tuple[str, str, str]] = []

    def add_view(self, name, schema=None):
        self.relations[schema or self.schema, name] = "view"

    def add_routine(self, kind, name, argument_types=None, schema=None):
        self.routines.setdefault((schema or self.schema, name), []).append((kind, argument_types))

    def created_sql(self, kind):
        return [sql for created_kind, _name, sql in self.created if created_kind is kind]

    @property
    def created_names(self):
        return [name for _kind, name, _sql in self.created]

    def validate(self):
        self.validated = True
        if self.validation_error:
            raise self.validation_error

    def existing_kind(self, kind, name, argument_types=None):
        self.existence_checks.append((kind, name, argument_types))
        if kind is ObjectKind.VIEW:
            return kind if self.relations.get((self.schema, name)) == "view" else None
        for routine_kind, signature in self.routines.get((self.schema, name), ()):
            if argument_types is None:
                if routine_kind is kind:
                    return kind
            elif signature == tuple(argument_types):
                return routine_kind  # Function and Procedure share the signature
        return None

    def dependency_exists(self, kind, schema, name):
        self.dependency_checks.append((kind.value, schema, name))
        if kind is DependencyKind.RELATION:
            return (schema, name) in self.relations
        routine_kind = ObjectKind.PROCEDURE if kind is DependencyKind.PROCEDURE else ObjectKind.FUNCTION
        return any(found is routine_kind for found, _ in self.routines.get((schema, name), ()))

    def create(self, sql):
        for text, error in self.failures.items():
            if text in sql:
                raise error
        created = _CREATED.search(sql)
        if created is None:
            raise ValueError(f"MemoryTarget não reconhece o CREATE: {sql[:60]!r}")
        kind_text, schema, name = created.groups()
        kind = ObjectKind[kind_text]
        if kind is ObjectKind.VIEW:
            self.add_view(name, schema)
        else:
            self.add_routine(kind, name, None, schema)
        self.created.append((kind, name, sql))
