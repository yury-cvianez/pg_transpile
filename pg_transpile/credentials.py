"""Loading and validation of the migration credential file."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

from .errors import MigrationError


class CredentialError(MigrationError):
    """A credential file is missing or contains invalid connection settings."""


@dataclass(frozen=True)
class SourceCredentials:
    server: str
    database: str
    schema: str
    user: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class TargetCredentials:
    host: str
    port: int
    database: str
    schema: str
    user: str
    password: str = field(repr=False)


@dataclass(frozen=True)
class MigrationCredentials:
    source: SourceCredentials
    target: TargetCredentials


def load_credentials(path: str | Path) -> MigrationCredentials:
    """Read a JSON credentials file without exposing secret values in errors."""
    try:
        content = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise CredentialError(f"Não foi possível ler o arquivo de credenciais: {path}") from error

    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        raise CredentialError(
            f"O arquivo de credenciais não contém JSON válido (linha {error.lineno}, coluna {error.colno})."
        ) from None

    if not isinstance(data, dict):
        raise CredentialError("A raiz do arquivo de credenciais deve ser um objeto JSON.")

    source_data = _section(data, "source")
    target_data = _section(data, "target")
    source = SourceCredentials(
        server=_required_string(source_data, "source", "server"),
        database=_required_string(source_data, "source", "database"),
        schema=_required_string(source_data, "source", "schema"),
        user=_required_string(source_data, "source", "user"),
        password=_required_string(source_data, "source", "password"),
    )
    target_port = target_data.get("port", 5432)
    if isinstance(target_port, bool) or not isinstance(target_port, int) or target_port < 1 or target_port > 65535:
        raise CredentialError("target.port deve ser um número entre 1 e 65535.")
    target = TargetCredentials(
        host=_required_string(target_data, "target", "host"),
        port=target_port,
        database=_required_string(target_data, "target", "database"),
        schema=_required_string(target_data, "target", "schema"),
        user=_required_string(target_data, "target", "user"),
        password=_required_string(target_data, "target", "password"),
    )
    return MigrationCredentials(source=source, target=target)


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name)
    if not isinstance(value, dict):
        raise CredentialError(f"A seção '{name}' do arquivo de credenciais deve ser um objeto JSON.")
    return value


def _required_string(data: dict[str, Any], section: str, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CredentialError(
            f"O campo '{section}.{key}' do arquivo de credenciais é obrigatório e deve ser texto."
        )
    return value
