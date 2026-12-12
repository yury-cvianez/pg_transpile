"""Concrete database adapters for the source catalog and target database."""

from contextlib import contextmanager
from typing import Iterator

from .credentials import MigrationCredentials, SourceCredentials, TargetCredentials
from .errors import MigrationError
from .transpiler import DependencyKind, ObjectKind

# How long a source query waits for a lock before failing (SET LOCK_TIMEOUT).
# SQL Server's default waits forever, so an uncommitted DDL in another session
# (an editor in manual-commit mode) would hang the catalog reads silently.
SOURCE_LOCK_TIMEOUT_MS = 30_000
_SQL_SERVER_LOCK_TIMEOUT_ERROR = 1222


def _is_lock_timeout(error: Exception) -> bool:
    return getattr(error, "native_error", None) == _SQL_SERVER_LOCK_TIMEOUT_ERROR


def _locked_catalog_error() -> MigrationError:
    seconds = SOURCE_LOCK_TIMEOUT_MS // 1000
    return MigrationError(
        "O catálogo do SQL Server de origem está bloqueado por uma transação aberta em outra "
        f"sessão (espera de {seconds} s esgotada), por exemplo um CREATE/ALTER sem COMMIT em um "
        "editor SQL. Faça COMMIT ou ROLLBACK nessa sessão e tente novamente."
    )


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
        except Exception as error:
            if _is_lock_timeout(error):
                raise _locked_catalog_error() from None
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
        except Exception as error:
            if _is_lock_timeout(error):
                raise _locked_catalog_error() from None
            raise MigrationError(
                f"Não foi possível listar {kind.value.lower()}s no SQL Server de origem."
            ) from None
        finally:
            cursor.close()

    def get_function_definition(self, name: str) -> str | None:
        return self._get_definition(name, ObjectKind.FUNCTION, self._FUNCTION_TYPES)

    def get_view_definition(self, name: str) -> str | None:
        return self._get_definition(name, ObjectKind.VIEW, ("V",))

    def get_procedure_definition(self, name: str) -> str | None:
        return self._get_definition(name, ObjectKind.PROCEDURE, self._PROCEDURE_TYPES)

    _RESULT_SET_SELECT = "SELECT column_ordinal, name, system_type_name, error_type, error_number "
    _PROCEDURE_RESULT_QUERY = (
        _RESULT_SET_SELECT
        + "FROM sys.dm_exec_describe_first_result_set_for_object("
        "OBJECT_ID(QUOTENAME(?) + N'.' + QUOTENAME(?)), 0) "
        "ORDER BY column_ordinal"
    )
    # A table Function is described by compiling (never running) a call with
    # NULL for each parameter: SELECT * FROM schema.name(NULL, ...).
    _FUNCTION_RESULT_QUERY = (
        _RESULT_SET_SELECT
        + "FROM sys.dm_exec_describe_first_result_set("
        "N'SELECT * FROM ' + QUOTENAME(?) + N'.' + QUOTENAME(?) + N'(' + ISNULL(("
        "SELECT STRING_AGG(CAST(N'NULL' AS nvarchar(max)), N', ') FROM sys.parameters "
        "WHERE object_id = OBJECT_ID(QUOTENAME(?) + N'.' + QUOTENAME(?)) AND parameter_id > 0"
        "), N'') + N')', NULL, 0) "
        "ORDER BY column_ordinal"
    )

    def get_result_columns(
        self, kind: ObjectKind, name: str
    ) -> tuple[tuple[str, str], ...] | None:
        """Name and SQL Server type of each result column of a table Function
        or a Procedure's first result set; None when the catalog cannot say."""
        if kind is ObjectKind.FUNCTION:
            query = self._FUNCTION_RESULT_QUERY
            parameters = (self._schema, name, self._schema, name)
        elif kind is ObjectKind.PROCEDURE:
            query = self._PROCEDURE_RESULT_QUERY
            parameters = (self._schema, name)
        else:
            raise ValueError(f"Tipo de objeto sem colunas de resultado: {kind!r}")
        cursor = self._connection.cursor()
        try:
            cursor.execute(query, parameters)
            rows = cursor.fetchall()
            if not rows or any(row[3] is not None or row[4] is not None for row in rows):
                return None
            if any(row[2] is None for row in rows):
                return None
            return tuple(
                (row[1] or f"column_{row[0]}", row[2])
                for row in rows
            )
        except Exception as error:
            if _is_lock_timeout(error):
                raise _locked_catalog_error() from None
            # Static SQL Server metadata is unavailable for some valid procedures,
            # especially those that create local temporary tables. The converter
            # can still infer a result type from a parsed temporary-table definition.
            return None
        finally:
            cursor.close()

    def _get_definition(
        self, name: str, kind: ObjectKind, object_types: tuple[str, ...]
    ) -> str | None:
        placeholders = ", ".join("?" for _ in object_types)
        query = (
            "SELECT module.definition "
            "FROM sys.sql_modules AS module "
            "JOIN sys.objects AS obj ON obj.object_id = module.object_id "
            "JOIN sys.schemas AS source_schema ON source_schema.schema_id = obj.schema_id "
            "WHERE source_schema.name = ? AND obj.name = ? "
            f"AND obj.type IN ({placeholders})"
        )
        parameters = (self._schema, name, *object_types)
        cursor = self._connection.cursor()
        try:
            cursor.execute(query, parameters)
            row = cursor.fetchone()
            return row[0] if row else None
        except Exception as error:
            if _is_lock_timeout(error):
                raise _locked_catalog_error() from None
            raise MigrationError(
                f"Não foi possível ler a definição da {kind.value} '{name}' no SQL Server."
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

    def function_exists(
        self, name: str, argument_types: tuple[str, ...] | None = None
    ) -> bool:
        if argument_types is not None:
            cursor = self._connection.cursor()
            try:
                cursor.execute(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM pg_catalog.pg_proc AS proc "
                    "JOIN pg_catalog.pg_namespace AS target_schema "
                    "ON target_schema.oid = proc.pronamespace "
                    "WHERE target_schema.nspname = %s AND proc.proname = %s "
                    "AND proc.prokind = 'f' AND proc.pronargs = %s "
                    "AND proc.proargtypes::text = pg_catalog.array_to_string(ARRAY("
                    "SELECT pg_catalog.to_regtype(argument_type.type_name)::oid "
                    "FROM unnest(%s::text[]) WITH ORDINALITY "
                    "AS argument_type(type_name, ordinal) ORDER BY argument_type.ordinal), ' '))",
                    (self._schema, name, len(argument_types), list(argument_types)),
                )
                row = cursor.fetchone()
                return bool(row and row[0])
            finally:
                cursor.close()
        return self._object_exists(
            "SELECT EXISTS ("
            "SELECT 1 FROM pg_catalog.pg_proc AS proc "
            "JOIN pg_catalog.pg_namespace AS target_schema "
            "ON target_schema.oid = proc.pronamespace "
            "WHERE target_schema.nspname = %s AND proc.proname = %s "
            "AND proc.prokind = 'f')",
            name,
        )

    def view_exists(self, name: str) -> bool:
        return self._object_exists(
            "SELECT EXISTS ("
            "SELECT 1 FROM pg_catalog.pg_class AS relation "
            "JOIN pg_catalog.pg_namespace AS target_schema "
            "ON target_schema.oid = relation.relnamespace "
            "WHERE target_schema.nspname = %s AND relation.relname = %s "
            "AND relation.relkind = 'v')",
            name,
        )

    def procedure_exists(self, name: str, argument_types: tuple[str, ...]) -> bool:
        cursor = self._connection.cursor()
        try:
            cursor.execute(
                "SELECT EXISTS ("
                "SELECT 1 FROM pg_catalog.pg_proc AS proc "
                "JOIN pg_catalog.pg_namespace AS target_schema "
                "ON target_schema.oid = proc.pronamespace "
                "WHERE target_schema.nspname = %s AND proc.proname = %s "
                "AND proc.prokind = 'p' AND proc.pronargs = %s "
                "AND proc.proargtypes::text = pg_catalog.array_to_string(ARRAY("
                "SELECT pg_catalog.to_regtype(argument_type.type_name)::oid "
                "FROM unnest(%s::text[]) WITH ORDINALITY "
                "AS argument_type(type_name, ordinal) ORDER BY argument_type.ordinal), ' '))",
                (self._schema, name, len(argument_types), list(argument_types)),
            )
            row = cursor.fetchone()
            return bool(row and row[0])
        finally:
            cursor.close()

    _DEPENDENCY_QUERIES = {
        DependencyKind.RELATION: (
            "SELECT EXISTS ("
            "SELECT 1 FROM pg_catalog.pg_class AS relation "
            "JOIN pg_catalog.pg_namespace AS target_schema "
            "ON target_schema.oid = relation.relnamespace "
            "WHERE target_schema.nspname = %s AND relation.relname = %s "
            "AND relation.relkind IN ('r', 'p', 'v', 'm', 'f'))"
        ),
        DependencyKind.FUNCTION: (
            "SELECT EXISTS ("
            "SELECT 1 FROM pg_catalog.pg_proc AS proc "
            "JOIN pg_catalog.pg_namespace AS target_schema "
            "ON target_schema.oid = proc.pronamespace "
            "WHERE target_schema.nspname = %s AND proc.proname = %s "
            "AND proc.prokind = 'f')"
        ),
        DependencyKind.PROCEDURE: (
            "SELECT EXISTS ("
            "SELECT 1 FROM pg_catalog.pg_proc AS proc "
            "JOIN pg_catalog.pg_namespace AS target_schema "
            "ON target_schema.oid = proc.pronamespace "
            "WHERE target_schema.nspname = %s AND proc.proname = %s "
            "AND proc.prokind = 'p')"
        ),
    }

    def dependency_exists(self, kind: DependencyKind, schema: str, name: str) -> bool:
        cursor = self._connection.cursor()
        try:
            cursor.execute(self._DEPENDENCY_QUERIES[kind], (schema, name))
            row = cursor.fetchone()
            return bool(row and row[0])
        finally:
            cursor.close()

    def _object_exists(self, query: str, name: str) -> bool:
        cursor = self._connection.cursor()
        try:
            cursor.execute(query, (self._schema, name))
            row = cursor.fetchone()
            return bool(row and row[0])
        finally:
            cursor.close()

    def create_function(self, sql: str) -> None:
        self._create_object(sql)

    def create_view(self, sql: str) -> None:
        self._create_object(sql)

    def create_procedure(self, sql: str) -> None:
        self._create_object(sql)

    def _create_object(self, sql: str) -> None:
        cursor = self._connection.cursor()
        try:
            cursor.execute(sql)
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise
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
        connection = connect(
            server=credentials.server,
            database=credentials.database,
            uid=credentials.user,
            pwd=credentials.password,
            encrypt="yes",
            trust_server_certificate="yes",
        )
    except Exception as e:
        raise MigrationError(f"Não foi possível conectar ao SQL Server de origem. {e}") from None
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(f"SET LOCK_TIMEOUT {SOURCE_LOCK_TIMEOUT_MS}")
        finally:
            cursor.close()
    except Exception as e:
        connection.close()
        raise MigrationError(f"Não foi possível configurar a sessão do SQL Server de origem. {e}") from None
    return connection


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
