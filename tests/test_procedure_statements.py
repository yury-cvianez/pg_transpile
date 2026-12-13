import unittest

from pg_transpile.sql.parser import parse
from pg_transpile.transpiler import TranspileError, read_source_object, transpile_sql


def procedure(body: str, parameters: str = "") -> str:
    return f"CREATE PROCEDURE dbo.p {parameters} AS BEGIN {body} END"


class TransactionOptionTests(unittest.TestCase):
    def test_xact_abort_on_needs_no_postgresql_statement(self):
        converted = transpile_sql(procedure("SET XACT_ABORT ON; DELETE FROM dbo.Item;"))

        self.assertNotIn("XACT_ABORT", converted)
        self.assertIn('DELETE FROM "dbo"."Item";', converted)

    def test_rejects_xact_abort_off(self):
        with self.assertRaisesRegex(TranspileError, "SET XACT_ABORT OFF não é suportado"):
            transpile_sql(procedure("SET XACT_ABORT OFF;"))


class WhileTests(unittest.TestCase):
    def test_converts_while_block_to_loop(self):
        converted = transpile_sql(
            procedure(
                "DECLARE @i INT; SET @i = 0; "
                "WHILE @i < 3 BEGIN DECLARE @step INT; SET @step = 1; SET @i = @i + @step; END;"
            )
        )

        self.assertIn(
            '    WHILE "__locals"."i" < 3 LOOP\n'
            '        "__locals"."step" := 1;\n'
            '        "__locals"."i" := "__locals"."i" + "__locals"."step";\n'
            "    END LOOP;",
            converted,
        )
        self.assertIn('    "step" INTEGER;', converted)

    def test_rejects_result_select_inside_while(self):
        with self.assertRaisesRegex(TranspileError, "SELECT de resultado dentro de WHILE"):
            transpile_sql(procedure("WHILE @n > 0 BEGIN SELECT @n AS n; SET @n = @n - 1; END", "@n INT"))


class DeclarationInitializerTests(unittest.TestCase):
    def test_initializer_assigns_where_the_declare_runs(self):
        converted = transpile_sql(
            procedure(
                "DECLARE @a INT = 0, @b DECIMAL(18,2) = 1.5; "
                "SET @a = @a + 1; "
                "WHILE @a < 3 BEGIN DECLARE @step INT = 1; SET @a = @a + @step; END;"
            )
        )

        self.assertIn('    "a" INTEGER;', converted)
        self.assertIn('    "step" INTEGER;', converted)
        self.assertIn(
            '    "__locals"."a" := 0;\n'
            '    "__locals"."b" := 1.5;\n'
            '    "__locals"."a" := "__locals"."a" + 1;\n',
            converted,
        )
        # T-SQL runs the initializer on every pass through the DECLARE.
        self.assertIn(
            '    WHILE "__locals"."a" < 3 LOOP\n'
            '        "__locals"."step" := 1;\n',
            converted,
        )

    def test_initializer_in_function(self):
        converted = transpile_sql(
            "CREATE FUNCTION dbo.f() RETURNS INT AS BEGIN "
            "DECLARE @n INT = 2; RETURN @n * 3; END"
        )

        self.assertIn(":= 2;", converted)

    def test_rejects_rowcount_in_initializer(self):
        with self.assertRaisesRegex(TranspileError, "@@ROWCOUNT só é suportado"):
            transpile_sql(procedure("DELETE FROM dbo.Item; DECLARE @n INT = @@ROWCOUNT;"))


class ExecuteTests(unittest.TestCase):
    def test_converts_exec_with_named_arguments_to_call(self):
        converted = transpile_sql(
            procedure(
                "DECLARE @ok BIT, @msg NVARCHAR(10), @id INT; SET @id = 1; "
                "EXEC dbo.Validate @Id = @id, @Ok = @ok OUTPUT, @Msg = @msg OUT, @Limit = 10;"
            )
        )

        self.assertIn(
            '    "__locals"."__copy_id" := "__locals"."id";\n'
            '    CALL "dbo"."Validate"("Id" => "__locals"."__copy_id", '
            '"Ok" => "__locals"."ok", "Msg" => "__locals"."msg", "Limit" => 10);',
            converted,
        )
        self.assertIn('    "__copy_id" INTEGER;', converted)

    def test_input_only_variable_is_passed_by_copy_so_callee_cannot_change_it(self):
        converted = transpile_sql(
            procedure("EXECUTE dbo.Touch @value, 5;", "@value INT")
        )

        self.assertIn(
            '    "__locals"."__copy_value" := "p"."value";\n'
            '    CALL "dbo"."Touch"("__locals"."__copy_value", 5);',
            converted,
        )

    def test_maps_callee_schema_like_other_references(self):
        converted = transpile_sql(
            "CREATE PROCEDURE src.p AS BEGIN EXEC src.Other; END",
            source_schema="src",
            target_schema="dst",
        )

        self.assertIn('    CALL "dst"."Other"();', converted)

    def test_rejects_unsupported_exec_forms(self):
        cases = {
            "EXEC dbo.Other 1 OUTPUT;": "OUTPUT exige uma variável",
            "EXEC dbo.Other @a = 1, 2;": "argumentos nomeados e posicionais",
            "DECLARE @r INT; EXEC @r = dbo.Other;": "status de retorno",
            "EXEC ('SELECT 1');": "SQL dinâmico",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body))


