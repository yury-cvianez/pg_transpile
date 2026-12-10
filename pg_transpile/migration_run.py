"""The operator-facing workflow for connecting and selecting source objects."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import ContextManager, Protocol, Sequence

from .credentials import MigrationCredentials, load_credentials
from .errors import MigrationError


class ObjectKind(Enum):
    FUNCTION = "Function"
    VIEW = "View"
    PROCEDURE = "Procedure"


@dataclass(frozen=True)
class MigrationSelection:
    functions: tuple[str, ...]
    views: tuple[str, ...]
    procedures: tuple[str, ...]


class SourceCatalog(Protocol):
    def validate(self) -> None: ...

    def list_objects(self, kind: ObjectKind) -> Sequence[str]: ...


class TargetCatalog(Protocol):
    def validate(self) -> None: ...


class DatabaseConnector(Protocol):
    def connect(
        self, credentials: MigrationCredentials
    ) -> ContextManager[tuple[SourceCatalog, TargetCatalog]]: ...


class ObjectSelector(Protocol):
    def select(self, kind: ObjectKind, names: Sequence[str]) -> Sequence[str]: ...


class MigrationRun:
    """Connect to both databases, validate their scope, and collect selections."""

    def __init__(
        self,
        credentials_path: str | Path,
        connector: DatabaseConnector,
        selector: ObjectSelector,
    ) -> None:
        self._credentials_path = credentials_path
        self._connector = connector
        self._selector = selector

    def execute(self) -> MigrationSelection:
        credentials = load_credentials(self._credentials_path)
        with self._connector.connect(credentials) as (source, target):
            source.validate()
            target.validate()
            selected: dict[ObjectKind, tuple[str, ...]] = {}
            for kind in (ObjectKind.FUNCTION, ObjectKind.VIEW, ObjectKind.PROCEDURE):
                names = tuple(source.list_objects(kind))
                choices = tuple(self._selector.select(kind, names)) if names else ()
                _validate_selection(kind, names, choices)
                selected[kind] = choices

        return MigrationSelection(
            functions=selected[ObjectKind.FUNCTION],
            views=selected[ObjectKind.VIEW],
            procedures=selected[ObjectKind.PROCEDURE],
        )


def _validate_selection(
    kind: ObjectKind, available: tuple[str, ...], selected: tuple[str, ...]
) -> None:
    if len(selected) != len(set(selected)):
        raise MigrationError(f"A seleção de {kind.value} contém nomes duplicados.")
    unknown = tuple(name for name in selected if name not in available)
    if unknown:
        raise MigrationError(
            f"A seleção de {kind.value} contém objetos não listados: {', '.join(unknown)}."
        )
