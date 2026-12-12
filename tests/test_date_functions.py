import unittest

from pg_transpile.transpiler import TranspileError, read_source_object, transpile_sql


def expression(source_expression: str) -> str:
    """The PostgreSQL rendering of one T-SQL expression over @d (DATE), @e (DATETIME) and @n (INT)."""
    converted = transpile_sql(
        "CREATE FUNCTION dbo.f(@d DATE, @e DATETIME, @n INT) RETURNS INT AS BEGIN "
        f"RETURN {source_expression}; END"
    )
    return converted.split("\nSELECT ", 1)[1].split("\n$function$", 1)[0]


class DateArithmeticTests(unittest.TestCase):
    def test_dateadd_adds_an_interval_per_unit(self):
        cases = {
            "DATEADD(DAY, 1, @d)": "(\"d\" + 1 * INTERVAL '1 day')",
            "DATEADD(dd, -@n, @e)": "(\"e\" + -\"n\" * INTERVAL '1 day')",
            "DATEADD(MONTH, @n + 1, @d)": "(\"d\" + (\"n\" + 1) * INTERVAL '1 month')",
            "DATEADD(QUARTER, 1, @d)": "(\"d\" + 1 * INTERVAL '3 months')",
            "DATEADD(YEAR, 1, @d)": "(\"d\" + 1 * INTERVAL '1 year')",
            "DATEADD(WEEK, 1, @d)": "(\"d\" + 1 * INTERVAL '7 days')",
            "DATEADD(HOUR, 1, @e)": "(\"e\" + 1 * INTERVAL '1 hour')",
            "DATEADD(MINUTE, 1, @e)": "(\"e\" + 1 * INTERVAL '1 minute')",
            "DATEADD(SECOND, 1, @e)": "(\"e\" + 1 * INTERVAL '1 second')",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(expression(source), expected)

    def test_datediff_counts_crossed_boundaries(self):
        cases = {
            "DATEDIFF(DAY, @d, @e)": '(CAST("e" AS DATE) - CAST("d" AS DATE))',
            "DATEDIFF(MONTH, @d, @e)": (
                'CAST((EXTRACT(YEAR FROM "e") - EXTRACT(YEAR FROM "d")) * 12'
                ' + EXTRACT(MONTH FROM "e") - EXTRACT(MONTH FROM "d") AS INTEGER)'
            ),
            "DATEDIFF(YEAR, @d, @e)": 'CAST(EXTRACT(YEAR FROM "e") - EXTRACT(YEAR FROM "d") AS INTEGER)',
            "DATEDIFF(QUARTER, @d, @e)": (
                'CAST((EXTRACT(YEAR FROM "e") - EXTRACT(YEAR FROM "d")) * 4'
                ' + EXTRACT(QUARTER FROM "e") - EXTRACT(QUARTER FROM "d") AS INTEGER)'
            ),
            # Weeks always start on Sunday for DATEDIFF, whatever DATEFIRST says.
            "DATEDIFF(WEEK, @d, @e)": (
                '(((CAST("e" AS DATE) - CAST(EXTRACT(DOW FROM "e") AS INTEGER))'
                ' - (CAST("d" AS DATE) - CAST(EXTRACT(DOW FROM "d") AS INTEGER))) / 7)'
            ),
            "DATEDIFF(HOUR, @d, @e)": (
                "CAST(EXTRACT(EPOCH FROM date_trunc('hour', CAST(\"e\" AS TIMESTAMP))"
                " - date_trunc('hour', CAST(\"d\" AS TIMESTAMP))) / 3600 AS INTEGER)"
            ),
            "DATEDIFF(MINUTE, @d, @e)": (
                "CAST(EXTRACT(EPOCH FROM date_trunc('minute', CAST(\"e\" AS TIMESTAMP))"
                " - date_trunc('minute', CAST(\"d\" AS TIMESTAMP))) / 60 AS INTEGER)"
            ),
            "DATEDIFF(SECOND, @d, @e)": (
                "CAST(EXTRACT(EPOCH FROM date_trunc('second', CAST(\"e\" AS TIMESTAMP))"
                " - date_trunc('second', CAST(\"d\" AS TIMESTAMP))) / 1 AS INTEGER)"
            ),
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(expression(source), expected)


class DatePartTests(unittest.TestCase):
    def test_datepart_and_shorthands_return_integers(self):
        cases = {
            "DATEPART(YEAR, @d)": 'CAST(EXTRACT(YEAR FROM "d") AS INTEGER)',
            "YEAR(@d)": 'CAST(EXTRACT(YEAR FROM "d") AS INTEGER)',
            "MONTH(@d)": 'CAST(EXTRACT(MONTH FROM "d") AS INTEGER)',
            "DAY(@d)": 'CAST(EXTRACT(DAY FROM "d") AS INTEGER)',
            "DATEPART(QUARTER, @d)": 'CAST(EXTRACT(QUARTER FROM "d") AS INTEGER)',
            "DATEPART(DAYOFYEAR, @d)": 'CAST(EXTRACT(DOY FROM "d") AS INTEGER)',
            "DATEPART(HOUR, @e)": 'CAST(EXTRACT(HOUR FROM "e") AS INTEGER)',
            "DATEPART(MINUTE, @e)": 'CAST(EXTRACT(MINUTE FROM "e") AS INTEGER)',
            "DATEPART(SECOND, @e)": 'CAST(floor(EXTRACT(SECOND FROM "e")) AS INTEGER)',
            # DATEFIRST 7 (us_english): Sunday is 1.
            "DATEPART(WEEKDAY, @d)": '(CAST(EXTRACT(DOW FROM "d") AS INTEGER) + 1)',
            # Week 1 holds January 1st; weeks start on Sunday.
            "DATEPART(WEEK, @d)": (
                "(CAST(EXTRACT(DOY FROM \"d\") + EXTRACT(DOW FROM date_trunc('year', "
                'CAST("d" AS TIMESTAMP))) - 1 AS INTEGER) / 7 + 1)'
            ),
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(expression(source), expected)

    def test_datename_uses_english_names(self):
        self.assertEqual(expression("DATENAME(MONTH, @d)"), "to_char(\"d\", 'FMMonth')")
        self.assertEqual(expression("DATENAME(WEEKDAY, @d)"), "to_char(\"d\", 'FMDay')")
        self.assertEqual(
            expression("DATENAME(YEAR, @d)"), 'CAST(CAST(EXTRACT(YEAR FROM "d") AS INTEGER) AS TEXT)'
        )

    def test_rejects_unsupported_date_part(self):
        with self.assertRaisesRegex(TranspileError, "Parte de data não suportada em DATEADD: NANOSECOND"):
            expression("DATEADD(NANOSECOND, 1, @e)")
        with self.assertRaisesRegex(TranspileError, "Parte de data não suportada em DATEPART: TZOFFSET"):
            expression("DATEPART(TZOFFSET, @e)")


class DateLiteralTests(unittest.TestCase):
    def test_string_literal_dates_are_typed_as_timestamp(self):
        # An untyped literal is ambiguous in PostgreSQL; T-SQL reads it as DATETIME.
        cases = {
            "DATEADD(DAY, 1, '2024-01-01')": "(CAST('2024-01-01' AS TIMESTAMP) + 1 * INTERVAL '1 day')",
            "YEAR('2024-01-01')": "CAST(EXTRACT(YEAR FROM CAST('2024-01-01' AS TIMESTAMP)) AS INTEGER)",
            "DATENAME(MONTH, '2024-01-01')": "to_char(CAST('2024-01-01' AS TIMESTAMP), 'FMMonth')",
            "FORMAT('2024-01-01', 'dd/MM/yyyy')": "to_char(CAST('2024-01-01' AS TIMESTAMP), 'DD/MM/YYYY')",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(expression(source), expected)

    def test_dateadd_of_literal_is_inferred_as_timestamp(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.p AS BEGIN SELECT DATEADD(DAY, 1, '2024-01-01') AS d; END"
        )

        self.assertIn('RETURNS TABLE ("d" TIMESTAMP)', converted)


class DateConstructionTests(unittest.TestCase):
    def test_datefromparts_eomonth_and_utc_now(self):
        self.assertEqual(expression("DATEFROMPARTS(YEAR(@d), 1, 1)"), 'make_date(CAST(EXTRACT(YEAR FROM "d") AS INTEGER), 1, 1)')
        self.assertEqual(
            expression("EOMONTH(@d)"),
            "CAST(date_trunc('month', CAST(\"d\" AS TIMESTAMP)) + INTERVAL '1 month - 1 day' AS DATE)",
        )
        self.assertEqual(
            expression("EOMONTH(@d, @n)"),
            "CAST(date_trunc('month', CAST(\"d\" AS TIMESTAMP)) + (\"n\" + 1) * INTERVAL '1 month'"
            " - INTERVAL '1 day' AS DATE)",
        )
        self.assertEqual(expression("GETUTCDATE()"), "(now() AT TIME ZONE 'UTC')")

    def test_format_translates_date_pattern(self):
        self.assertEqual(expression("FORMAT(@d, 'dd/MM/yyyy')"), "to_char(\"d\", 'DD/MM/YYYY')")
        self.assertEqual(
            expression("FORMAT(@e, 'yyyy-MM-dd HH:mm:ss')"), "to_char(\"e\", 'YYYY-MM-DD HH24:MI:SS')"
        )

    def test_rejects_format_outside_supported_date_patterns(self):
        for source in ("FORMAT(@n, 'N2')", "FORMAT(@d, 'dd/MM/yyyy', 'pt-BR')", "FORMAT(@d, @n)"):
            with self.subTest(source=source), self.assertRaisesRegex(TranspileError, "FORMAT"):
                expression(source)


class ConvertStyleTests(unittest.TestCase):
    def convert(self, expression: str) -> str:
        converted = transpile_sql(
            "CREATE FUNCTION dbo.f(@d DATE, @t DATETIME, @u DATETIME2, @v DATETIME2(3)) "
            f"RETURNS VARCHAR(40) AS BEGIN RETURN {expression}; END"
        )
        return converted.split("\nSELECT ", 1)[1].split("\n$function$", 1)[0]

    def test_date_styles_by_source_type(self):
        cases = {
            "CONVERT(VARCHAR(10), @d, 120)": "CAST(to_char(\"d\", 'YYYY-MM-DD') AS VARCHAR(10))",
            "CONVERT(VARCHAR(30), @d, 121)": "CAST(to_char(\"d\", 'YYYY-MM-DD') AS VARCHAR(30))",
            "CONVERT(VARCHAR(19), @t, 120)": "CAST(to_char(\"t\", 'YYYY-MM-DD HH24:MI:SS') AS VARCHAR(19))",
            # DATETIME ticks are 1/300 s; SQL Server rounds them to milliseconds.
            "CONVERT(VARCHAR(30), @t, 121)": (
                "CAST(to_char(\"t\" + INTERVAL '500 microseconds', 'YYYY-MM-DD HH24:MI:SS.MS') AS VARCHAR(30))"
            ),
            # DATETIME2 shows 7 fraction digits; PostgreSQL keeps 6 (ADR 0007).
            "CONVERT(VARCHAR(30), @u, 121)": "CAST(to_char(\"u\", 'YYYY-MM-DD HH24:MI:SS.US') || '0' AS VARCHAR(30))",
            "CONVERT(VARCHAR(30), @v, 121)": "CAST(to_char(\"v\", 'YYYY-MM-DD HH24:MI:SS.FF3') AS VARCHAR(30))",
            "CONVERT(NVARCHAR, @d, 103)": "CAST(to_char(\"d\", 'DD/MM/YYYY') AS VARCHAR(30))",
            "CONVERT(CHAR(8), @t, 112)": "CAST(to_char(\"t\", 'YYYYMMDD') AS CHAR(8))",
            "CONVERT(VARCHAR(10), @t, 23)": "CAST(to_char(\"t\", 'YYYY-MM-DD') AS VARCHAR(10))",
            "CONVERT(VARCHAR(10), CAST(@t AS DATE), 120)": "CAST(to_char(CAST(\"t\" AS DATE), 'YYYY-MM-DD') AS VARCHAR(10))",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(self.convert(source), expected)

    def test_rejects_unknown_style_type_or_target(self):
        cases = {
            "CONVERT(VARCHAR(10), @d, 101)": "Estilo de CONVERT não suportado: 101",
            "CONVERT(VARCHAR(10), @d + 1, 120)": "tipo de origem conhecido",
            "CONVERT(INT, @d, 120)": "CONVERT com estilo só é suportado para texto",
        }
        for source, message in cases.items():
            with self.subTest(source=source), self.assertRaisesRegex(TranspileError, message):
                self.convert(source)


class DateFunctionsInProceduresTests(unittest.TestCase):
    def test_date_functions_are_builtins_not_dependencies(self):
        source_object = read_source_object(
            "CREATE PROCEDURE dbo.p @d DATE AS BEGIN "
            "SELECT DATEDIFF(DAY, P.DataPedido, @d) AS dias, DATENAME(WEEKDAY, P.DataPedido) AS dia "
            "FROM dbo.Pedidos P INNER JOIN dbo.Clientes C ON C.Id = P.ClienteID; END"
        )

        self.assertEqual(
            {dependency.name for dependency in source_object.dependencies}, {"Pedidos", "Clientes"}
        )

    def test_result_columns_infer_date_function_types(self):
        converted = transpile_sql(
            "CREATE PROCEDURE dbo.p @d DATE AS BEGIN "
            "SELECT DATEADD(DAY, 1, @d) AS proximo, DATEDIFF(DAY, @d, @d) AS dias, "
            "DATENAME(MONTH, @d) AS mes, EOMONTH(@d) AS fim, YEAR(@d) AS ano, "
            "FORMAT(@d, 'dd/MM/yyyy') AS texto; END"
        )

        self.assertIn(
            'RETURNS TABLE ("proximo" DATE, "dias" INTEGER, "mes" TEXT, "fim" DATE, '
            '"ano" INTEGER, "texto" TEXT)',
            converted,
        )


if __name__ == "__main__":
    unittest.main()