class ConvertAndIdentityTests(unittest.TestCase):
    def test_converts_convert_to_cast(self):
        converted = transpile_sql(
            procedure(
                "SET @n = CONVERT(INT, @text); SET @text = CONVERT(VARCHAR(10), @n);",
                "@n INT OUTPUT, @text VARCHAR(10) OUTPUT",
            )
        )

        self.assertIn('"p"."n" := CAST(trunc(CAST("p"."text" AS NUMERIC)) AS INTEGER);', converted)
        self.assertIn('"p"."text" := CAST("p"."n" AS VARCHAR(10));', converted)

    def test_rejects_convert_with_style(self):
        with self.assertRaisesRegex(TranspileError, "CONVERT com estilo"):
            transpile_sql(procedure("SET @d = CONVERT(VARCHAR(10), @d, 103);", "@d VARCHAR(10) OUTPUT"))

    def test_scope_identity_reads_identity_sequence_of_the_preceding_insert(self):
        converted = transpile_sql(
            "CREATE PROCEDURE src.p @id INT OUTPUT AS BEGIN "
            "INSERT INTO src.Lote (Nome) VALUES ('a'); "
            "SET @id = CONVERT(INT, SCOPE_IDENTITY()); END",
            source_schema="src",
            target_schema="dst",
        )

        self.assertIn(
            '    "p"."id" := CAST(trunc(CAST((SELECT currval(pg_get_serial_sequence('
            "attribute.attrelid::regclass::text, attribute.attname)) "
            "FROM pg_catalog.pg_attribute AS attribute "
            "WHERE attribute.attrelid = '\"dst\".\"Lote\"'::regclass "
            "AND attribute.attnum > 0 AND NOT attribute.attisdropped "
            "AND pg_get_serial_sequence(attribute.attrelid::regclass::text, attribute.attname) IS NOT NULL) "
            "AS NUMERIC)) AS INTEGER);",
            converted,
        )

    def test_rejects_scope_identity_not_right_after_insert_values(self):
        cases = (
            "SET @id = SCOPE_IDENTITY();",
            "UPDATE dbo.T SET a = 1; SET @id = SCOPE_IDENTITY();",
            "INSERT INTO dbo.T (a) SELECT a FROM dbo.U; SET @id = SCOPE_IDENTITY();",
            "INSERT INTO dbo.T (a) VALUES (1); SET @n = 1; SET @id = SCOPE_IDENTITY();",
        )
        for body in cases:
            with self.subTest(body=body), self.assertRaisesRegex(
                TranspileError, "SCOPE_IDENTITY"
            ):
                transpile_sql(procedure(body, "@id INT OUTPUT, @n INT OUTPUT"))


class TemporaryTableTests(unittest.TestCase):
    def test_object_id_of_temp_table_checks_session_temp_schema(self):
        converted = transpile_sql(
            procedure("IF OBJECT_ID('tempdb..#Fila') IS NOT NULL DROP TABLE #Fila;")
        )

        self.assertIn(
            "    IF to_regclass('pg_temp.\"Fila\"') IS NOT NULL THEN\n"
            '        DROP TABLE "Fila";\n'
            "    END IF;",
            converted,
        )

    def test_drop_table_if_exists_targets_session_temp_schema(self):
        converted = transpile_sql(procedure("DROP TABLE IF EXISTS #Vendas;"))

        self.assertIn('    DROP TABLE IF EXISTS pg_temp."Vendas";\n', converted)

    def test_rejects_drop_table_if_exists_of_permanent_table(self):
        with self.assertRaisesRegex(TranspileError, "DROP TABLE IF EXISTS só é suportado para tabela temporária"):
            transpile_sql(procedure("DROP TABLE IF EXISTS dbo.Log;"))

    def test_rejects_object_id_of_other_objects(self):
        for call in ("OBJECT_ID('dbo.T')", "OBJECT_ID('tempdb..#T', 'U')", "OBJECT_ID('tempdb..##T')"):
            with self.subTest(call=call), self.assertRaisesRegex(TranspileError, "OBJECT_ID"):
                transpile_sql(procedure(f"IF {call} IS NOT NULL DROP TABLE #T;"))

    def test_select_into_temp_table_creates_it_from_the_query(self):
        converted = transpile_sql(
            procedure(
                "SELECT ROW_NUMBER() OVER (ORDER BY P.Id) AS Seq, P.Id INTO #Fila "
                "FROM dbo.Pedidos P WHERE P.Status IN ('A', 'B');"
            )
        )

        self.assertIn(
            '    CREATE TEMP TABLE "Fila" AS\n'
            '    SELECT row_number() OVER (ORDER BY "P"."Id") AS "Seq", "P"."Id"\n'
            '    FROM "dbo"."Pedidos" AS "P"\n'
            "    WHERE \"P\".\"Status\" IN ('A', 'B');",
            converted,
        )

    def test_rejects_select_into_non_temporary_table(self):
        for target in ("dbo.Copia", "##Global"):
            with self.subTest(target=target), self.assertRaisesRegex(
                TranspileError, "SELECT INTO só é suportado para tabela temporária"
            ):
                transpile_sql(procedure(f"SELECT Id INTO {target} FROM dbo.T;"))

    def test_rejects_early_return_after_select_into_temp_table(self):
        with self.assertRaisesRegex(TranspileError, "RETURN em Procedure que cria tabela temporária"):
            transpile_sql(procedure("SELECT Id INTO #T FROM dbo.T; IF @a = 1 RETURN;", "@a INT"))

    def test_select_distinct(self):
        converted = transpile_sql("CREATE VIEW dbo.v AS SELECT DISTINCT ClienteID FROM dbo.Pedidos")

        self.assertIn('SELECT DISTINCT "ClienteID"', converted)


CURSOR_LOOP = (
    "DECLARE @c INT; "
    "DECLARE Clientes CURSOR LOCAL FAST_FORWARD FOR "
    "SELECT DISTINCT ClienteID FROM dbo.F WHERE LoteID = @lote; "
    "OPEN Clientes; "
    "FETCH NEXT FROM Clientes INTO @c; "
    "WHILE @@FETCH_STATUS = 0 BEGIN EXEC dbo.X @c; FETCH NEXT FROM Clientes INTO @c; END; "
    "CLOSE Clientes; DEALLOCATE Clientes;"
)


