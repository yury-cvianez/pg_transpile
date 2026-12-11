"""Recursive-descent parser for a small, explicit T-SQL subset."""

from . import ast
from .errors import TranspileError
from .lexer import Token, TokenKind, tokenize


_STRUCTURAL_KEYWORDS = {
    "ALTER", "AS", "BEGIN", "CASE", "CREATE", "DECLARE", "DELETE", "ELSE", "END",
    "FROM", "FUNCTION", "GROUP", "BY", "ORDER", "OVER", "ASC", "DESC", "BETWEEN",
    "IF", "INNER", "INSERT", "INTO", "JOIN", "LEFT", "NOT",
    "NULL", "ON", "OR", "PROCEDURE", "RETURN", "RETURNS", "SELECT", "SET", "THEN",
    "UPDATE", "VALUES", "VIEW", "WHEN", "WHERE",
}


class Parser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = tokenize(source)
        self.index = 0
        self._inside_procedure = False
        self._row_count_readable = False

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
        self._match("GO")
        self._expect_kind(TokenKind.EOF, "Há sintaxe adicional após a definição")
        return definition

    def _parse_function(self) -> ast.FunctionDefinition:
        name = self._parse_identifier()
        parameters = self._parse_parameters(required=True)
        self._validate_parameters(parameters)
        for parameter in parameters:
            if parameter.output:
                self._fail(
                    "Parâmetro OUTPUT em Function não é suportado",
                    Token(TokenKind.PARAMETER, parameter.name, parameter.position, parameter.position),
                )
        self._expect("RETURNS")
        return_type = self._parse_data_type()
        self._expect("AS")
        self._expect("BEGIN")
        declarations = list(self._parse_declarations())
        statements = self._parse_block()
        self._expect("END")
        declarations.extend(self._statement_declarations(statements))
        self._validate_declarations(parameters, tuple(declarations))
        if not self._statements_guarantee_return(statements):
            self._fail("Function deve terminar com RETURN")
        return ast.FunctionDefinition(
            name, parameters, return_type, tuple(declarations), tuple(statements)
        )

    def _parse_block(self) -> list[ast.Statement]:
        """Parse statements up to END, each knowing the statement before it."""
        statements: list[ast.Statement] = []
        while self._current().text.upper() != "END":
            statements.append(self._parse_statement(statements[-1] if statements else None))
        return statements

    def _parse_statement(self, preceding: ast.Statement | None = None) -> ast.Statement:
        keyword = self._current().text.upper()
        row_count_readable = isinstance(preceding, ast.ROW_AFFECTING_STATEMENTS)
        if keyword in {"INSERT", "UPDATE", "DELETE"} and not self._inside_procedure:
            self._fail("DML em Function não é suportado")
        if self._match("DECLARE"):
            return ast.Declaration(self._parse_declaration_variables())
        if self._match("RETURN"):
            if self._inside_procedure:
                if not self._match(";") and self._current().text.upper() != "END":
                    self._fail("RETURN com valor em Procedure não é suportado")
                return ast.Return(None)
            value = self._parse_expression()
            self._match(";")
            return ast.Return(value)
        if self._match("SET"):
            if self._match("NOCOUNT"):
                if not (self._match("ON") or self._match("OFF")):
                    self._fail("SET NOCOUNT exige ON ou OFF")
                self._match(";")
                return ast.NoOp()
            target = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após SET")
            self._expect("=")
            value = self._parse_row_count_reader(row_count_readable)
            self._expect(";")
            return ast.Assignment(ast.ParameterReference(target.text, target.start), value)
        if self._match("IF"):
            return self._parse_conditional(row_count_readable)
        if self._match("THROW"):
            error_number = self._expect_kind(
                TokenKind.NUMBER, "THROW exige número de erro constante suportado"
            )
            if "." in error_number.text:
                self._fail("Número do THROW deve ser inteiro", error_number)
            self._expect(",")
            message = self._parse_expression()
            self._expect(",")
            state = self._expect_kind(TokenKind.NUMBER, "THROW exige estado inteiro")
            if "." in state.text:
                self._fail("Estado do THROW deve ser inteiro", state)
            self._expect(";")
            return ast.Throw(int(error_number.text), message, int(state.text))
        if self._match("CREATE"):
            self._expect("TABLE")
            table = self._parse_identifier()
            if (
                len(table.parts) != 1
                or not table.parts[0].startswith("#")
                or table.parts[0].startswith("##")
            ):
                self._fail("Somente CREATE TABLE de tabela temporária é suportado")
            self._expect("(")
            columns = []
            while True:
                column = self._parse_identifier()
                data_type = self._parse_data_type()
                nullable = True
                if self._match("NOT"):
                    self._expect("NULL")
                    nullable = False
                else:
                    self._match("NULL")
                columns.append(ast.ColumnDefinition(column, data_type, nullable))
                if self._match(")"):
                    break
                self._expect(",")
            self._expect(";")
            return ast.CreateTempTable(table, tuple(columns))
        if self._match("DROP"):
            self._expect("TABLE")
            table = self._parse_identifier()
            self._expect(";")
            return ast.DropTable(table)
        if (
            keyword == "SELECT"
            and self._peek(1).kind is TokenKind.PARAMETER
            and self._peek(2).text == "="
        ):
            targets: list[ast.ParameterReference] = []
            query = self._parse_select(allow_order_by=True, assignment_targets=targets)
            self._expect(";")
            target_names = {target.name.casefold() for target in targets}
            for item in query.items:
                reference = self._find_parameter_reference(item.expression, target_names)
                if reference is not None:
                    # T-SQL applies each assignment per row, left to right; the
                    # single-pass PostgreSQL query would read the old value.
                    self._fail(
                        f"SELECT de atribuição que lê a própria variável @{reference.name} "
                        "não é suportado",
                        Token(TokenKind.PARAMETER, reference.name, reference.position, reference.position),
                    )
            return ast.SelectAssignment(tuple(targets), query)
        if self._current().text.upper() in {"SELECT", "WITH"}:
            query = self._parse_select(allow_order_by=True)
            self._expect(";")
            return ast.Query(query)
        if self._match("INSERT"):
            self._expect("INTO")
            table = self._parse_identifier()
            columns = self._parse_identifier_list() if self._current().text == "(" else ()
            values = ()
            query = None
            if self._match("VALUES"):
                values = self._parse_expression_list()
            elif self._current().text.upper() in {"SELECT", "WITH"}:
                query = self._parse_select(allow_order_by=True)
            else:
                self._fail("Esperado VALUES ou SELECT após INSERT")
            self._expect(";")
            if query is None and len(columns) != len(values):
                self._fail("INSERT deve ter a mesma quantidade de colunas e valores")
            if query is not None and columns and len(columns) != len(query.items):
                self._fail("INSERT e SELECT devem ter a mesma quantidade de colunas")
            return ast.Insert(table, columns, values, query)
        if self._match("UPDATE"):
            table = self._parse_identifier()
            self._expect("SET")
            assignments = []
            while True:
                column = self._parse_identifier()
                self._expect("=")
                assignments.append((column, self._parse_expression()))
                if not self._match(","):
                    break
            predicate = self._parse_expression() if self._match("WHERE") else None
            self._expect(";")
            return ast.Update(table, tuple(assignments), predicate)
        if self._match("DELETE"):
            self._expect("FROM")
            table = self._parse_identifier()
            predicate = self._parse_expression() if self._match("WHERE") else None
            self._expect(";")
            return ast.Delete(table, predicate)
        self._fail("Comando ainda não é suportado")

    def _parse_row_count_reader(self, row_count_readable: bool) -> ast.Expression:
        """Parse an expression that may read @@ROWCOUNT of the preceding statement."""
        self._row_count_readable = row_count_readable
        try:
            return self._parse_expression()
        finally:
            self._row_count_readable = False

    def _parse_conditional(self, row_count_readable: bool = False) -> ast.Conditional:
        condition = self._parse_row_count_reader(row_count_readable)
        then_statements = self._parse_statement_body()
        else_statements = ()
        if self._match("ELSE"):
            if self._match("IF"):
                else_statements = (self._parse_conditional(),)
            else:
                else_statements = self._parse_statement_body()
        return ast.Conditional(condition, then_statements, else_statements)

    def _parse_statement_body(self) -> tuple[ast.Statement, ...]:
        if not self._match("BEGIN"):
            return (self._parse_statement(),)
        statements = self._parse_block()
        self._expect("END")
        self._match(";")
        return tuple(statements)

    def _parse_declarations(self) -> tuple[ast.LocalVariable, ...]:
        declarations = []
        while self._match("DECLARE"):
            declarations.extend(self._parse_declaration_variables())
        return tuple(declarations)

    def _parse_declaration_variables(self) -> tuple[ast.LocalVariable, ...]:
        declarations = []
        while True:
            variable = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após DECLARE")
            data_type = self._parse_data_type()
            declarations.append(ast.LocalVariable(variable.text, data_type, variable.start))
            if not self._match(","):
                break
        self._expect(";")
        return tuple(declarations)

    def _statement_declarations(
        self, statements: list[ast.Statement] | tuple[ast.Statement, ...]
    ) -> tuple[ast.LocalVariable, ...]:
        declarations = []
        for statement in statements:
            if isinstance(statement, ast.Declaration):
                declarations.extend(statement.variables)
            elif isinstance(statement, ast.Conditional):
                declarations.extend(self._statement_declarations(statement.then_statements))
                declarations.extend(self._statement_declarations(statement.else_statements))
        return tuple(declarations)

    def _contains_statement(self, statements, kind: type) -> bool:
        return any(
            isinstance(statement, kind)
            or isinstance(statement, ast.Conditional)
            and (
                self._contains_statement(statement.then_statements, kind)
                or self._contains_statement(statement.else_statements, kind)
            )
            for statement in statements
        )

    def _find_parameter_reference(
        self, expression: ast.Expression, names: set[str]
    ) -> ast.ParameterReference | None:
        if isinstance(expression, ast.ParameterReference):
            return expression if expression.name.casefold() in names else None
        if isinstance(expression, ast.UnaryExpression):
            children = (expression.operand,)
        elif isinstance(expression, ast.BinaryExpression):
            children = (expression.left, expression.right)
        elif isinstance(expression, ast.BetweenExpression):
            children = (expression.expression, expression.lower, expression.upper)
        elif isinstance(expression, ast.InExpression):
            children = (expression.expression, *expression.values)
        elif isinstance(expression, ast.IsNull):
            children = (expression.expression,)
        elif isinstance(expression, ast.FunctionCall):
            children = expression.arguments
        elif isinstance(expression, ast.CaseExpression):
            children = (
                expression.operand,
                *(part for branch in expression.branches for part in branch),
                expression.else_expression,
            )
        else:
            children = ()
        for child in children:
            found = self._find_parameter_reference(child, names)
            if found is not None:
                return found
        return None

    def _validate_declarations(
        self,
        parameters: tuple[ast.Parameter, ...],
        declarations: tuple[ast.LocalVariable, ...],
    ) -> None:
        seen = {parameter.name.casefold() for parameter in parameters}
        for declaration in declarations:
            normalized = declaration.name.casefold()
            if normalized in seen:
                token = Token(
                    TokenKind.PARAMETER,
                    declaration.name,
                    declaration.position,
                    declaration.position,
                )
                self._fail(f"Variável local duplicada ou conflitante: @{declaration.name}", token)
            seen.add(normalized)

    def _statements_guarantee_return(
        self, statements: list[ast.Statement] | tuple[ast.Statement, ...]
    ) -> bool:
        return any(
            isinstance(statement, ast.Return)
            or isinstance(statement, ast.Conditional)
            and bool(statement.else_statements)
            and self._statements_guarantee_return(statement.then_statements)
            and self._statements_guarantee_return(statement.else_statements)
            for statement in statements
        )

    def _parse_identifier_list(self) -> tuple[ast.Identifier, ...]:
        self._expect("(")
        identifiers = [self._parse_identifier()]
        while self._match(","):
            identifiers.append(self._parse_identifier())
        self._expect(")")
        return tuple(identifiers)

    def _parse_expression_list(self) -> tuple[ast.Expression, ...]:
        self._expect("(")
        expressions = [self._parse_expression()]
        while self._match(","):
            expressions.append(self._parse_expression())
        self._expect(")")
        return tuple(expressions)

    def _parse_view(self) -> ast.ViewDefinition:
        name = self._parse_identifier()
        self._expect("AS")
        query = self._parse_select()
        self._validate_query_qualifiers(query)
        return ast.ViewDefinition(name, query)

    def _parse_procedure(self) -> ast.ProcedureDefinition:
        name = self._parse_identifier()
        parameters = self._parse_parameters(required=False)
        self._validate_parameters(parameters)
        self._expect("AS")
        self._expect("BEGIN")
        declarations = list(self._parse_declarations())
        self._inside_procedure = True
        statements = self._parse_block()
        self._expect("END")
        self._inside_procedure = False
        if self._contains_statement(statements, ast.Return) and self._contains_statement(
            statements, ast.CreateTempTable
        ):
            # T-SQL drops #tables when the Procedure exits; an early RETURN
            # would skip the explicit DROP in PostgreSQL.
            self._fail("RETURN em Procedure que cria tabela temporária não é suportado")
        declarations.extend(self._statement_declarations(statements))
        self._validate_declarations(parameters, tuple(declarations))
        return ast.ProcedureDefinition(name, parameters, tuple(declarations), tuple(statements))

    def _validate_query_qualifiers(
        self,
        query: ast.SelectStatement,
        available_ctes: set[str] | None = None,
    ) -> None:
        known_ctes = set(available_ctes or ())
        for cte in query.ctes:
            cte_name = cte.name.parts[-1].casefold()
            if cte_name in known_ctes:
                self._fail(f"CTE duplicada: {cte.name.parts[-1]}")
            self._validate_query_qualifiers(cte.query, known_ctes)
            known_ctes.add(cte_name)

        tables = tuple(
            table
            for table in (query.source, *(join.table for join in query.joins))
            if table is not None
        )
        qualifiers: set[str] = set()
        for table in tables:
            qualifier = (table.alias or table.name.parts[-1]).casefold()
            if qualifier in qualifiers:
                self._fail(f"Alias de tabela duplicado: {qualifier}")
            qualifiers.add(qualifier)
            if table.alias is None:
                qualifiers.add(".".join(table.name.parts).casefold())
        qualifiers.update(known_ctes)

        expressions = [item.expression for item in query.items]
        expressions.extend(query.group_by)
        expressions.extend(join.condition for join in query.joins)
        if query.predicate is not None:
            expressions.append(query.predicate)
        for expression in expressions:
            self._validate_expression_qualifiers(expression, qualifiers)

    def _validate_expression_qualifiers(
        self, expression: ast.Expression, qualifiers: set[str]
    ) -> None:
        if isinstance(expression, ast.Identifier) and len(expression.parts) in {2, 3}:
            qualifier = ".".join(expression.parts[:-1]).casefold()
            if qualifier not in qualifiers:
                token = Token(
                    TokenKind.IDENTIFIER,
                    expression.parts[0],
                    expression.position,
                    expression.position,
                )
                self._fail(f"Alias de tabela não declarado: {expression.parts[0]}", token)
        elif isinstance(expression, ast.Wildcard) and expression.qualifier is not None:
            qualifier_parts = expression.qualifier.parts
            qualifier = ".".join(qualifier_parts).casefold()
            if qualifier not in qualifiers:
                self._fail(f"Alias de tabela não declarado: {'.'.join(qualifier_parts)}")
        elif isinstance(expression, ast.FunctionCall):
            for argument in expression.arguments:
                self._validate_expression_qualifiers(argument, qualifiers)
            if expression.window_order is not None:
                for item in expression.window_order:
                    self._validate_expression_qualifiers(item.expression, qualifiers)
        elif isinstance(expression, ast.BetweenExpression):
            self._validate_expression_qualifiers(expression.expression, qualifiers)
            self._validate_expression_qualifiers(expression.lower, qualifiers)
            self._validate_expression_qualifiers(expression.upper, qualifiers)
        elif isinstance(expression, ast.IsNull):
            self._validate_expression_qualifiers(expression.expression, qualifiers)
        elif isinstance(expression, ast.InExpression):
            self._validate_expression_qualifiers(expression.expression, qualifiers)
            for value in expression.values:
                self._validate_expression_qualifiers(value, qualifiers)
        elif isinstance(expression, ast.CaseExpression):
            if expression.operand is not None:
                self._validate_expression_qualifiers(expression.operand, qualifiers)
            for condition, result in expression.branches:
                self._validate_expression_qualifiers(condition, qualifiers)
                self._validate_expression_qualifiers(result, qualifiers)
            if expression.else_expression is not None:
                self._validate_expression_qualifiers(expression.else_expression, qualifiers)
        elif isinstance(expression, ast.UnaryExpression):
            self._validate_expression_qualifiers(expression.operand, qualifiers)
        elif isinstance(expression, ast.BinaryExpression):
            self._validate_expression_qualifiers(expression.left, qualifiers)
            self._validate_expression_qualifiers(expression.right, qualifiers)

    def _parse_parameters(self, required: bool) -> tuple[ast.Parameter, ...]:
        if not self._match("("):
            if required:
                self._fail("Esperada lista de parâmetros entre parênteses")
            if self._current().kind is not TokenKind.PARAMETER:
                return ()
            parameters = []
            while self._current().kind is TokenKind.PARAMETER:
                token = self._advance()
                data_type = self._parse_data_type()
                parameters.append(
                    ast.Parameter(token.text, data_type, token.start, self._parse_output_mode())
                )
                if not self._match(","):
                    break
            return tuple(parameters)
        parameters = []
        if not self._match(")"):
            while True:
                token = self._expect_kind(TokenKind.PARAMETER, "Esperado parâmetro T-SQL")
                data_type = self._parse_data_type()
                parameters.append(
                    ast.Parameter(token.text, data_type, token.start, self._parse_output_mode())
                )
                if self._match(")"):
                    break
                self._expect(",")
        return tuple(parameters)

    def _parse_output_mode(self) -> bool:
        return self._match("OUTPUT") or self._match("OUT")

    def _validate_parameters(self, parameters: tuple[ast.Parameter, ...]) -> None:
        seen: set[str] = set()
        for parameter in parameters:
            normalized = parameter.name.casefold()
            if normalized in seen:
                self._fail(
                    f"Parâmetro duplicado: @{parameter.name}",
                    Token(
                        TokenKind.PARAMETER,
                        parameter.name,
                        parameter.position,
                        parameter.position,
                    ),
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

    def _parse_select(
        self,
        *,
        allow_order_by: bool = False,
        assignment_targets: list[ast.ParameterReference] | None = None,
    ) -> ast.SelectStatement:
        ctes = []
        if self._match("WITH"):
            while True:
                name = self._parse_identifier()
                if len(name.parts) != 1:
                    self._fail("Nome de CTE deve ser não qualificado")
                columns = (
                    self._parse_identifier_list()
                    if self._current().text == "("
                    else ()
                )
                self._expect("AS")
                self._expect("(")
                query = self._parse_select(allow_order_by=allow_order_by)
                self._expect(")")
                ctes.append(ast.CommonTableExpression(name, query, columns))
                if not self._match(","):
                    break
        self._expect("SELECT")
        items = []
        while True:
            if assignment_targets is not None:
                if not (
                    self._current().kind is TokenKind.PARAMETER and self._peek(1).text == "="
                ):
                    self._fail("SELECT não pode misturar atribuição de variáveis e retorno de dados")
                target = self._advance()
                self._expect("=")
                assignment_targets.append(ast.ParameterReference(target.text, target.start))
            expression = self._parse_expression()
            alias = None
            if self._match("AS"):
                alias = self._parse_identifier_part().text
            items.append(ast.SelectItem(expression, alias))
            if not self._match(","):
                break

        source = None
        joins = []
        if self._match("FROM"):
            source = self._parse_table_reference()
            while self._current().text.upper() in {"INNER", "LEFT", "JOIN"}:
                if self._match("INNER"):
                    kind = "INNER"
                    self._expect("JOIN")
                elif self._match("LEFT"):
                    kind = "LEFT"
                    self._match("OUTER")
                    self._expect("JOIN")
                else:
                    self._expect("JOIN")
                    self._fail("JOIN sem tipo explícito não é suportado")
                table = self._parse_table_reference()
                self._expect("ON")
                joins.append(ast.Join(kind, table, self._parse_expression()))
        predicate = None
        if self._match("WHERE"):
            predicate = self._parse_expression()
        group_by = ()
        if self._match("GROUP"):
            self._expect("BY")
            expressions = [self._parse_expression()]
            while self._match(","):
                expressions.append(self._parse_expression())
            group_by = tuple(expressions)
        order_by = ()
        if self._match("ORDER"):
            if not allow_order_by:
                self._fail("ORDER BY fora de Procedure não é suportado")
            self._expect("BY")
            ordering = []
            while True:
                expression = self._parse_expression()
                direction = None
                if self._match("ASC"):
                    direction = "ASC"
                elif self._match("DESC"):
                    direction = "DESC"
                ordering.append(ast.OrderByItem(expression, direction))
                if not self._match(","):
                    break
            order_by = tuple(ordering)
        return ast.SelectStatement(
            tuple(items), source, tuple(joins), predicate, group_by, order_by, tuple(ctes)
        )

    def _parse_table_reference(self) -> ast.TableReference:
        name = self._parse_identifier()
        alias = None
        if self._match("AS"):
            alias = self._parse_identifier_part().text
        elif self._current().kind in {TokenKind.IDENTIFIER, TokenKind.QUOTED_IDENTIFIER}:
            alias = self._advance().text
        return ast.TableReference(name, alias)

    def _parse_expression(self, minimum_precedence: int = 1) -> ast.Expression:
        left = self._parse_primary()
        while True:
            operator = self._current().text.upper()
            if operator == "BETWEEN" and 3 >= minimum_precedence:
                self._advance()
                lower = self._parse_expression(4)
                self._expect("AND")
                upper = self._parse_expression(4)
                left = ast.BetweenExpression(left, lower, upper)
                continue
            if (
                operator == "IN" or operator == "NOT" and self._peek(1).text.upper() == "IN"
            ) and 3 >= minimum_precedence:
                negated = self._match("NOT")
                self._expect("IN")
                if self._peek(1).text.upper() in {"SELECT", "WITH"}:
                    self._fail("IN com subconsulta não é suportado")
                left = ast.InExpression(left, self._parse_expression_list(), negated)
                continue
            if operator == "IS" and 3 >= minimum_precedence:
                self._advance()
                negated = self._match("NOT")
                self._expect("NULL")
                left = ast.IsNull(left, negated)
                continue
            precedence = ast.BINARY_PRECEDENCE.get(operator, 0)
            if precedence < minimum_precedence:
                return left
            self._advance()
            right = self._parse_expression(precedence + 1)
            left = ast.BinaryExpression(left, operator, right)

    def _parse_primary(self) -> ast.Expression:
        token = self._current()
        upper = token.text.upper()
        if upper == "CASE":
            return self._parse_case_expression()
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
        if token.kind is TokenKind.GLOBAL_VARIABLE:
            if upper != "ROWCOUNT":
                self._fail(f"Variável global @@{token.text} não é suportada", token)
            if not self._row_count_readable:
                self._fail(
                    "@@ROWCOUNT só é suportado em SET ou IF logo após "
                    "INSERT, UPDATE, DELETE ou SELECT de atribuição",
                    token,
                )
            self._advance()
            return ast.RowCount(token.start)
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
                window_order = self._parse_window_order() if self._match("OVER") else None
                return ast.FunctionCall(name, tuple(arguments), token.start, window_order)
            return name
        self._fail("Expressão não suportada", token)

    def _parse_window_order(self) -> tuple[ast.OrderByItem, ...]:
        self._expect("(")
        self._expect("ORDER")
        self._expect("BY")
        items = []
        while True:
            expression = self._parse_expression()
            direction = None
            if self._match("ASC"):
                direction = "ASC"
            elif self._match("DESC"):
                direction = "DESC"
            items.append(ast.OrderByItem(expression, direction))
            if not self._match(","):
                break
        self._expect(")")
        return tuple(items)

    def _parse_case_expression(self) -> ast.CaseExpression:
        self._expect("CASE")
        operand = None if self._current().text.upper() == "WHEN" else self._parse_expression()
        branches = []
        while self._match("WHEN"):
            condition = self._parse_expression()
            self._expect("THEN")
            result = self._parse_expression()
            branches.append((condition, result))
        if not branches:
            self._fail("CASE exige ao menos um ramo WHEN")
        else_expression = None
        if self._match("ELSE"):
            else_expression = self._parse_expression()
        self._expect("END")
        return ast.CaseExpression(operand, tuple(branches), else_expression)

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

    def _peek(self, offset: int) -> Token:
        return self.tokens[min(self.index + offset, len(self.tokens) - 1)]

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
