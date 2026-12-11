"""The fechamento Procedures from the source database (.scratch/procedures-fechamento)."""

import unittest
from pathlib import Path

from pg_transpile.transpiler import TranspileError, transpile_sql

FIXTURES = Path(__file__).parent / "fixtures"
SCHEMA = "pgtranspile_test"


def convert(name: str) -> str:
    source = (FIXTURES / f"{name}.sql").read_text(encoding="utf-8")
    return transpile_sql(source, source_schema=SCHEMA, target_schema=SCHEMA)


class ValidarPedidoTests(unittest.TestCase):
    def test_converts_output_parameters_assignment_select_rowcount_and_return(self):
        converted = convert("usp_ValidarPedido")

        self.assertIn(
            'CREATE PROCEDURE "pgtranspile_test"."usp_ValidarPedido"('
            '"PedidoID" INTEGER, INOUT "Valido" SMALLINT, INOUT "Mensagem" VARCHAR(4000))',
            converted,
        )
        self.assertIn(
            '    "__locals"."__row_count" := 0;\n'
            '    FOR "__locals"."__assignment_row" IN\n'
            '        SELECT "Status" AS "__value_1", "TotalItens" AS "__value_2", '
            '"TotalPago" AS "__value_3", "TotalPedido" AS "__value_4", "ClienteAtivo" AS "__value_5"\n'
            '        FROM "pgtranspile_test"."VW_ResumoPedidos"\n'
            '        WHERE "PedidoID" = "usp_ValidarPedido"."PedidoID"\n'
            "    LOOP\n"
            '        "__locals"."Status" := "__locals"."__assignment_row"."__value_1";\n',
            converted,
        )
        self.assertIn(
            '        "__locals"."__row_count" := "__locals"."__row_count" + 1;\n'
            "    END LOOP;\n"
            '    IF "__locals"."__row_count" = 0 THEN\n'
            "        \"usp_ValidarPedido\".\"Mensagem\" := 'Pedido não encontrado.';\n"
            "        RETURN;\n"
            "    END IF;\n"
            "    IF \"__locals\".\"Status\" NOT IN ('APROVADO', 'PAGO') THEN\n",
            converted,
        )


class AtualizarIndicadoresClienteTests(unittest.TestCase):
    def test_rowcount_after_update_uses_get_diagnostics(self):
        converted = convert("usp_AtualizarIndicadoresCliente")

        self.assertIn('INOUT "LinhasAtualizadas" INTEGER', converted)
        self.assertIn(
            'WHERE "IdCliente" = "usp_AtualizarIndicadoresCliente"."ClienteID";\n'
            '    GET DIAGNOSTICS "__locals"."__row_count" = ROW_COUNT;\n'
            '    "usp_AtualizarIndicadoresCliente"."LinhasAtualizadas" := "__locals"."__row_count";\n',
            converted,
        )
        self.assertIn(
            "WHERE \"ClienteID\" = \"usp_AtualizarIndicadoresCliente\".\"ClienteID\" "
            "AND \"Status\" IN ('PROCESSADO', 'PAGO')",
            converted,
        )


class ProcessarFechamentoTests(unittest.TestCase):
    def setUp(self):
        self.converted = convert("usp_ProcessarFechamento")

    def test_stays_procedure_with_output_parameters_and_result_cursor(self):
        self.assertIn(
            'CREATE PROCEDURE "pgtranspile_test"."usp_ProcessarFechamento"('
            '"DataInicial" DATE, "DataFinal" DATE, "Usuario" VARCHAR(100), '
            'INOUT "LoteID" INTEGER, INOUT "QtdProcessados" INTEGER, INOUT "QtdRejeitados" INTEGER, '
            'INOUT "ValorTotalProcessado" NUMERIC(18, 2), OUT "resultado" REFCURSOR)',
            self.converted,
        )
        self.assertIn('        OPEN "resultado" FOR\n', self.converted)

    def test_transaction_becomes_exception_block_that_rethrows(self):
        self.assertIn(
            "    BEGIN\n"
            '        INSERT INTO "pgtranspile_test"."LotesFechamento"',
            self.converted,
        )
        self.assertIn(
            "    EXCEPTION WHEN OTHERS THEN\n"
            '        "usp_ProcessarFechamento"."LoteID" := NULL;\n'
            "        RAISE;\n"
            "    END;\n"
            "END;",
            self.converted,
        )
        self.assertNotRegex(self.converted, r"(?m)^\s*COMMIT\b")
        for removed in ("ROLLBACK", "TRANCOUNT", "XACT_ABORT"):
            self.assertNotIn(removed, self.converted)

    def test_calls_helper_procedures_passing_inputs_by_copy(self):
        self.assertIn(
            '            "__locals"."__copy_PedidoID" := "__locals"."PedidoID";\n'
            '            CALL "pgtranspile_test"."usp_ValidarPedido"('
            '"PedidoID" => "__locals"."__copy_PedidoID", '
            '"Valido" => "__locals"."Valido", "Mensagem" => "__locals"."Mensagem");',
            self.converted,
        )
        self.assertIn(
            'CALL "pgtranspile_test"."usp_AtualizarIndicadoresCliente"('
            '"ClienteID" => "__locals"."__copy_ClienteAtual", '
            '"LinhasAtualizadas" => "__locals"."LinhasAtualizadas");',
            self.converted,
        )

    def test_converts_queue_cursor_identity_and_ranking(self):
        for fragment in (
            '"usp_ProcessarFechamento"."LoteID" := CAST(trunc(CAST((SELECT currval(',
            "'\"pgtranspile_test\".\"LotesFechamento\"'::regclass",
            "IF to_regclass('pg_temp.\"FilaPedidos\"') IS NOT NULL THEN",
            'CREATE TEMP TABLE "FilaPedidos" ON COMMIT DROP AS',
            'WHILE "__locals"."Indice" <= "__locals"."TotalFila" LOOP',
            'OPEN "__locals"."ClientesCursor" FOR',
            'WHILE "__locals"."__fetch_status" = 0 LOOP',
            'CLOSE "__locals"."ClientesCursor";',
            'UPDATE "pgtranspile_test"."FechamentoPedidos" AS "FP" SET "RankingLote" = "RP"."Posicao"\n'
            '        FROM "RankingPedidos" AS "RP"\n'
            '        WHERE "RP"."FechamentoID" = "FP"."FechamentoID";',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, self.converted)

    def test_cannot_be_forced_into_a_table_function(self):
        source = (FIXTURES / "usp_ProcessarFechamento.sql").read_text(encoding="utf-8")

        with self.assertRaisesRegex(TranspileError, "parâmetro OUTPUT e conjunto de resultados"):
            transpile_sql(source, procedure_results_as_function=True)


if __name__ == "__main__":
    unittest.main()
