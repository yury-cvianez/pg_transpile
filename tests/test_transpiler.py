import unittest

from pg_transpile.transpiler import TranspileError, read_source_object, transpile_sql


class TranspilerTests(unittest.TestCase):
    def test_converts_scalar_function_with_return_expression(self):
        source = """CREATE FUNCTION dbo.AddOne(@value INT)
RETURNS INT
AS
BEGIN
    RETURN @value + 1;
END"""

        self.assertEqual(
            transpile_sql(source),
            '''CREATE FUNCTION "dbo"."AddOne"("value" INTEGER)
RETURNS INTEGER
LANGUAGE SQL
AS $function$
SELECT "value" + 1
$function$;''',
        )

    def test_converts_function_with_local_variable_and_conditional_return(self):
        source = """CREATE FUNCTION pgtranspile_test.ClassificarIdade
(
    @Idade INT
)
RETURNS VARCHAR(20)
AS
BEGIN
    DECLARE @Classificacao VARCHAR(20);

    IF @Idade < 0
        SET @Classificacao = 'Idade inválida';
    ELSE IF @Idade <= 12
        SET @Classificacao = 'Criança';
    ELSE IF @Idade <= 17
        SET @Classificacao = 'Adolescente';
    ELSE IF @Idade <= 59
        SET @Classificacao = 'Adulto';
    ELSE
        SET @Classificacao = 'Idoso';

    RETURN @Classificacao;
END;"""

        converted = transpile_sql(source)

        self.assertIn('LANGUAGE plpgsql', converted)
        self.assertIn('DECLARE\n    "Classificacao" VARCHAR(20);', converted)
        self.assertIn('IF "ClassificarIdade"."Idade" < 0 THEN', converted)
        self.assertIn('ELSIF "ClassificarIdade"."Idade" <= 12 THEN', converted)
        self.assertIn('<<__locals>>\nDECLARE', converted)
        self.assertIn('"__locals"."Classificacao" := \'Idade inválida\';', converted)
        self.assertIn('RETURN "__locals"."Classificacao";', converted)
        self.assertNotIn('"ClassificarIdade"."Classificacao"', converted)

    def test_converts_function_with_multiple_statements_and_nested_blocks(self):
        source = """CREATE FUNCTION dbo.Adjust(@value INT)
RETURNS INT
AS
BEGIN
    DECLARE @result INT;
    IF @value > 0
    BEGIN
        SET @result = @value;
        IF @result IS NOT NULL
        BEGIN
            SET @result = @result + 1;
            SET @result = @result * 2;
        END
    END
    ELSE
    BEGIN
        SET @result = 0;
    END
    RETURN @result;
END;"""

        self.assertEqual(
            transpile_sql(source),
            '''CREATE FUNCTION "dbo"."Adjust"("value" INTEGER)
RETURNS INTEGER
LANGUAGE plpgsql
AS $function$
#variable_conflict use_column
<<__locals>>
DECLARE
    "result" INTEGER;
BEGIN
    IF "Adjust"."value" > 0 THEN
        "__locals"."result" := "Adjust"."value";
        IF "__locals"."result" IS NOT NULL THEN
            "__locals"."result" := "__locals"."result" + 1;
            "__locals"."result" := "__locals"."result" * 2;
        END IF;
    ELSE
        "__locals"."result" := 0;
    END IF;
    RETURN "__locals"."result";
END;
$function$;''',
        )

    def test_hoists_function_variable_declared_inside_conditional_block(self):
        source = """CREATE FUNCTION dbo.ValueOrZero(@value INT)
RETURNS INT
AS
BEGIN
    IF @value > 0
    BEGIN
        DECLARE @result INT;
        SET @result = @value;
    END
    ELSE
    BEGIN
        SET @result = 0;
    END
    RETURN @result;
END;"""

        converted = transpile_sql(source)

        self.assertIn('DECLARE\n    "result" INTEGER;\nBEGIN', converted)
        self.assertIn('IF "ValueOrZero"."value" > 0 THEN\n        "__locals"."result" := "ValueOrZero"."value";', converted)
        self.assertNotIn("DECLARE", converted[converted.index("BEGIN"):])

    def test_function_local_variable_uses_labeled_block_qualifier(self):
        source = """CREATE FUNCTION dbo.CalcularDesconto
(
    @Preco NUMERIC(10, 2),
    @PercentualDesconto NUMERIC(5, 2)
)
RETURNS NUMERIC(10, 2)
AS
BEGIN
    DECLARE @PrecoFinal NUMERIC(10, 2);
    SET @PrecoFinal = @Preco - @Preco * @PercentualDesconto / 100;
    RETURN @PrecoFinal;
END;"""

        converted = transpile_sql(source)

        self.assertIn('<<__locals>>\nDECLARE', converted)
        self.assertIn('"__locals"."PrecoFinal" := "CalcularDesconto"."Preco"', converted)
        self.assertIn('RETURN "__locals"."PrecoFinal";', converted)
        self.assertNotIn('"CalcularDesconto"."PrecoFinal"', converted)

    def test_converts_function_that_returns_from_each_conditional_branch(self):
        source = "CREATE FUNCTION dbo.Sign(@value INT) RETURNS INT AS BEGIN IF @value < 0 BEGIN RETURN -1; END ELSE BEGIN RETURN 1; END END"

        converted = transpile_sql(source)

        self.assertIn('IF "Sign"."value" < 0 THEN\n        RETURN -1;', converted)
        self.assertIn('ELSE\n        RETURN 1;\n    END IF;', converted)

    def test_converts_procedure_with_variables_conditionals_and_dml(self):
        source = """CREATE PROCEDURE dbo.UpdateCustomer @id INT, @name VARCHAR(40)
AS
BEGIN
    DECLARE @audit_name VARCHAR(40), @row_count INT;
    IF @id IS NULL
    BEGIN
        DELETE FROM dbo.Customer WHERE id = @id;
    END
    ELSE
    BEGIN
        INSERT INTO dbo.CustomerAudit (customer_id, customer_name) VALUES (@id, CASE WHEN @name IS NULL THEN 'unknown' ELSE @name END);
        UPDATE dbo.Customer SET name = @name WHERE id = @id;
    END
END;"""

        self.assertEqual(
            transpile_sql(source, source_schema="dbo", target_schema="app"),
            '''CREATE PROCEDURE "app"."UpdateCustomer"("id" INTEGER, "name" VARCHAR(40))
LANGUAGE plpgsql
AS $procedure$
#variable_conflict use_column
<<__locals>>
DECLARE
    "audit_name" VARCHAR(40);
    "row_count" INTEGER;
BEGIN
    IF "UpdateCustomer"."id" IS NULL THEN
        DELETE FROM "app"."Customer" WHERE "id" = "UpdateCustomer"."id";
    ELSE
        INSERT INTO "app"."CustomerAudit" ("customer_id", "customer_name") VALUES ("UpdateCustomer"."id", CASE WHEN "UpdateCustomer"."name" IS NULL THEN 'unknown' ELSE "UpdateCustomer"."name" END);
        UPDATE "app"."Customer" SET "name" = "UpdateCustomer"."name" WHERE "id" = "UpdateCustomer"."id";
    END IF;
END;
$procedure$;''',
        )

    def test_converts_procedure_with_temp_table_insert_select_and_result_cursor(self):
        source = """CREATE PROCEDURE dbo.RelatorioVendasClientes
(
    @DataInicial DATE,
    @DataFinal DATE
)
AS
BEGIN
    SET NOCOUNT ON;
    IF @DataInicial > @DataFinal
    BEGIN
        THROW 50001, 'Data inicial maior que a data final.', 1;
    END;
    CREATE TABLE #Relatorio
    (
        IdCliente INT,
        Nome VARCHAR(100),
        Cidade VARCHAR(100),
        QuantidadeVendas INT,
        TotalVendido DECIMAL(10,2)
    );
    INSERT INTO #Relatorio
    (
        IdCliente,
        Nome,
        Cidade,
        QuantidadeVendas,
        TotalVendido
    )
    SELECT
        C.IdCliente,
        C.Nome,
        C.Cidade,
        COUNT(V.IdVenda),
        SUM(V.Valor)
    FROM Clientes C
    INNER JOIN Vendas V ON C.IdCliente = V.IdCliente
    WHERE V.DataVenda BETWEEN @DataInicial AND @DataFinal
      AND V.Status = 'Concluída'
    GROUP BY C.IdCliente, C.Nome, C.Cidade;
    SELECT
        ROW_NUMBER() OVER (ORDER BY TotalVendido DESC) AS Ranking,
        IdCliente,
        Nome,
        Cidade,
        QuantidadeVendas,
        TotalVendido
    FROM #Relatorio
    ORDER BY TotalVendido DESC;
    DROP TABLE #Relatorio;
END;
GO"""

        converted = transpile_sql(source)

        self.assertIn('CREATE FUNCTION "dbo"."RelatorioVendasClientes"', converted)
        self.assertIn('RETURNS TABLE ("Ranking" BIGINT, "IdCliente" INTEGER', converted)
        self.assertIn("RAISE SQLSTATE '50001'", converted)
        self.assertIn('CREATE TEMP TABLE "Relatorio"', converted)
        self.assertIn('INSERT INTO "Relatorio" ("IdCliente", "Nome", "Cidade", "QuantidadeVendas", "TotalVendido")', converted)
        self.assertIn('RETURN QUERY\n    SELECT CAST(row_number()', converted)
        self.assertIn('ORDER BY "TotalVendido" DESC', converted)
        self.assertNotIn("NOCOUNT", converted)
        self.assertNotIn("REFCURSOR", converted)

    def test_converts_result_returning_procedure_to_table_function_by_default(self):
        source = """CREATE PROCEDURE dbo.ReadValue @value INT AS
BEGIN
    SELECT @value AS value;
END"""

        converted = transpile_sql(source)

        self.assertIn('CREATE FUNCTION "dbo"."ReadValue"("__source_value" INTEGER)', converted)
        self.assertIn('RETURNS TABLE ("value" INTEGER)', converted)
        self.assertIn(
            'RETURN QUERY\n    SELECT CAST("ReadValue"."__source_value" AS INTEGER) AS "value";',
            converted,
        )
        self.assertNotIn("REFCURSOR", converted)

    def test_converts_inline_table_function_with_cte_to_sql_table_function(self):
        source = """CREATE FUNCTION dbo.Ativos(@minimo INT = 0)
RETURNS TABLE
AS
RETURN
(
    WITH c AS (SELECT id, valor FROM dbo.T)
    SELECT id, valor FROM c WHERE valor >= @minimo
);"""

        converted = transpile_sql(
            source, result_columns=(("id", "int"), ("valor", "decimal(18,2)"))
        )

        self.assertIn('CREATE FUNCTION "dbo"."Ativos"("minimo" INTEGER DEFAULT 0)\n', converted)
        self.assertIn('RETURNS TABLE ("id" INTEGER, "valor" NUMERIC(18, 2))\nLANGUAGE SQL\n', converted)
        self.assertIn(
            'WITH "c" AS (\nSELECT "id", "valor"\nFROM "dbo"."T"\n)\n'
            'SELECT CAST("id" AS INTEGER) AS "id", CAST("valor" AS NUMERIC(18, 2)) AS "valor"\n'
            'FROM "c"\nWHERE "valor" >= "Ativos"."minimo"\n$function$;',
            converted,
        )

    def test_inline_table_function_renames_parameter_named_like_a_result_column(self):
        source = (
            "CREATE FUNCTION dbo.PorStatus(@Status VARCHAR(10)) RETURNS TABLE AS "
            "RETURN SELECT Status FROM dbo.T WHERE Status = @Status"
        )

        converted = transpile_sql(source, result_columns=(("Status", "varchar(10)"),))

        self.assertIn('CREATE FUNCTION "dbo"."PorStatus"("__source_Status" VARCHAR(10))', converted)
        self.assertIn('WHERE "Status" = "PorStatus"."__source_Status"', converted)

    def test_inline_table_function_needs_sql_server_result_metadata(self):
        source = "CREATE FUNCTION dbo.F() RETURNS TABLE AS RETURN (SELECT 1 AS a)"

        self.assertTrue(read_source_object(source).needs_result_columns)
        with self.assertRaisesRegex(TranspileError, "Metadados SQL Server"):
            transpile_sql(source)
        with self.assertRaisesRegex(TranspileError, "quantidade de colunas"):
            transpile_sql(source, result_columns=(("a", "int"), ("b", "int")))

    def test_rejects_table_function_name_reused_by_table_alias_or_cte(self):
        # "F"."a" would read the table's column a instead of the parameter.
        cases = (
            "SELECT F.b FROM dbo.T AS F WHERE F.b = @a",
            "WITH F AS (SELECT b FROM dbo.T) SELECT b FROM F WHERE b = @a",
            "SELECT b FROM dbo.F WHERE b = @a",
        )
        for query in cases:
            with self.subTest(query=query), self.assertRaisesRegex(
                TranspileError, "nome da Function"
            ):
                transpile_sql(
                    f"CREATE FUNCTION dbo.F(@a INT) RETURNS TABLE AS RETURN ({query})",
                    result_columns=(("b", "int"),),
                )

    def test_rejects_exists_as_select_item(self):
        with self.assertRaisesRegex(TranspileError, "EXISTS só é suportado como condição"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT EXISTS (SELECT 1 FROM dbo.T) AS x")

    def test_rejects_multi_statement_table_function(self):
        source = (
            "CREATE FUNCTION dbo.F() RETURNS @t TABLE (a INT) AS "
            "BEGIN INSERT INTO @t VALUES (1); RETURN; END"
        )

        with self.assertRaisesRegex(TranspileError, "Function de tabela com várias instruções"):
            transpile_sql(source)

    def test_converts_cte_in_procedure_result_query(self):
        source = (
            "CREATE PROCEDURE dbo.ReadItems AS BEGIN "
            "WITH Items AS (SELECT id FROM dbo.Item) "
            "SELECT id FROM Items; END"
        )

        converted = transpile_sql(
            source, result_columns=(("id", "int"),)
        )

        self.assertIn('RETURNS TABLE ("id" INTEGER)', converted)
        self.assertIn(
            'RETURN QUERY\n    WITH "Items" AS (\n'
            '    SELECT "id"\n    FROM "dbo"."Item"\n    )\n'
            '    SELECT CAST("id" AS INTEGER) AS "id"\n    FROM "Items";',
            converted,
        )

    def test_renames_procedure_variables_that_conflict_with_function_columns(self):
        source = (
            "CREATE PROCEDURE dbo.ReadValue @input INT AS BEGIN "
            "DECLARE @value INT; SET @value = @input; "
            "SELECT @value AS value; END"
        )

        converted = transpile_sql(source)

        self.assertIn('DECLARE\n    "__source_value" INTEGER;', converted)
        self.assertIn('"__locals"."__source_value" := "ReadValue"."input";', converted)
        self.assertIn(
            'CAST("__locals"."__source_value" AS INTEGER) AS "value"', converted
        )

    def test_infers_sql_server_count_type_for_temp_table_result(self):
        source = (
            "CREATE PROCEDURE dbo.CountRows AS BEGIN "
            "CREATE TABLE #rows (id INT); "
            "SELECT COUNT(*) AS amount FROM #rows; "
            "DROP TABLE #rows; END"
        )

        converted = transpile_sql(source)

        self.assertIn('RETURNS TABLE ("amount" INTEGER)', converted)
        self.assertIn('CAST(count(*) AS INTEGER) AS "amount"', converted)

    def test_maps_tsql_bit_result_to_smallint_for_boolean_expression(self):
        source = (
            "CREATE PROCEDURE dbo.CheckRange AS BEGIN "
            "CREATE TABLE #values (value INT); "
            "SELECT value BETWEEN 1 AND 2 AS matches FROM #values; "
            "DROP TABLE #values; END"
        )

        converted = transpile_sql(source)

        self.assertIn('RETURNS TABLE ("matches" SMALLINT)', converted)
        self.assertIn(
            'CASE ("value" BETWEEN 1 AND 2) WHEN TRUE THEN 1 WHEN FALSE THEN 0 ELSE NULL END',
            converted,
        )

    def test_maps_tsql_bit_to_numeric_flag_type(self):
        source = "CREATE FUNCTION dbo.IsActive() RETURNS BIT AS BEGIN RETURN 1; END"

        self.assertIn("RETURNS SMALLINT", transpile_sql(source))

    def test_datetime2_becomes_timestamp_keeping_representable_precision(self):
        cases = {"DATETIME2": "TIMESTAMP", "DATETIME2(7)": "TIMESTAMP", "DATETIME2(3)": "TIMESTAMP(3)"}
        for source_type, target_type in cases.items():
            source = f"CREATE FUNCTION dbo.TimeValue() RETURNS {source_type} AS BEGIN RETURN NULL; END"
            with self.subTest(source_type=source_type):
                self.assertIn(f"RETURNS {target_type}\n", transpile_sql(source))

    def test_result_metadata_datetime2_becomes_timestamp(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.p AS BEGIN SELECT SYSDATETIME() AS agora; END",
            result_columns=(("agora", "datetime2(7)"),),
        )

        self.assertIn('RETURNS TABLE ("agora" TIMESTAMP)', converted)

    def test_cast_converts_any_expression(self):
        source = (
            "CREATE FUNCTION dbo.f(@d DATE) RETURNS DATE AS BEGIN "
            "RETURN ISNULL(@d, CAST(GETDATE() AS DATE)); END"
        )

        self.assertIn('SELECT coalesce("d", CAST(now() AS DATE))', transpile_sql(source))

    def test_cast_inside_function_arguments_and_to_datetime2(self):
        source = (
            "CREATE FUNCTION dbo.f(@d DATE) RETURNS INT AS BEGIN "
            "RETURN DATEDIFF(HOUR, CAST(@d AS DATETIME2), SYSDATETIME()); END"
        )

        self.assertIn('date_trunc(\'hour\', CAST(CAST("d" AS TIMESTAMP) AS TIMESTAMP))', transpile_sql(source))

    def test_max_length_types_become_unbounded_types(self):
        converted = transpile_sql(
            "CREATE FUNCTION dbo.f(@t NVARCHAR(MAX), @b VARBINARY(MAX), @c VARBINARY(16)) "
            "RETURNS VARCHAR(MAX) AS BEGIN RETURN CAST(@t AS VARCHAR(MAX)); END"
        )

        self.assertIn('("t" TEXT, "b" BYTEA, "c" BYTEA)\nRETURNS TEXT\n', converted)
        self.assertIn('CAST("t" AS TEXT)', converted)

    def test_rejects_max_length_on_other_types(self):
        with self.assertRaisesRegex(TranspileError, "MAX só é suportado"):
            transpile_sql("CREATE FUNCTION dbo.f(@n DECIMAL(MAX)) RETURNS INT AS BEGIN RETURN 1; END")

    def test_concat_and_trims(self):
        converted = transpile_sql(
            "CREATE FUNCTION dbo.f(@a NVARCHAR(10), @n INT) RETURNS NVARCHAR(30) AS BEGIN "
            "RETURN CONCAT('Pedido ', @n, ': ', LTRIM(RTRIM(@a))); END"
        )

        self.assertIn("""SELECT concat('Pedido ', "n", ': ', ltrim(rtrim("a")))""", converted)

    def test_column_alias_without_as(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT VC.IdCliente ClienteID, VC.Nome [NomeCliente] "
            "FROM dbo.Clientes VC"
        )

        self.assertIn('SELECT "VC"."IdCliente" AS "ClienteID", "VC"."Nome" AS "NomeCliente"', converted)

    def test_window_with_partition(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT "
            "LAG(P.Data) OVER (PARTITION BY P.ClienteID ORDER BY P.Data) AS anterior, "
            "SUM(P.Valor) OVER (PARTITION BY P.ClienteID, P.Status) AS total_cliente, "
            "COUNT(*) OVER () AS total "
            "FROM dbo.Pedidos P"
        )

        self.assertIn(
            'lag("P"."Data") OVER (PARTITION BY "P"."ClienteID" ORDER BY "P"."Data") AS "anterior"',
            converted,
        )
        self.assertIn(
            'sum("P"."Valor") OVER (PARTITION BY "P"."ClienteID", "P"."Status") AS "total_cliente"',
            converted,
        )
        self.assertIn('count(*) OVER () AS "total"', converted)

    def test_rejects_window_frame_and_unknown_partition_alias(self):
        cases = {
            "SUM(P.Valor) OVER (ORDER BY P.Data ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)": "Esperado \\)",
            "SUM(P.Valor) OVER (PARTITION BY X.ClienteID)": "Alias de tabela não declarado: X",
        }
        for item, message in cases.items():
            with self.subTest(item=item), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(f"CREATE VIEW dbo.v AS SELECT {item} AS v FROM dbo.Pedidos P")

    def test_aggregate_with_distinct(self):
        source = (
            "CREATE VIEW dbo.v AS SELECT COUNT(DISTINCT P.ClienteID) AS clientes, "
            "SUM(DISTINCT P.Valor) AS soma FROM dbo.Pedidos P"
        )

        converted = transpile_sql(source)

        self.assertIn('count(DISTINCT "P"."ClienteID") AS "clientes"', converted)
        self.assertIn('sum(DISTINCT "P"."Valor") AS "soma"', converted)

    def test_correlated_scalar_subquery_in_select(self):
        source = (
            "CREATE VIEW dbo.v AS SELECT P.PedidoID, "
            "ISNULL((SELECT SUM(I.Valor) FROM dbo.Itens I WHERE I.PedidoID = P.PedidoID), 0) AS total "
            "FROM dbo.Pedidos P"
        )

        converted = transpile_sql(source)

        self.assertIn(
            'coalesce((SELECT sum("I"."Valor")\nFROM "dbo"."Itens" AS "I"\n'
            'WHERE "I"."PedidoID" = "P"."PedidoID"), 0) AS "total"',
            converted,
        )
        self.assertEqual(
            {dependency.name for dependency in read_source_object(source).dependencies},
            {"Pedidos", "Itens"},
        )

    def test_scalar_subquery_reads_outer_cte_unqualified(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS WITH c AS (SELECT 1 AS a) "
            "SELECT ISNULL((SELECT MAX(c.a) FROM c), 0) AS m FROM dbo.T T",
            source_schema="dbo",
            target_schema="app",
        )

        self.assertIn('coalesce((SELECT max("c"."a")\nFROM "c"), 0) AS "m"', converted)

    def test_correlated_exists_and_not_exists(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT C.Id FROM dbo.Clientes C "
            "WHERE EXISTS (SELECT 1 FROM dbo.Pedidos P WHERE P.ClienteID = C.Id) "
            "AND NOT EXISTS (SELECT * FROM dbo.Bloqueios B WHERE B.ClienteID = C.Id)"
        )

        self.assertIn(
            'WHERE EXISTS (SELECT 1\nFROM "dbo"."Pedidos" AS "P"\nWHERE "P"."ClienteID" = "C"."Id") '
            'AND NOT EXISTS (SELECT *\nFROM "dbo"."Bloqueios" AS "B"\nWHERE "B"."ClienteID" = "C"."Id")',
            converted,
        )
        self.assertEqual(
            {dependency.name for dependency in read_source_object(
                "CREATE VIEW dbo.v AS SELECT 1 AS a WHERE EXISTS (SELECT 1 FROM dbo.Pedidos)"
            ).dependencies},
            {"Pedidos"},
        )

    def test_rejects_exists_with_unknown_alias(self):
        with self.assertRaisesRegex(TranspileError, "Alias de tabela não declarado: X"):
            transpile_sql(
                "CREATE VIEW dbo.v AS SELECT C.Id FROM dbo.Clientes C "
                "WHERE EXISTS (SELECT 1 FROM dbo.Pedidos P WHERE P.ClienteID = X.Id)"
            )

    def test_result_column_from_subquery_infers_from_its_own_temp_table(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.p AS BEGIN "
            "CREATE TABLE #a (x INT); CREATE TABLE #b (x VARCHAR(10)); "
            "SELECT A.x, (SELECT MAX(B.x) FROM #b B) AS maior, (SELECT COUNT(*) FROM #b) AS n FROM #a A; END"
        )

        self.assertIn('RETURNS TABLE ("x" INTEGER, "maior" VARCHAR(10), "n" INTEGER)', converted)

    def test_result_types_resolve_columns_by_table_alias(self):
        tables = "CREATE TABLE #a (y INT); CREATE TABLE #b (y VARCHAR(5), x VARCHAR(5)); "
        cases = {
            # Correlated: A.y is #a's column, not the subquery's #b.y.
            "SELECT (SELECT MAX(A.y) FROM #b B) AS m FROM #a A;": '"m" INTEGER',
            # Joined table inside the subquery.
            "SELECT (SELECT MAX(B.x) FROM #a A INNER JOIN #b B ON B.y = A.y) AS m FROM #a A;": '"m" VARCHAR(5)',
            # Joined table in the outer query.
            "SELECT B.y FROM #a A INNER JOIN #b B ON B.y = A.y;": '"y" VARCHAR(5)',
        }
        for query, column in cases.items():
            with self.subTest(query=query):
                converted = transpile_sql(f"CREATE PROCEDURE dbo.p AS BEGIN {tables}{query} END")
                self.assertIn(f"RETURNS TABLE ({column})", converted)

    def test_result_types_never_guess_permanent_or_ambiguous_columns(self):
        tables = "CREATE TABLE #a (y INT); CREATE TABLE #b (y VARCHAR(5)); "
        for query in (
            "SELECT (SELECT MAX(T.y) FROM dbo.a T) AS m FROM #a A;",  # dbo.a is not #a
            "SELECT y FROM #a A INNER JOIN #b B ON B.y = A.y;",  # unqualified, in both
            "SELECT T.y FROM dbo.T T INNER JOIN #a A ON A.y = T.y;",
        ):
            with self.subTest(query=query), self.assertRaisesRegex(TranspileError, "Metadados SQL Server"):
                transpile_sql(f"CREATE PROCEDURE dbo.p AS BEGIN {tables}{query} END")

    def test_keyword_column_alias_without_as(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT T.a Data, T.b Year FROM dbo.T T"
        )

        self.assertIn('SELECT "T"."a" AS "Data", "T"."b" AS "Year"', converted)

    def test_rejects_scalar_subquery_with_several_columns_or_unknown_alias(self):
        cases = {
            "SELECT (SELECT 1 AS a, 2 AS b) AS x FROM dbo.T T": "Subconsulta escalar deve retornar uma coluna",
            "SELECT (SELECT X.a FROM dbo.U U) AS x FROM dbo.T T": "Alias de tabela não declarado: X",
        }
        for query, message in cases.items():
            with self.subTest(query=query), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(f"CREATE VIEW dbo.v AS {query}")

    def test_rejects_effects_and_self_reads_inside_subqueries(self):
        cases = {
            "DELETE FROM dbo.T; SET @n = (SELECT @@ROWCOUNT);": "@@ROWCOUNT",
            "SELECT @n = (SELECT @n + T.a) FROM dbo.T T;": "lê a própria variável @n",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(f"CREATE PROCEDURE dbo.p @n INT OUTPUT AS BEGIN {body} END")

    def test_rejects_count_distinct_wildcard(self):
        with self.assertRaisesRegex(TranspileError, "DISTINCT exige uma expressão"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT COUNT(DISTINCT *) AS n FROM dbo.T")

    def test_rejects_distinct_outside_aggregates(self):
        with self.assertRaisesRegex(TranspileError, "DISTINCT só é suportado em COUNT, SUM, AVG, MIN e MAX"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT UPPER(DISTINCT P.Nome) AS n FROM dbo.Pedidos P")

    def test_cast_to_bit_maps_non_zero_to_one(self):
        # SQL Server maps any non-zero value to 1 and keeps NULL; a plain cast
        # to SMALLINT would keep the value.
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT CAST(CASE WHEN a > 1 THEN 2 ELSE 0 END AS BIT) AS b, "
            "CAST(NULL AS BIT) AS n FROM dbo.T"
        )

        self.assertIn(
            'CAST(CAST((CASE WHEN "a" > 1 THEN 2 ELSE 0 END) <> 0 AS INTEGER) AS SMALLINT) AS "b"', converted
        )
        self.assertIn('CAST(CAST((NULL) <> 0 AS INTEGER) AS SMALLINT) AS "n"', converted)

    def test_rejects_cast_of_text_literal_to_bit(self):
        # SQL Server reads 'TRUE' and 'FALSE'; PostgreSQL would fail comparing them to 0.
        with self.assertRaisesRegex(TranspileError, "CAST de texto para BIT"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT CAST('TRUE' AS BIT) AS b")

    def test_converts_view_with_basic_select(self):
        source = """CREATE VIEW dbo.ActiveCustomers
AS
SELECT id, name FROM dbo.Customer WHERE active = 1;"""

        self.assertEqual(
            transpile_sql(source),
            '''CREATE VIEW "dbo"."ActiveCustomers" AS
SELECT "id", "name"
FROM "dbo"."Customer"
WHERE "active" = 1;''',
        )

    def test_converts_view_with_common_table_expression(self):
        source = """CREATE VIEW dbo.VW_ResumoPedidos AS
WITH ResumoItens AS (
    SELECT pedido_id, SUM(quantidade) AS total_itens
    FROM dbo.ItensPedido
    GROUP BY pedido_id
)
SELECT R.pedido_id, R.total_itens
FROM ResumoItens AS R;"""

        self.assertEqual(
            transpile_sql(source),
            '''CREATE VIEW "dbo"."VW_ResumoPedidos" AS
WITH "ResumoItens" AS (
SELECT "pedido_id", sum("quantidade") AS "total_itens"
FROM "dbo"."ItensPedido"
GROUP BY "pedido_id"
)
SELECT "R"."pedido_id", "R"."total_itens"
FROM "ResumoItens" AS "R";''',
        )

    def test_converts_view_with_multiple_ctes_and_column_aliases(self):
        source = (
            "CREATE VIEW dbo.v AS WITH FirstCte (item_id) AS "
            "(SELECT id FROM dbo.Item), SecondCte AS "
            "(SELECT item_id FROM FirstCte) "
            "SELECT item_id FROM SecondCte;"
        )

        converted = transpile_sql(source)

        self.assertIn(
            'WITH "FirstCte" ("item_id") AS (\nSELECT "id"\nFROM "dbo"."Item"\n), '
            '"SecondCte" AS (\nSELECT "item_id"\nFROM "FirstCte"\n)',
            converted,
        )
        self.assertTrue(converted.endswith('SELECT "item_id"\nFROM "SecondCte";'))

    def test_converts_between_expression_in_view_and_function(self):
        view = "CREATE VIEW dbo.v AS SELECT id FROM dbo.Item WHERE id BETWEEN 1 AND 3;"
        function = (
            "CREATE FUNCTION dbo.IsSmall(@value INT) RETURNS BIT AS BEGIN "
            "RETURN CASE WHEN @value BETWEEN 1 AND 3 THEN 1 ELSE 0 END; END"
        )

        self.assertEqual(
            transpile_sql(view),
            'CREATE VIEW "dbo"."v" AS\n'
            'SELECT "id"\nFROM "dbo"."Item"\nWHERE "id" BETWEEN 1 AND 3;',
        )
        self.assertIn(
            'CASE WHEN "value" BETWEEN 1 AND 3 THEN 1 ELSE 0 END',
            transpile_sql(function),
        )

    def test_converts_view_with_grouped_aggregates_and_window_function(self):
        source = """CREATE VIEW dbo.VW_ResumoVendasClientes AS
SELECT
    ROW_NUMBER() OVER (ORDER BY SUM(V.Valor) DESC) AS Ranking,
    C.IdCliente,
    C.Nome,
    C.Cidade,
    COUNT(V.IdVenda) AS QuantidadeVendas,
    SUM(V.Valor) AS TotalVendido,
    AVG(V.Valor) AS MediaVenda,
    MAX(V.DataVenda) AS UltimaVenda
FROM Clientes C
INNER JOIN Vendas V ON C.IdCliente = V.IdCliente
WHERE V.Status = 'Concluída'
GROUP BY C.IdCliente, C.Nome, C.Cidade;"""

        self.assertEqual(
            transpile_sql(source),
            '''CREATE VIEW "dbo"."VW_ResumoVendasClientes" AS
SELECT row_number() OVER (ORDER BY sum("V"."Valor") DESC) AS "Ranking", "C"."IdCliente", "C"."Nome", "C"."Cidade", count("V"."IdVenda") AS "QuantidadeVendas", sum("V"."Valor") AS "TotalVendido", avg("V"."Valor") AS "MediaVenda", max("V"."DataVenda") AS "UltimaVenda"
FROM "Clientes" AS "C"
INNER JOIN "Vendas" AS "V" ON "C"."IdCliente" = "V"."IdCliente"
WHERE "V"."Status" = 'Concluída'
GROUP BY "C"."IdCliente", "C"."Nome", "C"."Cidade";''',
        )

    def test_converts_searched_and_simple_case_expressions(self):
        searched = "CREATE VIEW dbo.v AS SELECT CASE WHEN active = 1 THEN 'yes' ELSE 'no' END AS status FROM dbo.Item;"
        simple = "CREATE FUNCTION dbo.f(@code INT) RETURNS VARCHAR(10) AS BEGIN RETURN CASE @code WHEN 1 THEN 'one' ELSE 'other' END; END"

        self.assertEqual(
            transpile_sql(searched),
            '''CREATE VIEW "dbo"."v" AS
SELECT CASE WHEN "active" = 1 THEN 'yes' ELSE 'no' END AS "status"
FROM "dbo"."Item";''',
        )
        self.assertIn("SELECT CASE \"code\" WHEN 1 THEN 'one' ELSE 'other' END", transpile_sql(simple))

    def test_preserves_explicit_precedence_inside_case_results(self):
        source = "CREATE VIEW dbo.v AS SELECT CASE WHEN flag = 1 THEN (a + b) * c ELSE a + b * c END AS result FROM dbo.Item;"

        self.assertEqual(
            transpile_sql(source),
            '''CREATE VIEW "dbo"."v" AS
SELECT CASE WHEN "flag" = 1 THEN ("a" + "b") * "c" ELSE "a" + "b" * "c" END AS "result"
FROM "dbo"."Item";''',
        )

    def test_converts_is_null_predicates_and_expressions(self):
        source = "CREATE VIEW dbo.v AS SELECT id FROM dbo.Item WHERE deleted_at IS NULL OR active IS NOT NULL;"

        self.assertEqual(
            transpile_sql(source),
            '''CREATE VIEW "dbo"."v" AS
SELECT "id"
FROM "dbo"."Item"
WHERE "deleted_at" IS NULL OR "active" IS NOT NULL;''',
        )

    def test_converts_view_with_inner_and_left_joins_and_aliases(self):
        source = """CREATE VIEW dbo.v AS
SELECT c.id, o.total
FROM dbo.Customer AS c
INNER JOIN dbo.OrderHeader o ON o.customer_id = c.id
LEFT OUTER JOIN dbo.Payment AS p ON p.order_id = o.id AND p.voided_at IS NULL
WHERE c.disabled_at IS NULL;"""

        self.assertEqual(
            transpile_sql(source, source_schema="dbo", target_schema="app"),
            '''CREATE VIEW "app"."v" AS
SELECT "c"."id", "o"."total"
FROM "app"."Customer" AS "c"
INNER JOIN "app"."OrderHeader" AS "o" ON "o"."customer_id" = "c"."id"
LEFT JOIN "app"."Payment" AS "p" ON "p"."order_id" = "o"."id" AND "p"."voided_at" IS NULL
WHERE "c"."disabled_at" IS NULL;''',
        )

    def test_converts_schema_qualified_column_references(self):
        source = "CREATE VIEW dbo.v AS SELECT dbo.Customer.id FROM dbo.Customer;"

        self.assertEqual(
            transpile_sql(source, source_schema="dbo", target_schema="app"),
            '''CREATE VIEW "app"."v" AS
SELECT "app"."Customer"."id"
FROM "app"."Customer";''',
        )

    def test_rejects_unknown_or_shadowed_view_table_qualifiers(self):
        with self.assertRaisesRegex(TranspileError, "Alias de tabela não declarado: missing"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT missing.id FROM dbo.Item AS i;")
        with self.assertRaisesRegex(TranspileError, "Alias de tabela não declarado: Item"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT Item.id FROM dbo.Item AS i;")
        with self.assertRaisesRegex(TranspileError, "Alias de tabela não declarado: missing"):
            transpile_sql(
                "CREATE VIEW dbo.v AS SELECT id FROM dbo.Item i "
                "WHERE missing.id BETWEEN 1 AND 2;"
            )

    def test_procedure_returns_table_function_for_mutually_exclusive_queries(self):
        source = (
            "CREATE PROCEDURE dbo.Choose(@value INT) AS BEGIN "
            "IF @value > 0 SELECT 1 AS result; ELSE SELECT 2 AS result; END"
        )

        converted = transpile_sql(source)

        self.assertIn("CREATE FUNCTION", converted)
        self.assertIn('RETURNS TABLE ("result" INTEGER)', converted)
        self.assertEqual(converted.count("RETURN QUERY"), 2)

    def test_rejects_function_dml_and_procedure_value_return(self):
        with self.assertRaisesRegex(TranspileError, "DML em Function não é suportado"):
            transpile_sql("CREATE FUNCTION dbo.f() RETURNS INT AS BEGIN DELETE FROM dbo.Item; RETURN 1; END")
        with self.assertRaisesRegex(TranspileError, "RETURN com valor em Procedure não é suportado"):
            transpile_sql("CREATE PROCEDURE dbo.p AS BEGIN RETURN 1; END")

    def test_rejects_function_without_a_return_on_every_path(self):
        source = "CREATE FUNCTION dbo.f(@value INT) RETURNS INT AS BEGIN IF @value > 0 BEGIN RETURN 1; END END"

        with self.assertRaisesRegex(TranspileError, "Function deve terminar com RETURN"):
            transpile_sql(source)

    def test_reports_parse_errors_at_end_of_input(self):
        with self.assertRaisesRegex(TranspileError, "no fim da entrada"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT id FROM")

    def test_rejects_join_without_supported_join_type(self):
        source = "CREATE VIEW dbo.v AS SELECT a.id FROM dbo.A a JOIN dbo.B b ON b.id = a.id;"

        with self.assertRaisesRegex(TranspileError, "JOIN sem tipo explícito"):
            transpile_sql(source)

    def test_converts_empty_procedure_to_plpgsql(self):
        source = "CREATE PROCEDURE dbo.Refresh AS BEGIN END"

        self.assertEqual(
            transpile_sql(source),
            '''CREATE PROCEDURE "dbo"."Refresh"()
LANGUAGE plpgsql
AS $procedure$
#variable_conflict use_column
BEGIN
    NULL;
END;
$procedure$;''',
        )

    def test_converts_procedure_with_tsql_parameters(self):
        source = "CREATE PROCEDURE dbo.Refresh @batch INT AS BEGIN END"

        self.assertIn('CREATE PROCEDURE "dbo"."Refresh"("batch" INTEGER)', transpile_sql(source))

    def test_preserves_expression_precedence(self):
        source = """CREATE FUNCTION dbo.Calculate(@a INT, @b INT, @c INT)
RETURNS INT AS BEGIN RETURN (@a + @b) * @c; END"""

        self.assertIn('SELECT ("a" + "b") * "c"', transpile_sql(source))

    def test_not_binds_to_comparison_before_and(self):
        source = "CREATE VIEW dbo.Filtered AS SELECT id FROM dbo.Item WHERE NOT active = 1 AND id > 0;"

        self.assertIn('WHERE NOT ("active" = 1) AND "id" > 0;', transpile_sql(source))

    def test_uses_safe_dollar_delimiter_when_body_contains_default_tag(self):
        source = "CREATE FUNCTION dbo.Label() RETURNS VARCHAR AS BEGIN RETURN '$function$'; END"

        self.assertIn("AS $function_1$", transpile_sql(source))

    def test_rejects_parameter_reference_missing_from_function_signature(self):
        source = "CREATE FUNCTION dbo.Bad() RETURNS INT AS BEGIN RETURN @missing; END"

        with self.assertRaisesRegex(TranspileError, "Parâmetro não declarado: @missing"):
            transpile_sql(source)

    def test_rejects_case_insensitive_duplicate_parameters(self):
        source = "CREATE FUNCTION dbo.Bad(@value INT, @VALUE INT) RETURNS INT AS BEGIN RETURN 1; END"

        with self.assertRaisesRegex(TranspileError, "Parâmetro duplicado"):
            transpile_sql(source)

    def test_rejects_procedure_body_with_untranslated_statement(self):
        source = "CREATE PROCEDURE dbo.Refresh AS BEGIN PRINT 'refresh'; END"

        with self.assertRaisesRegex(TranspileError, "Comando ainda não é suportado"):
            transpile_sql(source)

    def test_procedure_parameter_default_becomes_postgres_default(self):
        source = (
            "CREATE PROCEDURE dbo.Analisar\r\n"
            "    @DataInicial DATE,\r\n"
            "    @ValorMinimo DECIMAL(18,2) = 0,\r\n"
            "    @Rotulo VARCHAR(10) = 'todos',\r\n"
            "    @Limite INT = -1\r\n"
            "AS\r\nBEGIN\r\n    SET NOCOUNT ON;\r\nEND"
        )

        result = transpile_sql(source)

        self.assertIn(
            '("DataInicial" DATE, "ValorMinimo" NUMERIC(18, 2) DEFAULT 0, '
            "\"Rotulo\" VARCHAR(10) DEFAULT 'todos', \"Limite\" INTEGER DEFAULT -1)",
            result,
        )

    def test_required_parameters_after_a_default_receive_default_null(self):
        source = (
            "CREATE PROCEDURE dbo.Analisar @ValorMinimo DECIMAL(18,2) = 0, "
            "@Codigo INT, @Total INT OUTPUT "
            "AS BEGIN SET @Total = @Codigo; END"
        )

        result = transpile_sql(source)

        self.assertIn(
            '("ValorMinimo" NUMERIC(18, 2) DEFAULT 0, "Codigo" INTEGER DEFAULT NULL, '
            'INOUT "Total" INTEGER DEFAULT NULL)',
            result,
        )

    def test_output_parameter_with_default_keeps_mode_and_default(self):
        source = (
            "CREATE PROCEDURE dbo.Contar @Total INT = NULL OUTPUT "
            "AS BEGIN SET @Total = 1; END"
        )

        self.assertIn('(INOUT "Total" INTEGER DEFAULT NULL)', transpile_sql(source))

    def test_rejects_non_constant_parameter_default(self):
        source = "CREATE PROCEDURE dbo.p @Data DATE = GETDATE() AS BEGIN SET NOCOUNT ON; END"

        with self.assertRaisesRegex(TranspileError, "Valor padrão de parâmetro deve ser constante"):
            transpile_sql(source)
        with self.assertRaisesRegex(TranspileError, "deve ser constante"):
            transpile_sql(source.replace("GETDATE()", "-'x'"))

    def test_function_parameter_default_becomes_postgres_default(self):
        source = "CREATE FUNCTION dbo.f(@x INT = 2) RETURNS INT AS BEGIN RETURN @x; END"

        self.assertIn('("x" INTEGER DEFAULT 2)', transpile_sql(source))

    def test_rejects_create_or_alter_without_partial_sql(self):
        with self.assertRaisesRegex(TranspileError, "OR ALTER"):
            transpile_sql("CREATE OR ALTER VIEW dbo.v AS SELECT 1;")

    def test_rejects_database_qualified_function_reference_with_position(self):
        source = "CREATE FUNCTION dbo.f() RETURNS INT AS BEGIN RETURN source_db.dbo.other(); END"

        with self.assertRaisesRegex(TranspileError, "Referência qualificada por banco de dados") as caught:
            transpile_sql(source, source_schema="dbo", target_schema="app")

        self.assertIn("source_db.dbo.other", str(caught.exception))

    def test_rejects_unterminated_string_with_source_position(self):
        with self.assertRaisesRegex(TranspileError, "posição 28"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT 'unterminated")


class TopAndOrderByTests(unittest.TestCase):
    def test_view_top_with_order_by_becomes_limit(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT DISTINCT TOP 10 a FROM dbo.T ORDER BY a DESC"
        )

        self.assertIn(
            'SELECT DISTINCT "a"\nFROM "dbo"."T"\nORDER BY "a" DESC\nLIMIT 10;', converted
        )

    def test_top_100_percent_keeps_only_the_order(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT TOP (100) PERCENT a FROM dbo.T ORDER BY a"
        )

        self.assertIn('FROM "dbo"."T"\nORDER BY "a";', converted)
        self.assertNotIn("LIMIT", converted)

    def test_top_with_ties_becomes_fetch_first_with_ties(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT TOP 3 WITH TIES a FROM dbo.T ORDER BY a DESC"
        )

        self.assertIn('ORDER BY "a" DESC\nFETCH FIRST 3 ROWS WITH TIES;', converted)

    def test_table_function_top_of_parameter_and_subquery_with_top(self):
        converted = transpile_sql(
            "CREATE FUNCTION dbo.F(@n INT) RETURNS TABLE AS RETURN ("
            "SELECT TOP (@n) C.Id, (SELECT TOP 1 P.Valor FROM dbo.P P "
            "WHERE P.ClienteID = C.Id ORDER BY P.Data DESC) AS ultimo "
            "FROM dbo.C C ORDER BY C.Id)",
            result_columns=(("Id", "int"), ("ultimo", "int")),
        )

        self.assertIn(
            '(SELECT "P"."Valor"\nFROM "dbo"."P" AS "P"\nWHERE "P"."ClienteID" = "C"."Id"\n'
            'ORDER BY "P"."Data" DESC\nLIMIT 1)',
            converted,
        )
        self.assertIn('ORDER BY "C"."Id"\nLIMIT "F"."n"\n$function$;', converted)

    def test_top_in_procedure_assignment_limits_the_rows_read(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.p @v INT OUTPUT AS BEGIN "
            "SELECT TOP 1 @v = Valor FROM dbo.T ORDER BY Data DESC; END"
        )

        self.assertIn(
            'SELECT "Valor" AS "__value_1"\n        FROM "dbo"."T"\n'
            '        ORDER BY "Data" DESC\n        LIMIT 1\n    LOOP',
            converted,
        )

    def test_rejects_unsupported_top_and_order_by(self):
        cases = {
            "CREATE VIEW dbo.v AS SELECT TOP 10 PERCENT a FROM dbo.T ORDER BY a": "TOP PERCENT",
            "CREATE VIEW dbo.v AS SELECT a FROM dbo.T ORDER BY a": "ORDER BY sem TOP",
            "CREATE PROCEDURE dbo.p @v INT OUTPUT AS BEGIN "
            "SELECT TOP 1 @v = a FROM dbo.T WITH (UPDLOCK) ORDER BY a; END": "UPDLOCK em SELECT com TOP",
        }
        for source, message in cases.items():
            with self.subTest(source=source), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(source)


class SetOperationTests(unittest.TestCase):
    def test_view_union_all_except_and_union(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS "
            "WITH c AS (SELECT a FROM dbo.C) "
            "SELECT a FROM dbo.T "
            "UNION ALL SELECT a FROM c "
            "EXCEPT SELECT a FROM dbo.X "
            "UNION SELECT TOP 2 a FROM dbo.Y"
        )

        self.assertIn(
            'WITH "c" AS (\nSELECT "a"\nFROM "dbo"."C"\n)\n'
            'SELECT "a"\nFROM "dbo"."T"\n'
            'UNION ALL\nSELECT "a"\nFROM "c"\n'
            'EXCEPT\nSELECT "a"\nFROM "dbo"."X"\n'
            'UNION\n(SELECT "a"\nFROM "dbo"."Y"\nLIMIT 2);',
            converted,
        )

    def test_procedure_orders_the_whole_union_result(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.p @n INT OUTPUT AS BEGIN "
            "SELECT TOP 3 a FROM dbo.T UNION SELECT a FROM dbo.U ORDER BY a DESC; END"
        )

        self.assertIn(
            '(SELECT "a"\n    FROM "dbo"."T"\n    LIMIT 3)\n    UNION\n'
            '    SELECT "a"\n    FROM "dbo"."U"\n    ORDER BY "a" DESC;',
            converted,
        )

    def test_top_of_the_first_branch_limits_only_that_branch(self):
        converted = transpile_sql(
            "CREATE VIEW dbo.v AS SELECT TOP 1 a FROM dbo.T INTERSECT SELECT a FROM dbo.U"
        )

        self.assertIn(
            '(SELECT "a"\nFROM "dbo"."T"\nLIMIT 1)\nINTERSECT\nSELECT "a"\nFROM "dbo"."U";',
            converted,
        )

    def test_table_function_casts_every_branch_to_the_catalog_types(self):
        converted = transpile_sql(
            "CREATE FUNCTION dbo.F(@n INT) RETURNS TABLE AS RETURN ("
            "SELECT a FROM dbo.T WHERE b = @n UNION SELECT a FROM dbo.U)",
            result_columns=(("a", "varchar(20)"),),
        )

        self.assertIn(
            'SELECT CAST("a" AS VARCHAR(20)) AS "a"\nFROM "dbo"."T"\nWHERE "b" = "F"."n"\n'
            'UNION\nSELECT CAST("a" AS VARCHAR(20)) AS "a"\nFROM "dbo"."U"\n$function$;',
            converted,
        )

    def test_union_branches_are_dependencies_and_see_the_ctes(self):
        source = read_source_object(
            "CREATE VIEW dbo.v AS WITH c AS (SELECT a FROM dbo.C) "
            "SELECT a FROM c UNION SELECT a FROM dbo.U"
        )

        self.assertEqual({dependency.name for dependency in source.dependencies}, {"C", "U"})

    def test_procedure_result_union_types_inferred_from_every_branch(self):
        procedure = (
            "CREATE PROCEDURE dbo.p AS BEGIN CREATE TABLE #a (x INT); CREATE TABLE #b (x {type}); "
            "SELECT x FROM #a UNION ALL SELECT x FROM #b; END"
        )

        converted = transpile_sql(procedure.format(type="INT"))
        self.assertIn('RETURNS TABLE ("x" INTEGER)', converted)
        with self.assertRaisesRegex(TranspileError, "ramos de UNION"):
            transpile_sql(procedure.format(type="VARCHAR(10)"))

    def test_rejects_set_operation_in_assignment_and_unknown_branch_alias(self):
        cases = {
            "CREATE PROCEDURE dbo.p @v INT OUTPUT AS BEGIN "
            "SELECT @v = a FROM dbo.T UNION SELECT a FROM dbo.U; END": "atribuição",
            "CREATE VIEW dbo.v AS SELECT T.a FROM dbo.T T UNION SELECT T.a FROM dbo.U U":
                "Alias de tabela não declarado: T",
            # Rejected by SQL Server too: the ORDER BY is the whole result's.
            "CREATE VIEW dbo.v AS SELECT TOP 3 a FROM dbo.T UNION SELECT a FROM dbo.U ORDER BY a":
                "ORDER BY sem TOP",
            "CREATE VIEW dbo.v AS SELECT a FROM dbo.T UNION SELECT TOP 1 WITH TIES a FROM dbo.U":
                "WITH TIES exige ORDER BY",
            "CREATE PROCEDURE dbo.p @n INT OUTPUT AS BEGIN "
            "SELECT TOP 1 WITH TIES a FROM dbo.T UNION SELECT a FROM dbo.U ORDER BY a; END":
                "WITH TIES exige ORDER BY",
        }
        for source, message in cases.items():
            with self.subTest(source=source), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(source)


if __name__ == "__main__":
    unittest.main()