class CursorTests(unittest.TestCase):
    def test_converts_local_cursor_loop(self):
        converted = transpile_sql(procedure(CURSOR_LOOP, "@lote INT"))

        self.assertIn(
            '    "c" INTEGER;\n'
            '    "Clientes" REFCURSOR;\n',
            converted,
        )
        self.assertIn('    "__fetch_row" RECORD;\n    "__fetch_status" INTEGER := -1;\n', converted)
        fetch = (
            'FETCH NEXT FROM "__locals"."Clientes" INTO "__locals"."__fetch_row";\n'
            "{pad}IF FOUND THEN\n"
            '{pad}    "__locals"."c" := "__locals"."__fetch_row"."__value_1";\n'
            '{pad}    "__locals"."__fetch_status" := 0;\n'
            "{pad}ELSE\n"
            '{pad}    "__locals"."__fetch_status" := -1;\n'
            "{pad}END IF;"
        )
        self.assertIn(
            '    OPEN "__locals"."Clientes" FOR\n'
            '        SELECT DISTINCT "ClienteID" AS "__value_1"\n'
            '        FROM "dbo"."F"\n'
            '        WHERE "LoteID" = "p"."lote";\n'
            "    " + fetch.format(pad="    ") + "\n"
            '    WHILE "__locals"."__fetch_status" = 0 LOOP\n',
            converted,
        )
        self.assertIn(
            "        " + fetch.format(pad="        ") + "\n"
            "    END LOOP;\n"
            '    CLOSE "__locals"."Clientes";\n'
            "END;",
            converted,
        )

    def test_rejects_unsupported_cursor_forms(self):
        cases = {
            "DECLARE c CURSOR FOR SELECT 1; OPEN c;": "Cursor sem LOCAL",
            "DECLARE c CURSOR LOCAL SCROLL FOR SELECT 1; OPEN c;": "Opção de cursor não suportada: SCROLL",
            "DECLARE c CURSOR LOCAL FOR SELECT * FROM dbo.T; OPEN c;": r"SELECT \*",
            "DECLARE c CURSOR LOCAL FOR SELECT 1; SET @n = 1; OPEN c;": "OPEN deve vir logo após",
            "DECLARE c CURSOR LOCAL FOR SELECT 1; OPEN c; CLOSE c; OPEN c;": "OPEN deve vir logo após",
            "DECLARE c CURSOR LOCAL FOR SELECT 1; OPEN c; FETCH PRIOR FROM c INTO @n;": "Somente FETCH NEXT",
            "DECLARE c CURSOR LOCAL FOR SELECT 1, 2; OPEN c; FETCH NEXT FROM c INTO @n;": "mesma quantidade",
            "FETCH NEXT FROM c INTO @n;": "Cursor não declarado: c",
            "IF @@FETCH_STATUS = 0 SET @n = 1;": "@@FETCH_STATUS só é suportado após FETCH",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@n INT OUTPUT"))

    def test_rejects_cursor_named_like_a_variable(self):
        with self.assertRaisesRegex(TranspileError, "Cursor com o mesmo nome de variável: n"):
            transpile_sql(
                procedure("DECLARE n CURSOR LOCAL FOR SELECT 1; OPEN n; CLOSE n;", "@n INT")
            )


class UpdateFromTests(unittest.TestCase):
    def test_converts_update_from_join_with_cte(self):
        converted = transpile_sql(
            procedure(
                "SET NOCOUNT ON; "
                ";WITH Ranking AS (SELECT FechamentoID, ROW_NUMBER() OVER (ORDER BY Valor DESC) AS Posicao "
                "FROM dbo.F WHERE LoteID = @lote) "
                "UPDATE FP SET FP.RankingLote = RP.Posicao "
                "FROM dbo.F FP INNER JOIN Ranking RP ON RP.FechamentoID = FP.FechamentoID "
                "WHERE FP.Ativo = 1 OR FP.Ativo IS NULL;",
                "@lote INT",
            )
        )

        self.assertIn(
            '    WITH "Ranking" AS (\n'
            '    SELECT "FechamentoID", row_number() OVER (ORDER BY "Valor" DESC) AS "Posicao"\n'
            '    FROM "dbo"."F"\n'
            '    WHERE "LoteID" = "p"."lote"\n'
            "    )\n"
            '    UPDATE "dbo"."F" AS "FP" SET "RankingLote" = "RP"."Posicao"\n'
            '    FROM "Ranking" AS "RP"\n'
            '    WHERE "RP"."FechamentoID" = "FP"."FechamentoID" '
            'AND ("FP"."Ativo" = 1 OR "FP"."Ativo" IS NULL);',
            converted,
        )

    def test_converts_insert_select_with_cte(self):
        converted = transpile_sql(
            procedure(
                ";WITH Ranking AS (SELECT ClienteID, RANK() OVER (ORDER BY Valor DESC) AS Posicao "
                "FROM dbo.F) "
                "INSERT INTO dbo.R (ClienteID, Posicao) "
                "SELECT F.ClienteID, R.Posicao FROM dbo.F F INNER JOIN Ranking R ON R.ClienteID = F.ClienteID;"
            )
        )

        self.assertIn(
            '    INSERT INTO "dbo"."R" ("ClienteID", "Posicao")\n'
            '    WITH "Ranking" AS (\n'
            '    SELECT "ClienteID", rank() OVER (ORDER BY "Valor" DESC) AS "Posicao"\n'
            '    FROM "dbo"."F"\n'
            "    )\n"
            '    SELECT "F"."ClienteID", "R"."Posicao"\n'
            '    FROM "dbo"."F" AS "F"\n'
            '    INNER JOIN "Ranking" AS "R" ON "R"."ClienteID" = "F"."ClienteID";',
            converted,
        )

    def test_rejects_cte_before_insert_values(self):
        with self.assertRaisesRegex(TranspileError, "WITH antes de INSERT exige INSERT ... SELECT"):
            transpile_sql(procedure("WITH c AS (SELECT 1 AS a) INSERT INTO dbo.T (a) VALUES (1);"))

    def test_update_strips_target_qualifier_from_set_columns(self):
        converted = transpile_sql(procedure("UPDATE dbo.T SET T.a = 1;"))

        self.assertIn('    UPDATE "dbo"."T" SET "a" = 1;', converted)

    def test_rejects_unsupported_update_from_forms(self):
        cases = {
            "UPDATE X SET a = 1 FROM dbo.T T;": "alvo seja a primeira tabela do FROM",
            "UPDATE T SET a = 1 FROM dbo.T T LEFT JOIN dbo.U U ON U.id = T.id;": "só suporta INNER JOIN",
            "UPDATE T SET U.a = 1 FROM dbo.T T INNER JOIN dbo.U U ON U.id = T.id;": "qualificada por outra tabela",
            "WITH c AS (SELECT 1 AS a) DELETE FROM dbo.T;": "WITH só é suportado",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body))


