"""References from one definition to other database objects (its Dependências)."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from enum import Enum

from . import ast
from .converter import is_builtin_function


class DependencyKind(Enum):
    RELATION = "relation"  # table or View
    FUNCTION = "function"
    PROCEDURE = "procedure"


@dataclasses.dataclass(frozen=True)
class Dependency:
    """An object referenced by a definition, named as in the SQL Server source.

    ``schema`` is None when the reference is unqualified (the source schema);
    ``database`` is set only for references qualified by a database or server.
    """

    kind: DependencyKind
    name: str
    schema: str | None = None
    database: str | None = None


# Fields holding the name of another object, by node type.
_OBJECT_NAME_FIELDS: dict[type, tuple[str, DependencyKind]] = {
    ast.TableReference: ("name", DependencyKind.RELATION),
    ast.Insert: ("table", DependencyKind.RELATION),
    ast.Update: ("table", DependencyKind.RELATION),
    ast.Delete: ("table", DependencyKind.RELATION),
    ast.DropTable: ("table", DependencyKind.RELATION),
    ast.ScopeIdentity: ("table", DependencyKind.RELATION),
    ast.FunctionCall: ("name", DependencyKind.FUNCTION),
    ast.Execute: ("procedure", DependencyKind.PROCEDURE),
}

_Visit = Callable[[DependencyKind, ast.Identifier], ast.Identifier]


def dependencies(definition: ast.Definition) -> tuple[Dependency, ...]:
    """Distinct objects the definition references, in source order.

    Temporary tables, CTEs, built-in functions and the definition itself are
    not Dependências.
    """
    found: dict[Dependency, None] = {}
    cte_names = _cte_names(definition)
    own_name = definition.name.parts

    def collect(kind: DependencyKind, identifier: ast.Identifier) -> ast.Identifier:
        parts = identifier.parts
        if parts[0].startswith("#"):
            return identifier
        if len(parts) == 1 and parts[0].casefold() in cte_names:
            return identifier
        if kind is DependencyKind.FUNCTION and is_builtin_function(identifier):
            return identifier
        if _same_object(parts, own_name):
            return identifier  # recursion
        found[
            Dependency(
                kind,
                parts[-1],
                parts[-2] if len(parts) >= 2 else None,
                ".".join(parts[:-2]) if len(parts) > 2 else None,
            )
        ] = None
        return identifier

    _visit_object_names(definition, collect)
    return tuple(found)


def without_database(definition: ast.Definition, database: str) -> ast.Definition:
    """The definition with ``database.schema.object`` names reduced to
    ``schema.object`` when ``database`` is the source database."""

    def strip(_kind: DependencyKind, identifier: ast.Identifier) -> ast.Identifier:
        if len(identifier.parts) == 3 and identifier.parts[0].casefold() == database.casefold():
            return ast.Identifier(identifier.parts[1:], identifier.position)
        return identifier

    return _visit_object_names(definition, strip)


def _same_object(parts: tuple[str, ...], other: tuple[str, ...]) -> bool:
    if parts[-1].casefold() != other[-1].casefold():
        return False
    return len(parts) == 1 or len(other) == 1 or parts[-2].casefold() == other[-2].casefold()


def _cte_names(definition: ast.Definition) -> set[str]:
    names: set[str] = set()

    def walk(node: object) -> None:
        if isinstance(node, tuple):
            for item in node:
                walk(item)
        elif dataclasses.is_dataclass(node):
            if isinstance(node, ast.CommonTableExpression):
                names.add(node.name.parts[-1].casefold())
            for field in dataclasses.fields(node):
                walk(getattr(node, field.name))

    walk(definition)
    return names


def _visit_object_names(node, visit: _Visit):
    """Rebuild ``node`` with every object name passed through ``visit``."""
    if isinstance(node, tuple):
        items = tuple(_visit_object_names(item, visit) for item in node)
        return node if all(new is old for new, old in zip(items, node)) else items
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    name_field = _OBJECT_NAME_FIELDS.get(type(node))
    changes = {}
    for field in dataclasses.fields(node):
        value = getattr(node, field.name)
        if name_field is not None and field.name == name_field[0]:
            new_value = visit(name_field[1], value)
        else:
            new_value = _visit_object_names(value, visit)
        if new_value is not value:
            changes[field.name] = new_value
    return dataclasses.replace(node, **changes) if changes else node
