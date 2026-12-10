"""Concrete database adapters for the source catalog and target database."""

from contextlib import contextmanager
from typing import Iterator

from .credentials import MigrationCredentials, SourceCredentials, TargetCredentials
from .errors import MigrationError
from .migration_run import ObjectKind


class SqlServerCatalog:
    _FUNCTION_TYPES = ("AF", "FN", "FS", "FT", "IF", "TF")
    _PROCEDURE_TYPES = ("P", "PC", "X")

    def __init__(self, connection, credentials: SourceCredentials) -> None:
        self._connection = connection
        self._schema = credentials.schema

    def validate(self) -> None:
        cursor = self._connection.cursor()
        try:
            cursor.execute("SELECT CONVERT(int, SERVERPROPERTY('ProductMajorVersion'))")
            version_row = cursor.fetchone()
            if not version_row or int(version_row[0]) != 16:
                version = version_row[0] if version_row else "desconhecida"
                raise MigrationError(f"A origem deve ser SQL Server 2022; versão encontrada: {version}.")

            cursor.execute("SELECT SCHEMA_ID(?)", (self._schema,))
            if cursor.fetchone()[0] is None:
                raise MigrationError(f"O schema de origem '{self._schema}' não existe ou não está visível.")
        except MigrationError:
            raise
        except Exception:
            raise MigrationError("Não foi possível validar a origem SQL Server.") from None
        finally:
            cursor.close()

    def list_objects(self, kind: ObjectKind) -> tuple[str, ...]:
        if kind is ObjectKind.FUNCTION:
            object_types = self._FUNCTION_TYPES
        elif kind is ObjectKind.VIEW:
            object_types = ("V",)
        elif kind is ObjectKind.PROCEDURE:
            object_types = self._PROCEDURE_TYPES
        else:
            raise ValueError(f"Tipo de objeto não suportado: {kind!r}")

        placeholders = ", ".join("?" for _ in object_types)
        query = (
            "SELECT obj.name "
            "FROM sys.objects AS obj "
            "JOIN sys.schemas AS source_schema ON source_schema.schema_id = obj.schema_id "
            "WHERE source_schema.name = ? "
            f"AND obj.type IN ({placeholders}) "
            "AND obj.is_ms_shipped = 0 "
            "ORDER BY obj.name"
        )
        parameters = (self._schema, *object_types)
        cursor = self._connection.cursor()
        try:
            cursor.execute(query, parameters)
            return tuple(row[0] for row in cursor.fetchall())
        except Exception:
            raise MigrationError(
                f"Não foi possível listar {kind.value.lower()}s no SQL Server de origem."
            ) from None
        finally:
            cursor.close()

    def close(self) -> None:
        self._connection.close()


class PostgresTarget:
    def __init__(self, connection, credentials: TargetCredentials) -> None:
        self._connection = connection
        self._schema = credentials.schema

    def validate(self) -> None:
        cursor = self._connection.cursor()
        try:
            cursor.execute("SHOW server_version_num")
            version_row = cursor.fetchone()
            version = int(version_row[0]) if version_row else 0
            major_version = version // 10000
            if major_version not in {17, 18}:
                found = f"PostgreSQL {major_version}" if version else "versão desconhecida"
                raise MigrationError(f"O destino deve ser PostgreSQL 17 ou 18; encontrado: {found}.")

            cursor.execute(
                "SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname = %s",
                (self._schema,),
            )
            if cursor.fetchone() is None:
                raise MigrationError(f"O schema de destino '{self._schema}' não existe.")
            cursor.execute(
                "SELECT has_schema_privilege(current_user, %s, 'USAGE'), "
                "has_schema_privilege(current_user, %s, 'CREATE')",
                (self._schema, self._schema),
            )
            usage_privilege, create_privilege = cursor.fetchone()
            if not usage_privilege or not create_privilege:
                raise MigrationError(
                    f"O usuário do PostgreSQL precisa de USAGE e CREATE no schema '{self._schema}'."
                )
        except MigrationError:
            raise
        except Exception:
            raise MigrationError("Não foi possível validar o destino PostgreSQL.") from None
        finally:
            cursor.close()

    def close(self) -> None:
        self._connection.close()


class DatabaseConnector:
    """Open both configured databases and close them as one managed operation."""

    @contextmanager
    def connect(
        self, credentials: MigrationCredentials
    ) -> Iterator[tuple[SqlServerCatalog, PostgresTarget]]:
        source_connection = _connect_sql_server(credentials.source)
        target_connection = None
        try:
            target_connection = _connect_postgres(credentials.target)
            yield (
                SqlServerCatalog(source_connection, credentials.source),
                PostgresTarget(target_connection, credentials.target),
            )
        finally:
            try:
                if target_connection is not None:
                    target_connection.close()
            finally:
                source_connection.close()


def _connect_sql_server(credentials: SourceCredentials):
    try:
        from mssql_python import connect
    except ImportError:
        raise MigrationError(
            "O driver mssql-python não está instalado. Instale as dependências do projeto."
        ) from None
    try:
        return connect(
            server=credentials.server,
            database=credentials.database,
            uid=credentials.user,
            pwd=credentials.password,
            encrypt="yes",
            trust_server_certificate="yes",
        )
    except Exception as e:
        raise MigrationError(f"Não foi possível conectar ao SQL Server de origem. {e}") from None


def _connect_postgres(credentials: TargetCredentials):
    try:
        import psycopg2
    except ImportError:
        raise MigrationError(
            "O driver psycopg2-binary não está instalado. Instale as dependências do projeto."
        ) from None
    try:
        return psycopg2.connect(
            host=credentials.host,
            port=credentials.port,
            dbname=credentials.database,
            user=credentials.user,
            password=credentials.password,
        )
    except Exception as e:
        raise MigrationError(f"Não foi possível conectar ao PostgreSQL de destino. {e}") from None