class TableLockHintTests(unittest.TestCase):
    def test_update_lock_hint_locks_matching_rows_before_the_query(self):
        converted = transpile_sql(
            procedure(
                "SELECT @n = COUNT(*) FROM dbo.Pagamentos PG WITH (UPDLOCK, HOLDLOCK) "
                "WHERE PG.PedidoID = @id;",
                "@id INT, @n INT OUTPUT",
            )
        )

        self.assertIn(
            '    PERFORM 1\n    FROM "dbo"."Pagamentos" AS "PG"\n'
            '    WHERE "PG"."PedidoID" = "p"."id"\n    FOR UPDATE OF "PG";\n'
            '    FOR "__locals"."__assignment_row" IN\n',
            converted,
        )
        self.assertNotIn("UPDLOCK", converted)

    def test_lock_applies_only_to_hinted_tables_of_a_join(self):
        converted = transpile_sql(
            procedure(
                "SELECT @n = P.Id FROM dbo.Pedidos P WITH (UPDLOCK) "
                "INNER JOIN dbo.Clientes C ON C.Id = P.ClienteID;",
                "@n INT OUTPUT",
            )
        )

        self.assertIn('    FOR UPDATE OF "P";\n', converted)

    def test_rejects_unsupported_or_misplaced_lock_hints(self):
        cases = {
            "SELECT @n = COUNT(*) FROM dbo.T WITH (NOLOCK);": "Dica de tabela não suportada: NOLOCK",
            "SELECT @n = COUNT(*) FROM dbo.T WITH (HOLDLOCK);": "UPDLOCK",
            "SELECT @n = (SELECT COUNT(*) FROM dbo.T WITH (UPDLOCK));": "só é suportada em SELECT de comando",
            "SELECT @n = T.a FROM dbo.U U LEFT JOIN dbo.T T WITH (UPDLOCK) ON T.id = U.id;": "LEFT JOIN",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@n INT OUTPUT"))

    def test_rejects_lock_hint_in_view(self):
        with self.assertRaisesRegex(TranspileError, "só é suportada em SELECT de comando"):
            transpile_sql("CREATE VIEW dbo.v AS SELECT T.a FROM dbo.T T WITH (UPDLOCK)")


class CatchFunctionTests(unittest.TestCase):
    def test_xact_state_rollback_and_error_message_in_catch(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT TRANSACTION; END TRY "
                "BEGIN CATCH IF XACT_STATE() <> 0 ROLLBACK TRANSACTION; "
                "SET @m = ERROR_MESSAGE(); THROW; END CATCH",
                "@m NVARCHAR(4000) OUTPUT",
            )
        )

        self.assertIn(
            "    EXCEPTION WHEN OTHERS THEN\n"
            '        "p"."m" := SQLERRM;\n'
            "        RAISE;\n",
            converted,
        )
        self.assertNotIn("XACT_STATE", converted)

    def test_rejects_catch_functions_elsewhere(self):
        cases = {
            "SET @m = ERROR_MESSAGE();": "ERROR_MESSAGE só é suportado em BEGIN CATCH",
            "IF XACT_STATE() <> 0 SET @m = 'x';": "XACT_STATE",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@m NVARCHAR(10) OUTPUT"))


class TranCountTests(unittest.TestCase):
    def test_trancount_outside_try_is_zero(self):
        # The converted routine never opens or commits a transaction (ADR 0008).
        converted = transpile_sql(
            procedure("IF @@TRANCOUNT > 0 THROW 52004, 'fora de transação', 1; SET @n = 1;", "@n INT OUTPUT")
        )

        self.assertIn("    IF 0 > 0 THEN\n", converted)


class TryCatchTests(unittest.TestCase):
    def test_converts_transactional_try_catch_to_exception_block(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY "
                "BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT TRANSACTION; SELECT a FROM dbo.T; "
                "END TRY "
                "BEGIN CATCH "
                "IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION; SET @n = NULL; THROW; "
                "END CATCH;",
                "@n INT OUTPUT",
            ),
        )

        self.assertIn(
            "    BEGIN\n"
            '        DELETE FROM "dbo"."T";\n'
            '        "resultado" := \'resultado\';\n'
            '        OPEN "resultado" FOR\n'
            '        SELECT "a"\n'
            '        FROM "dbo"."T";\n'
            "    EXCEPTION WHEN OTHERS THEN\n"
            '        "p"."n" := NULL;\n'
            "        RAISE;\n"
            "    END;",
            converted,
        )
        self.assertNotIn("COMMIT", converted)
        self.assertNotIn("ROLLBACK", converted)

    def test_try_catch_without_transaction_or_data_changes(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY SET @n = 1 / @n; END TRY BEGIN CATCH SET @n = 0; END CATCH",
                "@n INT OUTPUT",
            )
        )

        self.assertIn(
            "    BEGIN\n"
            '        "p"."n" := 1 / "p"."n";\n'
            "    EXCEPTION WHEN OTHERS THEN\n"
            '        "p"."n" := 0;\n'
            "    END;",
            converted,
        )

    def test_variable_assignments_after_commit(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT TRANSACTION; "
                "SET @n = 1; END TRY "
                "BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK; THROW; END CATCH",
                "@n INT OUTPUT",
            )
        )

        self.assertIn('        DELETE FROM "dbo"."T";\n        "p"."n" := 1;\n', converted)

    def test_validation_before_begin_transaction_stays_inside_the_exception_block(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY IF @n IS NULL THROW 51101, 'n vazio', 1; "
                "BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT TRANSACTION; END TRY "
                "BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK; THROW; END CATCH",
                "@n INT OUTPUT",
            )
        )

        self.assertRegex(
            converted,
            r'    BEGIN\n        IF "p"."n" IS NULL THEN\n(.*\n)*?'
            r'        DELETE FROM "dbo"."T";\n    EXCEPTION WHEN OTHERS THEN\n        RAISE;',
        )

    def test_temp_table_drop_after_commit(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY BEGIN TRANSACTION; CREATE TABLE #t (a INT); "
                "INSERT INTO #t (a) SELECT a FROM dbo.T; COMMIT TRANSACTION; "
                "SELECT a FROM #t; DROP TABLE #t; END TRY "
                "BEGIN CATCH IF @@TRANCOUNT > 0 ROLLBACK; THROW; END CATCH",
                "@n INT OUTPUT",
            )
        )

        # The result cursor still reads #t after the routine returns, so the
        # table is dropped at commit instead (ON COMMIT DROP).
        self.assertIn('CREATE TEMP TABLE "t" ("a" INTEGER) ON COMMIT DROP;', converted)
        self.assertNotIn('DROP TABLE "t";', converted)

    def test_try_without_transaction_with_temp_tables_and_results_when_catch_rethrows(self):
        converted = transpile_sql(
            procedure(
                "BEGIN TRY "
                "DROP TABLE IF EXISTS #t; SELECT a INTO #t FROM dbo.T; SELECT a FROM #t; "
                "END TRY "
                "BEGIN CATCH DROP TABLE IF EXISTS #t; THROW; END CATCH",
                "@n INT OUTPUT",
            )
        )

        self.assertIn('CREATE FUNCTION "dbo"."p"', converted)
        self.assertIn('        OPEN "resultado" FOR\n', converted)
        self.assertIn("    EXCEPTION WHEN OTHERS THEN\n        RAISE;\n    END;", converted)

    def test_try_without_transaction_keeps_rejecting_what_the_error_would_undo(self):
        cases = {
            # No THROW: PostgreSQL would undo the temp table and keep running.
            "BEGIN TRY SELECT a INTO #t FROM dbo.T; END TRY BEGIN CATCH SET @n = 0; END CATCH": "sem transação",
            "BEGIN TRY SELECT a FROM dbo.T; END TRY BEGIN CATCH SET @n = 0; END CATCH": "SELECT de resultado",
            # A permanent table change survives the error in SQL Server.
            "BEGIN TRY DELETE FROM dbo.T; END TRY BEGIN CATCH THROW; END CATCH": "sem transação",
            "BEGIN TRY SET @n = 1; END TRY BEGIN CATCH DELETE FROM dbo.T; THROW; END CATCH": "BEGIN CATCH",
            # PostgreSQL undoes the TRY before CATCH runs: a #table made there is gone.
            "BEGIN TRY SELECT 1 AS a INTO #t; END TRY BEGIN CATCH DROP TABLE #t; THROW; END CATCH": "BEGIN CATCH",
            "BEGIN TRY SET @n = 1; END TRY BEGIN CATCH CREATE TABLE #t (a INT); THROW; END CATCH": "BEGIN CATCH",
            "BEGIN TRY SET @n = 1; END TRY BEGIN CATCH INSERT INTO #t (a) VALUES (1); THROW; END CATCH": "BEGIN CATCH",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@n INT OUTPUT"))

    def test_rejects_transaction_control_outside_the_supported_pattern(self):
        tran = "BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT;"
        rollback = "BEGIN CATCH ROLLBACK; END CATCH"
        cases = {
            "BEGIN TRANSACTION; DELETE FROM dbo.T; COMMIT;": "Controle de transação só é suportado",
            f"BEGIN TRY DELETE FROM dbo.T; {tran} END TRY {rollback}": "Antes de BEGIN TRANSACTION",
            f"BEGIN TRY SELECT 1 AS a INTO #t; {tran} END TRY {rollback}": "Antes de BEGIN TRANSACTION",
            f"BEGIN TRY SELECT 1 AS a; {tran} END TRY {rollback}": "Antes de BEGIN TRANSACTION",
            # SQL Server has no transaction when the validation throws: a bare
            # ROLLBACK fails with error 3903 and replaces the original error.
            f"BEGIN TRY IF @n IS NULL THROW 51000, 'x', 1; {tran} END TRY {rollback}": "IF @@TRANCOUNT > 0 ROLLBACK",
            f"BEGIN TRY {tran} DROP TABLE dbo.U; END TRY {rollback}": "Após COMMIT, só SELECT",
            # Without THROW the routine goes on, and PostgreSQL would undo the drop.
            f"BEGIN TRY {tran} DROP TABLE #t; END TRY {rollback}": "Após COMMIT, só SELECT",
            f"BEGIN TRY {tran} INSERT INTO #t (a) VALUES (1); END TRY BEGIN CATCH ROLLBACK; THROW; END CATCH": "Após COMMIT, só SELECT",
            f"BEGIN TRY BEGIN TRANSACTION; DELETE FROM dbo.T; END TRY {rollback}": "exige um COMMIT",
            f"BEGIN TRY BEGIN TRANSACTION; IF @n = 1 COMMIT; END TRY {rollback}": "exige um COMMIT",
            f"BEGIN TRY {tran} DELETE FROM dbo.U; END TRY {rollback}": "Após COMMIT, só SELECT",
            f"BEGIN TRY {tran} END TRY BEGIN CATCH SET @n = 1; END CATCH": "deve começar com ROLLBACK",
            f"BEGIN TRY {tran} END TRY BEGIN CATCH ROLLBACK; DELETE FROM dbo.Log; END CATCH": "BEGIN CATCH",
            "BEGIN TRY DELETE FROM dbo.T; END TRY BEGIN CATCH SET @n = 1; END CATCH": "sem transação",
            f"BEGIN TRY BEGIN TRY SET @n = 1; END TRY BEGIN CATCH THROW; END CATCH END TRY {rollback}": "aninhado",
            "THROW;": "THROW sem argumentos só é suportado em BEGIN CATCH",
            "BEGIN TRY SET @n = @@TRANCOUNT; END TRY BEGIN CATCH THROW; END CATCH": "@@TRANCOUNT",
            f"BEGIN TRY {tran} END TRY BEGIN CATCH ROLLBACK; SET @n = @@TRANCOUNT; END CATCH": "@@TRANCOUNT",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@n INT OUTPUT"))


class OutputWithResultTests(unittest.TestCase):
    SOURCE = "CREATE PROCEDURE dbo.p @n INT OUTPUT AS BEGIN SET @n = 1; SELECT 1 AS v; END"

    def test_procedure_with_output_and_result_becomes_function_with_cursor(self):
        converted = transpile_sql(self.SOURCE)

        self.assertIn(
            'CREATE FUNCTION "dbo"."p"(INOUT "n" INTEGER, OUT "resultado" REFCURSOR)\n'
            "LANGUAGE plpgsql\n",
            converted,
        )
        self.assertNotIn("RETURNS", converted)
        self.assertIn('    OPEN "resultado" FOR\n    SELECT 1 AS "v";', converted)

    def test_sequential_result_sets_become_one_cursor_each(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.Two AS BEGIN SELECT 1 AS a; SELECT 2 AS b; END"
        )

        self.assertIn(
            'CREATE FUNCTION "dbo"."Two"(OUT "resultado" REFCURSOR, OUT "resultado_2" REFCURSOR)',
            converted,
        )
        self.assertIn('OPEN "resultado_2" FOR\n    SELECT 2 AS "b";', converted)

    def test_defaults_and_output_with_results_keep_cursors_after_defaults(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.Relatorio @Minimo INT = 0, @Total INT OUTPUT "
            "AS BEGIN SET @Total = 1; SELECT @Minimo AS minimo; END"
        )

        self.assertIn(
            'CREATE FUNCTION "dbo"."Relatorio"("Minimo" INTEGER DEFAULT 0, '
            'INOUT "Total" INTEGER DEFAULT NULL, OUT "resultado" REFCURSOR)',
            converted,
        )


class AssignmentAndRowCountRulesTests(unittest.TestCase):
    def test_zero_rows_keep_values_because_assignment_happens_inside_the_loop(self):
        converted = transpile_sql(procedure("SELECT @v = a FROM dbo.T WHERE id = 1;", "@v INT OUTPUT"))

        self.assertIn(
            '    FOR "__locals"."__assignment_row" IN\n'
            '        SELECT "a" AS "__value_1"\n'
            '        FROM "dbo"."T"\n'
            '        WHERE "id" = 1\n'
            "    LOOP\n"
            '        "p"."v" := "__locals"."__assignment_row"."__value_1";\n'
            "    END LOOP;",
            converted,
        )

    def test_rejects_unsupported_forms(self):
        cases = {
            "SET @n = 1; SET @n = @@ROWCOUNT;": "@@ROWCOUNT só é suportado",
            "SET @n = @@ROWCOUNT;": "@@ROWCOUNT só é suportado",
            "DELETE FROM dbo.T; DELETE FROM dbo.T WHERE x = @@ROWCOUNT;": "@@ROWCOUNT só é suportado",
            "DELETE FROM dbo.T; IF @n = 0 SET @n = @@ROWCOUNT;": "@@ROWCOUNT só é suportado",
            "SET @n = @@SPID;": "Variável global @@SPID não é suportada",
            "SELECT @n = 1, 2;": "misturar atribuição",
            "SELECT @n = @n + Id FROM dbo.T;": "lê a própria variável @n",
            "IF @n IN (SELECT Id FROM dbo.T) SET @n = 1;": "IN com subconsulta",
            "RETURN 1;": "RETURN com valor em Procedure",
            "CREATE TABLE #t (Id INT); IF @n = 1 RETURN; DROP TABLE #t;": "tabela temporária",
            "DECLARE @__row_count INT; DELETE FROM dbo.T; SET @n = @@ROWCOUNT;": "reservado",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@n INT OUTPUT"))

    def test_rejects_output_parameter_in_function(self):
        with self.assertRaisesRegex(TranspileError, "OUTPUT em Function"):
            transpile_sql("CREATE FUNCTION dbo.f(@n INT OUTPUT) RETURNS INT AS BEGIN RETURN 1; END")


class ReviewRegressionTests(unittest.TestCase):
    """Inputs that used to produce wrong SQL instead of failing or converting."""

    def test_select_distinct_assignment_is_an_assignment(self):
        converted = transpile_sql(procedure("SELECT DISTINCT @n = a FROM dbo.T;", "@n INT OUTPUT"))

        self.assertIn('        SELECT DISTINCT "a" AS "__value_1"\n', converted)
        self.assertIn('"p"."n" := "__locals"."__assignment_row"."__value_1";', converted)
        self.assertNotIn("REFCURSOR", converted)

    def test_temp_table_column_primary_key(self):
        converted = transpile_sql(
            procedure(
                "CREATE TABLE #t (Id INT PRIMARY KEY, b INT NOT NULL); DROP TABLE #t;"
                "CREATE TABLE #u (Id INT NOT NULL PRIMARY KEY CLUSTERED, c INT NULL); DROP TABLE #u;"
            )
        )

        self.assertIn('CREATE TEMP TABLE "t" ("Id" INTEGER PRIMARY KEY, "b" INTEGER NOT NULL);', converted)
        self.assertIn('CREATE TEMP TABLE "u" ("Id" INTEGER PRIMARY KEY, "c" INTEGER);', converted)

    def test_rejects_invalid_temp_table_primary_key(self):
        cases = {
            # SQL Server rejects both too; PostgreSQL would fail only when the routine runs.
            "CREATE TABLE #t (a INT PRIMARY KEY, b INT PRIMARY KEY);": "uma PRIMARY KEY",
            "CREATE TABLE #t (a INT NULL PRIMARY KEY);": "PRIMARY KEY não aceita NULL",
            "CREATE TABLE #t (a INT PRIMARY KEY NULL);": "PRIMARY KEY não aceita NULL",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body))

    def test_assignment_select_after_with(self):
        source = procedure(
            ";WITH F AS (SELECT a FROM dbo.T) SELECT @n = COUNT(*) FROM F;", "@n INT OUTPUT"
        )
        converted = transpile_sql(source)

        self.assertIn('WITH "F" AS (', converted)
        self.assertIn('SELECT count(*) AS "__value_1"', converted)
        self.assertIn('"p"."n" := "__locals"."__assignment_row"."__value_1";', converted)
        self.assertNotIn("REFCURSOR", converted)
        self.assertEqual(
            [dependency.name for dependency in read_source_object(source).dependencies], ["T"]
        )

    def test_assignment_select_after_with_rejects_reading_its_own_variable(self):
        with self.assertRaisesRegex(TranspileError, "lê a própria variável @n"):
            transpile_sql(
                procedure("WITH F AS (SELECT a FROM dbo.T) SELECT @n = @n + a FROM F;", "@n INT OUTPUT")
            )

    def test_convert_to_integer_truncates_like_sql_server(self):
        converted = transpile_sql(procedure("SET @n = CONVERT(INT, @d);", "@n INT OUTPUT, @d DECIMAL(5, 2)"))

        self.assertIn('"p"."n" := CAST(trunc(CAST("p"."d" AS NUMERIC)) AS INTEGER);', converted)

    def test_convert_to_varchar_without_length_uses_sql_server_default_of_30(self):
        converted = transpile_sql(procedure("SET @s = CONVERT(VARCHAR, @n);", "@n INT, @s VARCHAR(30) OUTPUT"))

        self.assertIn('"p"."s" := CAST("p"."n" AS VARCHAR(30));', converted)

    def test_convert_to_bit_maps_non_zero_to_one(self):
        converted = transpile_sql(procedure("SET @b = CONVERT(BIT, @n);", "@n INT, @b BIT OUTPUT"))

        self.assertIn('"p"."b" := CAST(CAST(("p"."n") <> 0 AS INTEGER) AS SMALLINT);', converted)

    def test_rejects_convert_of_text_variable_to_bit(self):
        # PL/pgSQL would only fail on varchar <> 0 when the routine runs.
        with self.assertRaisesRegex(TranspileError, "CONVERT de texto para BIT"):
            transpile_sql(procedure("SET @b = CONVERT(BIT, @s);", "@s VARCHAR(5), @b BIT OUTPUT"))

    def test_rejects_dynamic_sql_and_default_exec_arguments(self):
        cases = {
            "EXEC sp_executesql @s;": "SQL dinâmico",
            "EXEC dbo.q @a = DEFAULT;": "DEFAULT",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@s NVARCHAR(100)"))

    def test_rejects_return_and_early_result_inside_transactional_try(self):
        rollback = "BEGIN CATCH ROLLBACK; THROW; END CATCH"
        cases = {
            f"BEGIN TRY BEGIN TRAN; UPDATE dbo.T SET a = 1; RETURN; COMMIT; END TRY {rollback}":
                "RETURN dentro de BEGIN TRY",
            f"BEGIN TRY BEGIN TRAN; UPDATE dbo.T SET a = 1; SELECT a FROM dbo.T; COMMIT; END TRY {rollback}":
                "SELECT de resultado em BEGIN TRY só é suportado após COMMIT",
            # Without THROW the routine keeps running after the cursor is undone.
            "BEGIN TRY SELECT a FROM dbo.T; END TRY BEGIN CATCH SET NOCOUNT ON; END CATCH":
                "SELECT de resultado em BEGIN TRY só é suportado após COMMIT",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body))


if __name__ == "__main__":
    unittest.main()


class FixedTextExecuteSqlTests(unittest.TestCase):
    """EXEC sp_executesql of a fixed text becomes the statement itself (ADR 0013)."""

    def test_variable_assigned_with_literal_runs_as_static_statement(self):
        source = procedure(
            "DECLARE @SQL NVARCHAR(MAX); CREATE TABLE #t (a INT PRIMARY KEY); "
            "SET @SQL = N'INSERT INTO #t SELECT a FROM dbo.T WHERE b = @b AND c = ''X'';'; "
            "EXEC sp_executesql @SQL, N'@b INT', @b = @b; DROP TABLE #t;",
            "@b INT",
        )
        converted = transpile_sql(source)

        self.assertIn(
            'INSERT INTO "t"\n    SELECT "a"\n    FROM "dbo"."T"\n    WHERE "b" = "p"."b" AND "c" = \'X\';',
            converted,
        )
        self.assertNotIn("sp_executesql", converted)
        self.assertIn("T", [dependency.name for dependency in read_source_object(source).dependencies])

    def test_literal_text_without_parameters(self):
        converted = transpile_sql(procedure("EXEC sp_executesql N'DELETE FROM dbo.T';"))

        self.assertIn('DELETE FROM "dbo"."T";', converted)

    def test_declare_initializer_is_fixed_text(self):
        converted = transpile_sql(
            procedure(
                "DECLARE @SQL NVARCHAR(100) = N'UPDATE dbo.T SET a = @a'; "
                "EXEC sp_executesql @SQL, N'@a INT', @a;",
                "@a INT",
            )
        )

        self.assertIn('UPDATE "dbo"."T" SET "a" = "p"."a";', converted)

    def test_rejects_fixed_text_in_function(self):
        # A Function cannot change data; SQL Server rejects sp_executesql there.
        with self.assertRaisesRegex(TranspileError, "DML em Function"):
            transpile_sql(
                "CREATE FUNCTION dbo.f() RETURNS INT AS BEGIN "
                "EXEC sp_executesql N'DELETE FROM dbo.T'; RETURN 1; END"
            )

    def test_rejects_text_that_is_not_fixed_or_parameters_that_do_not_match(self):
        fixed = "SQL dinâmico com sp_executesql só é suportado com texto fixo"
        cases = {
            "EXEC sp_executesql @s;": fixed,
            "DECLARE @SQL NVARCHAR(MAX); SET @SQL = N'DELETE FROM dbo.T WHERE a = ' + @s; "
            "EXEC sp_executesql @SQL;": fixed,
            "DECLARE @SQL NVARCHAR(MAX); SET @SQL = N'DELETE FROM dbo.T'; "
            "IF @a = 1 SET @SQL = N'DELETE FROM dbo.U'; EXEC sp_executesql @SQL;": fixed,
            "DECLARE @SQL NVARCHAR(MAX); SET @SQL = N'DELETE FROM dbo.T'; "
            "IF @a = 1 BEGIN EXEC sp_executesql @SQL; END": fixed,
            "DECLARE @SQL NVARCHAR(10); SET @SQL = N'DELETE FROM dbo.T'; EXEC sp_executesql @SQL;": "cabe",
            "EXEC sp_executesql N'DELETE FROM dbo.T WHERE a = @x', N'@x INT', @x = @a;": "mesmo nome",
            "EXEC sp_executesql N'DELETE FROM dbo.T WHERE a = @a', N'@a BIGINT', @a = @a;": "mesmo tipo",
            "EXEC sp_executesql N'DELETE FROM dbo.T WHERE a = @a', N'@a INT';": "recebe valor",
            "EXEC sp_executesql N'DELETE FROM dbo.T WHERE a = @a', N'@a INT OUTPUT', @a = @a OUTPUT;": "OUTPUT",
            "EXEC sp_executesql N'DELETE FROM dbo.T WHERE a = @a';": "não declarada",
            "EXEC sp_executesql N'DELETE FROM dbo.T WHERE a = @@ROWCOUNT';": "@@",
            "EXEC sp_executesql N'CREATE TABLE #x (a INT)';": "um único INSERT, UPDATE ou DELETE",
            "EXEC sp_executesql N'DELETE FROM dbo.T; DELETE FROM dbo.U';": "um único INSERT, UPDATE ou DELETE",
            "EXEC sp_executesql N'DELETE FROM';": "SQL dinâmico: ",
        }
        for body, message in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(TranspileError, message):
                transpile_sql(procedure(body, "@a INT, @s NVARCHAR(100)"))


class RowCountAndUpdateLockRulesTests(unittest.TestCase):
    """The parser decides where @@ROWCOUNT is read and where UPDLOCK fits (ADR 0009)."""

    def test_updlock_with_cte_or_top_points_at_the_locked_table(self):
        cases = {
            "WITH F AS (SELECT a FROM dbo.U) SELECT @v = a FROM dbo.T WITH (UPDLOCK);": "WITH",
            "SELECT TOP 1 @v = a FROM dbo.T WITH (UPDLOCK) ORDER BY a;": "TOP",
        }
        for body, clause in cases.items():
            with self.subTest(body=body), self.assertRaisesRegex(
                TranspileError, f"UPDLOCK em SELECT com {clause} não é suportado na posição \\d+ próximo a 'dbo.T"
            ):
                transpile_sql(procedure(body, "@v INT OUTPUT"))

    def test_parser_marks_the_statement_whose_row_count_is_read(self):
        definition = parse(
            procedure(
                "DELETE FROM dbo.T; SET @n = @@ROWCOUNT; "
                "UPDATE dbo.T SET a = 1; IF @@ROWCOUNT = 0 SET @n = 0; "
                "INSERT INTO dbo.T (a) VALUES (1);",
                "@n INT OUTPUT",
            )
        )
        marked = [
            type(statement).__name__
            for statement in definition.statements
            if getattr(statement, "row_count_read", False)
        ]

        self.assertEqual(marked, ["Delete", "Update"])
