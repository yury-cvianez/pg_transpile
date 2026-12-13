import unittest
from io import StringIO

from pg_transpile.migration_run import ObjectKind
from pg_transpile.selection import ConsoleSelector


def select(names, responses, size=(100, 30), existing_count=0):
    responses = iter(responses)
    output = StringIO()
    selector = ConsoleSelector(lambda _prompt: next(responses), output, terminal_size=lambda: size)
    return selector.select(ObjectKind.PROCEDURE, names, existing_count), output.getvalue()


class ConsoleSelectorTests(unittest.TestCase):
    names = ("usp_Fechamento", "usp_ValidarPedido", "usp_FechamentoMensal", "usp_Clientes")

    def test_reports_objects_omitted_because_they_exist_in_the_destination(self):
        selected, output = select(self.names, ("1", ""), existing_count=3)

        self.assertEqual(selected, ("usp_Fechamento",))
        self.assertIn("3 já existem no destino e não são listadas", output)

    def test_lists_normally_when_nothing_exists_in_the_destination(self):
        _selected, output = select(self.names, ("",))

        self.assertNotIn("já exist", output)

    def test_all_existing_ends_without_a_prompt(self):
        selected, output = select((), (), existing_count=2)

        self.assertEqual(selected, ())
        self.assertIn("Todas as 2 Procedures já existem no destino.", output)
        self.assertIn("A única Procedure já existe no destino.", select((), (), existing_count=1)[1])

    def test_filter_then_mark_all_visible_selects_only_matching_names(self):
        selected, output = select(self.names, ("/fECHA", "*", "/", ""))

        self.assertEqual(selected, ("usp_Fechamento", "usp_FechamentoMensal"))
        self.assertIn("→ 2 selecionadas", output)

    def test_numbers_keep_their_list_position_under_a_filter_and_can_be_unmarked(self):
        selected, output = select(self.names, ("1-4", "/pedido", "-2", "/", ""))

        self.assertEqual(selected, ("usp_Fechamento", "usp_FechamentoMensal", "usp_Clientes"))
        filtered = output.split("filtro 'pedido'")[1].split("\n")[1]
        self.assertIn("2 [x] usp_ValidarPedido", filtered)

    def test_two_hundred_procedures_are_paginated_in_columns_and_all_can_be_selected(self):
        names = tuple(f"usp_Proc{number:03}" for number in range(1, 201))

        selected, output = select(names, (">", ">", "*", ""), size=(80, 16))

        self.assertEqual(selected, names)
        first_page = output.split("Página 1/")[0]
        self.assertIn("1 [ ] usp_Proc001", first_page)
        self.assertNotIn("usp_Proc200", first_page)
        self.assertTrue(all(len(line) <= 80 for line in output.splitlines()))
        self.assertIn("Página 3/", output)

    def test_one_long_name_does_not_widen_every_column(self):
        names = tuple(f"usp_Proc{number:03}" for number in range(1, 41)) + ("usp_" + "x" * 60,)

        _selected, output = select(names, ("",), size=(80, 16))

        self.assertRegex(output, r"1 \[ \] usp_Proc001 +11 \[ \] usp_Proc011")

    def test_invalid_commands_reprompt_without_changing_the_selection(self):
        for invalid in ("4-2", "1-9", "x", "1-2-3", "-", "todos"):
            with self.subTest(invalid=invalid):
                selected, output = select(self.names, ("2", invalid, ""))

                self.assertEqual(selected, ("usp_ValidarPedido",))
                self.assertIn("Comando inválido.", output)

    def test_turning_past_the_last_page_is_reported(self):
        selected, output = select(self.names, (">", ""))

        self.assertEqual(selected, ())
        self.assertIn("Não há outra página.", output)
        self.assertIn("→ nenhuma selecionada", output)

    def test_long_names_are_truncated_to_the_terminal_width(self):
        names = ("usp_" + "x" * 200,)

        selected, output = select(names, ("1", ""), size=(40, 20))

        self.assertEqual(selected, names)
        self.assertTrue(all(len(line) <= 40 for line in output.splitlines() if "usp_" in line))
        self.assertIn("…", output)


if __name__ == "__main__":
    unittest.main()
