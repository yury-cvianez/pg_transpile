import unittest

from pg_transpile.sql.lexer import TokenKind, tokenize
from pg_transpile.sql.errors import TranspileError


class SqlLexerTests(unittest.TestCase):
    def test_tokenizes_temporary_table_name(self):
        tokens = tokenize("FROM #Relatorio")

        self.assertEqual(tokens[1].kind, TokenKind.IDENTIFIER)
        self.assertEqual(tokens[1].text, "#Relatorio")

    def test_rejects_parameter_starting_with_hash(self):
        with self.assertRaises(TranspileError):
            tokenize("@#Relatorio")


if __name__ == "__main__":
    unittest.main()
