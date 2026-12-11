import unittest

from pg_transpile.transpiler import TranspileError, transpile_sql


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
        self.assertIn('"Classificacao" VARCHAR(20);', converted)
        self.assertIn("IF \"Idade\" < 0 THEN", converted)
        self.assertIn("ELSIF \"Idade\" <= 12 THEN", converted)
        self.assertIn("\"Classificacao\" := 'Idade inválida';", converted)
        self.assertIn('RETURN "Classificacao";', converted)

    def test_maps_tsql_bit_to_numeric_flag_type(self):
        source = "CREATE FUNCTION dbo.IsActive() RETURNS BIT AS BEGIN RETURN 1; END"

        self.assertIn("RETURNS SMALLINT", transpile_sql(source))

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

    def test_converts_empty_procedure_to_plpgsql(self):
        source = "CREATE PROCEDURE dbo.Refresh AS BEGIN END"

        self.assertEqual(
            transpile_sql(source),
            '''CREATE PROCEDURE "dbo"."Refresh"()
LANGUAGE plpgsql
AS $procedure$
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
        source = "CREATE PROCEDURE dbo.Refresh AS BEGIN SELECT 1; END"

        with self.assertRaisesRegex(TranspileError, "comandos ainda não é suportado"):
            transpile_sql(source)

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


if __name__ == "__main__":
    unittest.main()
