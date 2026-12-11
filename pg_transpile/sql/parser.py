"""Recursive-descent parser for a small, explicit T-SQL subset."""

from . import ast
from .errors import TranspileError
from .lexer import Token, TokenKind, tokenize


_STRUCTURAL_KEYWORDS = {
    "ALTER", "AS", "BEGIN", "CREATE", "DECLARE", "ELSE", "END", "FROM", "FUNCTION", "IF", "NOT",
    "NULL", "OR", "PROCEDURE", "RETURN", "RETURNS", "SELECT", "SET", "VIEW", "WHERE",
}


class Parser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = tokenize(source)
        self.index = 0

    def parse(self) -> ast.Definition:
        definition = None
        self._expect("CREATE")
        if self._match("OR"):
            token = self._previous()
            if self._match("ALTER"):
                self._fail("CREATE OR ALTER ainda não é suportado", token)
            self._fail("Esperado ALTER após CREATE OR", token)
        kind = self._advance()
        if kind.text.upper() == "FUNCTION":
            definition = self._parse_function()
        elif kind.text.upper() == "VIEW":
            definition = self._parse_view()
        elif kind.text.upper() == "PROCEDURE":
            definition = self._parse_procedure()
        else:
            self._fail("Esperado FUNCTION, VIEW ou PROCEDURE", kind)
        self._match(";")
        self._expect_kind(TokenKind.EOF, "Há sintaxe adicional após a definição")
        return definition

    def _parse_function(self) -> ast.FunctionDefinition:
        name = self._parse_identifier()
        parameters = self._parse_parameters(required=True)
        self._validate_parameters(parameters)
        self._expect("RETURNS")
        return_type = self._parse_data_type()
        self._expect("AS")
        self._expect("BEGIN")
        declarations = []
        while self._match("DECLARE"):
            variable = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após DECLARE")
            data_type = self._parse_data_type()
            declarations.append(ast.Parameter(variable.text, data_type, variable.start))
            self._expect(";")
        self._validate_parameters((*parameters, *declarations))
        statements = []
        while self._current().text.upper() != "END":
            statements.append(self._parse_function_statement())
        self._expect("END")
        if not statements or not isinstance(statements[-1], ast.Return):
            self._fail("Function deve terminar com RETURN")
        return ast.FunctionDefinition(name, parameters, return_type, tuple(declarations), tuple(statements))

    def _parse_function_statement(self) -> ast.FunctionStatement:
        if self._match("RETURN"):
            value = self._parse_expression()
            self._match(";")
            return ast.Return(value)
        if self._match("SET"):
            target = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após SET")
            self._expect("=")
            value = self._parse_expression()
            self._expect(";")
            return ast.Assignment(ast.ParameterReference(target.text, target.start), value)
        if self._match("IF"):
            return self._parse_conditional()
        self._fail("Comando de Function não suportado")

    def _parse_conditional(self) -> ast.Conditional:
        condition = self._parse_expression()
        then_statements = (self._parse_function_statement(),)
        else_statements = ()
        if self._match("ELSE"):
            if self._match("IF"):
                else_statements = (self._parse_conditional(),)
            else:
                else_statements = (self._parse_function_statement(),)
        return ast.Conditional(condition, then_statements, else_statements)

    def _parse_view(self) -> ast.ViewDefinition:
        name = self._parse_identifier()
        self._expect("AS")
        return ast.ViewDefinition(name, self._parse_select())

    def _parse_procedure(self) -> ast.ProcedureDefinition:
        name = self._parse_identifier()
        parameters = self._parse_parameters(required=False)
        self._validate_parameters(parameters)
        self._expect("AS")
        self._expect("BEGIN")
        if not self._match("END"):
            self._fail("Corpo de Procedure com comandos ainda não é suportado")
        return ast.ProcedureDefinition(name, parameters)

    def _parse_parameters(self, required: bool) -> tuple[ast.Parameter, ...]:
        if not self._match("("):
            if required:
                self._fail("Esperada lista de parâmetros entre parênteses")
            if self._current().kind is not TokenKind.PARAMETER:
                return ()
            parameters = []
            while self._current().kind is TokenKind.PARAMETER:
                token = self._advance()
                parameters.append(ast.Parameter(token.text, self._parse_data_type(), token.start))
                if not self._match(","):
                    break
            return tuple(parameters)
        parameters = []
        if not self._match(")"):
            while True:
                token = self._expect_kind(TokenKind.PARAMETER, "Esperado parâmetro T-SQL")
                data_type = self._parse_data_type()
                parameters.append(ast.Parameter(token.text, data_type, token.start))
                if self._match(")"):
                    break
                self._expect(",")
        return tuple(parameters)

    def _validate_parameters(self, parameters: tuple[ast.Parameter, ...]) -> None:
        seen: set[str] = set()
        for parameter in parameters:
            normalized = parameter.name.casefold()
            if normalized in seen:
                self._fail(
                    f"Parâmetro duplicado: @{parameter.name}",
                    Token(TokenKind.PARAMETER, parameter.name, parameter.position, parameter.position),
                )
            seen.add(normalized)

    def _parse_data_type(self) -> ast.DataType:
        token = self._current()
        if token.kind not in {TokenKind.IDENTIFIER, TokenKind.KEYWORD}:
            self._fail("Esperado tipo de dado", token)
        self._advance()
        arguments: list[int] = []
        if self._match("("):
            while True:
                number = self._expect_kind(TokenKind.NUMBER, "Esperado tamanho numérico do tipo")
                if "." in number.text:
                    self._fail("Precisão de tipo deve ser inteira", number)
                arguments.append(int(number.text))
                if self._match(")"):
                    break
                self._expect(",")
        return ast.DataType(token.text.upper(), tuple(arguments), token.start)

    def _parse_select(self) -> ast.SelectStatement:
        self._expect("SELECT")
        items = []
        while True:
            expression = self._parse_expression()
            alias = None
            if self._match("AS"):
                alias = self._parse_identifier_part().text
            items.append(ast.SelectItem(expression, alias))
            if not self._match(","):
                break

        source = None
        if self._match("FROM"):
            source = self._parse_identifier()
        predicate = None
        if self._match("WHERE"):
            predicate = self._parse_expression()
        return ast.SelectStatement(tuple(items), source, predicate)

    def _parse_expression(self, minimum_precedence: int = 1) -> ast.Expression:
        left = self._parse_primary()
        while True:
            operator = self._current().text.upper()
            precedence = ast.BINARY_PRECEDENCE.get(operator, 0)
            if precedence < minimum_precedence:
                return left
            self._advance()
            right = self._parse_expression(precedence + 1)
            left = ast.BinaryExpression(left, operator, right)

    def _parse_primary(self) -> ast.Expression:
        token = self._current()
        upper = token.text.upper()
        if upper == "NOT":
            self._advance()
            return ast.UnaryExpression(upper, self._parse_expression(3))
        if upper in {"+", "-"}:
            self._advance()
            return ast.UnaryExpression(upper, self._parse_primary())
        if token.kind is TokenKind.NUMBER:
            self._advance()
            return ast.Literal(token.text)
        if token.kind is TokenKind.STRING:
            self._advance()
            return ast.Literal("'" + token.text + "'")
        if token.kind is TokenKind.PARAMETER:
            self._advance()
            return ast.ParameterReference(token.text, token.start)
        if upper == "NULL":
            self._advance()
            return ast.Literal(upper)
        if self._match("("):
            expression = self._parse_expression()
            self._expect(")")
            return expression
        if self._match("*"):
            return ast.Wildcard()
        if token.kind in {TokenKind.IDENTIFIER, TokenKind.QUOTED_IDENTIFIER} or (
            token.kind is TokenKind.KEYWORD and upper not in _STRUCTURAL_KEYWORDS
        ):
            parts = [self._parse_identifier_part().text]
            while self._match("."):
                if self._match("*"):
                    return ast.Wildcard(ast.Identifier(tuple(parts), token.start))
                parts.append(self._parse_identifier_part().text)
            name = ast.Identifier(tuple(parts), token.start)
            if self._match("("):
                arguments = []
                if not self._match(")"):
                    while True:
                        arguments.append(self._parse_expression())
                        if self._match(")"):
                            break
                        self._expect(",")
                return ast.FunctionCall(name, tuple(arguments), token.start)
            return name
        self._fail("Expressão não suportada", token)

    def _parse_identifier(self) -> ast.Identifier:
        first = self._parse_identifier_part()
        parts = [first.text]
        while self._match("."):
            parts.append(self._parse_identifier_part().text)
        return ast.Identifier(tuple(parts), first.start)

    def _parse_identifier_part(self) -> Token:
        token = self._current()
        if token.kind not in {TokenKind.IDENTIFIER, TokenKind.QUOTED_IDENTIFIER} and not (
            token.kind is TokenKind.KEYWORD and token.text.upper() not in _STRUCTURAL_KEYWORDS
        ):
            self._fail("Esperado identificador", token)
        return self._advance()

    def _expect(self, text: str) -> Token:
        if not self._match(text):
            self._fail(f"Esperado {text}")
        return self._previous()

    def _match(self, text: str) -> bool:
        if self._current().text.upper() != text.upper():
            return False
        self._advance()
        return True

    def _expect_kind(self, kind: TokenKind, message: str) -> Token:
        if self._current().kind is not kind:
            self._fail(message)
        return self._advance()

    def _current(self) -> Token:
        return self.tokens[self.index]

    def _previous(self) -> Token:
        return self.tokens[self.index - 1]

    def _advance(self) -> Token:
        token = self._current()
        if token.kind is not TokenKind.EOF:
            self.index += 1
        return token

    def _fail(self, message: str, token: Token | None = None) -> None:
        current = token or self._current()
        raise TranspileError(message, self.source, current.start)


def parse(source: str) -> ast.Definition:
    return Parser(source).parse()
