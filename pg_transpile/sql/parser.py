"""Recursive-descent parser for a small, explicit T-SQL subset."""

import dataclasses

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
_TEXT_TYPES = frozenset({"VARCHAR", "NVARCHAR", "CHAR", "NCHAR"})
_DISTINCT_AGGREGATES = frozenset({"COUNT", "SUM", "AVG", "MIN", "MAX"})
_LOCK_HINTS = frozenset({"UPDLOCK", "HOLDLOCK", "ROWLOCK"})
_SELECT_ITEM_ENDS = frozenset({",", "FROM", "INTO", ";", ")", "END", ""})
_SET_OPERATORS = frozenset({"UNION", "EXCEPT", "INTERSECT"})


class Parser:
    def __init__(self, source: str) -> None:
        self.source = source
        self.tokens = tokenize(source)
        self.index = 0
        self._inside_procedure = False
        # Statement right before the expression being parsed, when that
        # expression may read its effects (@@ROWCOUNT, SCOPE_IDENTITY()).
        self._effects_source: ast.Statement | None = None
        self._cursors: dict[str, ast.DeclareCursor] = {}
        self._fetch_seen = False
        self._catch_depth = 0
        self._try_depth = 0
        self._variable_types: dict[str, ast.DataType] = {}  # declared so far
        # Statements parsed so far in each enclosing block, innermost last.
        self._blocks: list[list[ast.Statement]] = []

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
        self._validate_lock_hints(definition)
        return definition

    def _validate_lock_hints(self, definition: ast.Definition) -> None:
        """UPDLOCK becomes a FOR UPDATE row lock before a statement-level
        SELECT of a Procedure; nowhere else has an equivalent (ADR 0009)."""
        allowed: set[int] = set()
        if isinstance(definition, ast.ProcedureDefinition):
            for statement in ast.all_statements(definition.statements):
                if isinstance(statement, ast.LOCKING_STATEMENTS):
                    select = statement.select
                    for join in select.joins:
                        if join.kind == "LEFT" and join.table.update_lock:
                            self._fail_at(
                                "UPDLOCK em tabela de LEFT JOIN não é suportado",
                                join.table.name.position,
                            )
                    locked = ast.locked_tables(select)
                    if locked and select.ctes:
                        self._fail_at("UPDLOCK em SELECT com WITH não é suportado", locked[0].name.position)
                    if locked and select.top is not None:
                        # The lock would cover every matching row, not just the TOP ones.
                        self._fail_at("UPDLOCK em SELECT com TOP não é suportado", locked[0].name.position)
                    allowed.update(id(table) for table in locked)
        for node in ast.walk(definition):
            if isinstance(node, ast.TableReference) and node.update_lock and id(node) not in allowed:
                self._fail_at(
                    "Dica de tabela UPDLOCK só é suportada em SELECT de comando de Procedure",
                    node.name.position,
                )

    def _parse_function(self) -> ast.FunctionDefinition | ast.TableFunctionDefinition:
        name = self._parse_identifier()
        parameters = self._parse_parameters(required=True)
        self._validate_parameters(parameters)
        for parameter in parameters:
            if parameter.output:
                self._fail_at("Parâmetro OUTPUT em Function não é suportado", parameter.position)
        self._expect("RETURNS")
        if self._current().kind is TokenKind.PARAMETER:
            self._fail("Function de tabela com várias instruções (RETURNS @tabela TABLE) não é suportada")
        if self._match("TABLE"):
            self._expect("AS")
            self._expect("RETURN")
            parenthesized = self._match("(")
            query = self._parse_select()
            if parenthesized:
                self._expect(")")
            self._validate_query_qualifiers(query)
            self._validate_function_name_not_reused(name, query)
            return ast.TableFunctionDefinition(name, parameters, query)
        return_type = self._parse_data_type()
        self._expect("AS")
        self._expect("BEGIN")
        statements = self._parse_block()
        self._expect("END")
        declarations = self._statement_declarations(statements)
        self._validate_declarations(parameters, declarations)
        if not self._statements_guarantee_return(statements):
            self._fail("Function deve terminar com RETURN")
        return ast.FunctionDefinition(
            name, parameters, return_type, declarations, tuple(statements)
        )

    def _validate_function_name_not_reused(
        self, name: ast.Identifier, query: ast.SelectStatement
    ) -> None:
        """Parameters are qualified by the Function name ("F"."p"); a table,
        alias or CTE with that name would turn the reference into a column."""
        function_name = name.parts[-1].casefold()
        for node in ast.walk(query):
            if isinstance(node, ast.TableReference):
                reused = (node.alias or node.name.parts[-1]).casefold() == function_name
                position = node.name.position
            elif isinstance(node, ast.CommonTableExpression):
                reused = node.name.parts[-1].casefold() == function_name
                position = node.name.position
            else:
                continue
            if reused:
                self._fail_at(
                    "Tabela, alias ou CTE com o nome da Function não é suportado em "
                    "Function de tabela",
                    position,
                )

    def _parse_block(self) -> list[ast.Statement]:
        """Parse statements up to END, each knowing the statement before it."""
        statements: list[ast.Statement] = []
        self._blocks.append(statements)
        try:
            while True:
                while self._match(";"):  # empty statement, as in ";WITH"
                    pass
                if self._current().text.upper() == "END":
                    return statements
                statements.append(self._parse_statement(statements[-1] if statements else None))
        finally:
            self._blocks.pop()

    def _parse_statement(self, preceding: ast.Statement | None = None) -> ast.Statement:
        keyword = self._current().text.upper()
        guarded = False  # ROLLBACK under IF @@TRANCOUNT > 0 or IF XACT_STATE() <> 0
        if keyword in {"INSERT", "UPDATE", "DELETE"} and not self._inside_procedure:
            self._fail("DML em Function não é suportado")
        if keyword == "BEGIN" and self._peek(1).text.upper() == "TRY":
            return self._parse_try_catch()
        if keyword == "BEGIN" and self._peek(1).text.upper() in {"TRAN", "TRANSACTION"}:
            token = self._advance()
            self._advance()
            self._match(";")
            return ast.BeginTransaction(token.start)
        if self._match("COMMIT"):
            token = self._previous()
            self._match("TRAN") or self._match("TRANSACTION")
            self._match(";")
            return ast.CommitTransaction(token.start)
        if (
            keyword == "IF"
            and self._peek(1).kind is TokenKind.GLOBAL_VARIABLE
            and self._peek(1).text.upper() == "TRANCOUNT"
            and self._peek(2).text == ">"
            and self._peek(3).text == "0"
            and self._peek(4).text.upper() == "ROLLBACK"
        ):
            for _ in range(4):
                self._advance()
            keyword = "ROLLBACK"
            guarded = True
        if (
            # IF XACT_STATE() <> 0 ROLLBACK: same guard as IF @@TRANCOUNT > 0.
            keyword == "IF"
            and self._peek(1).text.upper() == "XACT_STATE"
            and [self._peek(offset).text for offset in (2, 3, 5)] == ["(", ")", "0"]
            and self._peek(4).text in {"<>", "!="}
            and self._peek(6).text.upper() == "ROLLBACK"
        ):
            for _ in range(6):
                self._advance()
            keyword = "ROLLBACK"
            guarded = True
        if self._match("ROLLBACK"):
            token = self._previous()
            self._match("TRAN") or self._match("TRANSACTION")
            self._match(";")
            return ast.RollbackTransaction(token.start, guarded)
        if self._match("DECLARE"):
            if self._current().kind is not TokenKind.PARAMETER and self._peek(1).text.upper() == "CURSOR":
                return self._parse_declare_cursor()
            return self._parse_declaration()
        if self._match("OPEN"):
            declared = self._declared_cursor()
            if not (
                isinstance(preceding, ast.DeclareCursor)
                and preceding.name.casefold() == declared.name.casefold()
            ):
                # T-SQL fixes the cursor query when it is declared; opening it
                # right away keeps the variable values PostgreSQL will read.
                self._fail("OPEN deve vir logo após DECLARE CURSOR do mesmo cursor", self._previous())
            self._match(";")
            return ast.OpenCursor(declared.name, declared.select)
        if self._match("FETCH"):
            return self._parse_fetch()
        if self._match("CLOSE"):
            declared = self._declared_cursor()
            self._match(";")
            return ast.CloseCursor(declared.name)
        if self._match("DEALLOCATE"):
            declared = self._declared_cursor()
            self._match(";")
            return ast.DeallocateCursor(declared.name)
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
            if self._match("XACT_ABORT"):
                # PostgreSQL always aborts the transaction on error (ADR 0002).
                if self._match("OFF"):
                    self._fail("SET XACT_ABORT OFF não é suportado", self._previous())
                self._expect("ON")
                self._match(";")
                return ast.NoOp()
            target = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após SET")
            self._expect("=")
            value = self._parse_effects_reader(preceding)
            self._expect(";")
            return ast.Assignment(ast.ParameterReference(target.text, target.start), value)
        if self._match("IF"):
            return self._parse_conditional(preceding)
        if self._match("EXEC") or self._match("EXECUTE"):
            return self._parse_execute()
        if self._match("WHILE"):
            start = self._previous()
            condition = self._parse_expression()
            statements = self._parse_statement_body()
            if self._contains_statement(statements, ast.Query):
                self._fail_at("SELECT de resultado dentro de WHILE não é suportado", start.start)
            return ast.While(condition, statements)
        if self._match("THROW"):
            if self._match(";"):
                if not self._catch_depth:
                    self._fail("THROW sem argumentos só é suportado em BEGIN CATCH", self._previous())
                return ast.Rethrow()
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
                nullable = None
                primary_key = False
                while True:
                    constraint = self._current()
                    if self._match("NOT"):
                        self._expect("NULL")
                        nullable = False
                    elif self._match("NULL"):
                        nullable = True
                    elif self._match("PRIMARY"):
                        self._expect("KEY")
                        # Physical order only; no ORDER BY means no order in either database.
                        if not self._match("CLUSTERED"):
                            self._match("NONCLUSTERED")
                        if any(previous.primary_key for previous in columns):
                            self._fail("Tabela temporária só pode ter uma PRIMARY KEY", constraint)
                        primary_key = True
                    else:
                        break
                    if primary_key and nullable:
                        self._fail("PRIMARY KEY não aceita NULL", constraint)
                columns.append(
                    ast.ColumnDefinition(column, data_type, nullable is not False, primary_key)
                )
                if self._match(")"):
                    break
                self._expect(",")
            self._expect(";")
            return ast.CreateTempTable(table, tuple(columns))
        if self._match("DROP"):
            self._expect("TABLE")
            if_exists = self._match("IF")
            if if_exists:
                self._expect("EXISTS")
            table = self._parse_identifier()
            if if_exists and not table.parts[-1].startswith("#"):
                # A permanent table would become a Dependência, required exactly
                # when IF EXISTS says it may be missing.
                self._fail_at(
                    "DROP TABLE IF EXISTS só é suportado para tabela temporária", table.position
                )
            self._expect(";")
            return ast.DropTable(table, if_exists)
        ctes: list[ast.CommonTableExpression] = []
        if self._match("WITH"):
            ctes = self._parse_ctes(allow_order_by=True)
            if self._match("UPDATE"):
                return self._parse_update(tuple(ctes))
            if self._current().text.upper() not in {"SELECT", "INSERT"}:
                self._fail("WITH só é suportado antes de SELECT, INSERT ou UPDATE")
        offset = 2 if self._peek(1).text.upper() == "DISTINCT" else 1
        offset += self._top_clause_length(offset)
        if (
            self._current().text.upper() == "SELECT"
            and self._peek(offset).kind is TokenKind.PARAMETER
            and self._peek(offset + 1).text == "="
        ):
            targets: list[ast.ParameterReference] = []
            query = self._parse_select(allow_order_by=True, assignment_targets=targets, ctes=ctes)
            self._expect(";")
            target_names = {target.name.casefold() for target in targets}
            for item in query.items:
                reference = self._find_parameter_reference(item.expression, target_names)
                if reference is not None:
                    # T-SQL applies each assignment per row, left to right; the
                    # single-pass PostgreSQL query would read the old value.
                    self._fail_at(
                        f"SELECT de atribuição que lê a própria variável @{reference.name} "
                        "não é suportado",
                        reference.position,
                    )
            return ast.SelectAssignment(tuple(targets), query)
        if self._current().text.upper() == "SELECT":
            into: list[ast.Identifier] = []
            query = self._parse_select(allow_order_by=True, into_targets=into, ctes=ctes)
            self._expect(";")
            if into:
                return ast.CreateTempTableAs(into[0], query)
            return ast.Query(query)
        if self._match("INSERT"):
            self._expect("INTO")
            table = self._parse_identifier()
            columns = self._parse_identifier_list() if self._current().text == "(" else ()
            values = ()
            query = None
            if ctes and self._current().text.upper() != "SELECT":
                self._fail("WITH antes de INSERT exige INSERT ... SELECT")
            if self._match("VALUES"):
                values = self._parse_expression_list()
            elif self._current().text.upper() in {"SELECT", "WITH"}:
                # The CTEs of WITH ... INSERT belong to the inserted query.
                query = self._parse_select(allow_order_by=True, ctes=ctes)
            else:
                self._fail("Esperado VALUES ou SELECT após INSERT")
            self._expect(";")
            if query is None and len(columns) != len(values):
                self._fail("INSERT deve ter a mesma quantidade de colunas e valores")
            if query is not None and columns and len(columns) != len(query.items):
                self._fail("INSERT e SELECT devem ter a mesma quantidade de colunas")
            return ast.Insert(table, columns, values, query)
        if self._match("UPDATE"):
            return self._parse_update(())
        if self._match("DELETE"):
            self._expect("FROM")
            table = self._parse_identifier()
            predicate = self._parse_expression() if self._match("WHERE") else None
            self._expect(";")
            return ast.Delete(table, predicate)
        self._fail("Comando ainda não é suportado")

    def _parse_try_catch(self) -> ast.TryCatch:
        """BEGIN TRY ... END TRY BEGIN CATCH ... END CATCH (ADR 0002)."""
        start = self._expect("BEGIN")
        self._expect("TRY")
        self._try_depth += 1
        try_statements = self._parse_block()
        self._expect("END")
        self._expect("TRY")
        self._expect("BEGIN")
        self._expect("CATCH")
        self._catch_depth += 1
        catch_statements = self._parse_block()
        self._catch_depth -= 1
        self._try_depth -= 1
        self._expect("END")
        self._expect("CATCH")
        self._match(";")

        if self._contains_statement(try_statements, ast.TryCatch):
            self._fail_at("BEGIN TRY aninhado não é suportado", start.start)
        # A CATCH that ends by raising ends the routine with an error in both
        # databases, so what the error undoes in PostgreSQL is never observed:
        # #tables die with the routine and result rows never reach a caller
        # that only gets the error (ADR 0002).
        rethrows = bool(catch_statements) and isinstance(
            catch_statements[-1], (ast.Rethrow, ast.Throw)
        )
        begin = next(
            (
                index
                for index, statement in enumerate(try_statements)
                if isinstance(statement, ast.BeginTransaction)
            ),
            None,
        )
        transactional = begin is not None
        if transactional:
            # Validation before BEGIN TRANSACTION (IF ... THROW, SET) changes
            # nothing a rollback would keep, so the EXCEPTION block covers it.
            prefix = try_statements[:begin]
            if self._contains(
                prefix,
                lambda statement: isinstance(
                    statement, (*ast.DATA_CHANGING_STATEMENTS, ast.Query)
                ),
            ):
                self._fail_at(
                    "Antes de BEGIN TRANSACTION no BEGIN TRY, só é suportado comando que "
                    "não altera dados nem retorna resultado",
                    try_statements[begin].position,
                )
            body = try_statements[begin + 1 :]
            commits = [
                index
                for index, statement in enumerate(body)
                if isinstance(statement, ast.CommitTransaction)
            ]
            if len(commits) != 1:
                self._fail_at(
                    "BEGIN TRY com transação exige um COMMIT no nível do próprio TRY",
                    try_statements[0].position,
                )
            # Work committed in SQL Server must not be undone by a later error:
            # after COMMIT only statements that change no data (ADR 0002).
            if any(
                not isinstance(statement, (ast.Query, ast.NoOp, ast.Assignment, ast.Declaration))
                # A #table dropped after COMMIT: with a CATCH that rethrows, the
                # routine ends with an error and the #table dies either way.
                and not (
                    rethrows
                    and isinstance(statement, ast.DropTable)
                    and statement.table.parts[-1].startswith("#")
                )
                for statement in body[commits[0] + 1 :]
            ):
                self._fail_at(
                    "Após COMMIT, só SELECT de resultado ou SET de variável é suportado no BEGIN TRY",
                    body[commits[0]].position,
                )
            if self._contains_statement(body, ast.Return):
                # SQL Server would leave the transaction open on that path.
                self._fail_at("RETURN dentro de BEGIN TRY com transação não é suportado", start.start)
            before_commit = prefix + body[: commits[0]]
            try_statements = before_commit + body[commits[0] + 1 :]
        else:
            before_commit = try_statements
        if self._contains_statement(before_commit, ast.Query) and (transactional or not rethrows):
            # The rows would reach the caller even if a later error undoes the work.
            self._fail_at(
                "SELECT de resultado em BEGIN TRY só é suportado após COMMIT", start.start
            )
        if transactional:
            if not catch_statements or not isinstance(
                catch_statements[0], ast.RollbackTransaction
            ):
                self._fail_at(
                    "BEGIN CATCH de transação deve começar com ROLLBACK", start.start
                )
            if prefix and not catch_statements[0].guarded:
                # An error before BEGIN TRANSACTION reaches the CATCH with no
                # transaction: a bare ROLLBACK fails (3903) and hides it.
                self._fail_at(
                    "Validação antes de BEGIN TRANSACTION exige IF @@TRANCOUNT > 0 ROLLBACK "
                    "no BEGIN CATCH",
                    start.start,
                )
            catch_statements = catch_statements[1:]
        for statement in ast.all_statements((*try_statements, *catch_statements)):
            if isinstance(statement, ast.TRANSACTION_STATEMENTS):
                self._fail_transaction(statement)
        if not transactional and self._contains(
            try_statements,
            lambda statement: isinstance(statement, ast.DATA_CHANGING_STATEMENTS)
            and not (rethrows and ast.changes_only_temporary_table(statement)),
        ):
            # SQL Server keeps each statement that already ran; the exception
            # block would undo them all.
            self._fail_at(
                "BEGIN TRY sem transação com alteração de dados não é suportado", start.start
            )
        if self._contains(
            catch_statements,
            # PostgreSQL undoes the TRY before CATCH runs, so a #table made
            # there is already gone; only a drop that tolerates that is safe.
            lambda statement: isinstance(statement, (*ast.DATA_CHANGING_STATEMENTS, ast.Query))
            and not (isinstance(statement, ast.DropTable) and statement.if_exists),
        ):
            self._fail_at(
                "Comando que altera dados ou retorna resultado em BEGIN CATCH não é suportado",
                start.start,
            )
        return ast.TryCatch(tuple(try_statements), tuple(catch_statements))

    def _fail_transaction(self, statement: ast.Statement) -> None:
        self._fail_at(
            "Controle de transação só é suportado no padrão BEGIN TRY/BEGIN TRANSACTION"
            "/COMMIT com BEGIN CATCH/ROLLBACK (ADR 0002)",
            statement.position,
        )

    def _parse_update(self, ctes: tuple[ast.CommonTableExpression, ...]) -> ast.Update:
        target = self._parse_identifier()
        self._expect("SET")
        assignments = []
        while True:
            column = self._parse_identifier()
            self._expect("=")
            assignments.append((column, self._parse_expression()))
            if not self._match(","):
                break
        source = None
        joins: tuple[ast.Join, ...] = ()
        target_names = {target.parts[-1].casefold(), ".".join(target.parts).casefold()}
        if self._match("FROM"):
            source, joins = self._parse_from_clause()
            source_name = (source.alias or source.name.parts[-1]).casefold()
            if len(target.parts) != 1 or target.parts[0].casefold() != source_name:
                self._fail_at("UPDATE ... FROM exige que o alvo seja a primeira tabela do FROM", target.position)
            if any(join.kind != "INNER" for join in joins):
                self._fail_at("UPDATE ... FROM só suporta INNER JOIN", target.position)
            target_names = {source_name}
            if source.alias is None:
                target_names.add(".".join(source.name.parts).casefold())
        columns = []
        for column, value in assignments:
            if len(column.parts) > 1:
                if ".".join(column.parts[:-1]).casefold() not in target_names:
                    self._fail_at("Coluna de UPDATE qualificada por outra tabela", column.position)
                column = ast.Identifier(column.parts[-1:], column.position)
            columns.append((column, value))
        predicate = self._parse_expression() if self._match("WHERE") else None
        self._expect(";")
        return ast.Update(
            source.name if source else target, tuple(columns), predicate, source, joins, ctes
        )

    def _parse_declare_cursor(self) -> ast.DeclareCursor:
        name = self._parse_identifier_part()
        self._expect("CURSOR")
        options = set()
        while not self._match("FOR"):
            option = self._advance()
            if option.text.upper() not in {"LOCAL", "FORWARD_ONLY", "FAST_FORWARD", "READ_ONLY", "STATIC"}:
                self._fail(f"Opção de cursor não suportada: {option.text.upper()}", option)
            options.add(option.text.upper())
        if "LOCAL" not in options:
            self._fail("Cursor sem LOCAL não é suportado", name)
        select = self._parse_select(allow_order_by=True)
        if any(isinstance(item.expression, ast.Wildcard) for item in select.items):
            self._fail("Cursor com SELECT * não é suportado", name)
        self._expect(";")
        declared = ast.DeclareCursor(name.text, select, name.start)
        self._cursors[name.text.casefold()] = declared
        return declared

    def _declared_cursor(self) -> ast.DeclareCursor:
        token = self._parse_identifier_part()
        declared = self._cursors.get(token.text.casefold())
        if declared is None:
            self._fail(f"Cursor não declarado: {token.text}", token)
        return declared

    def _parse_fetch(self) -> ast.Fetch:
        if self._current().text.upper() in {"PRIOR", "FIRST", "LAST", "ABSOLUTE", "RELATIVE"}:
            self._fail("Somente FETCH NEXT é suportado")
        self._match("NEXT")
        self._match("FROM")
        declared = self._declared_cursor()
        self._expect("INTO")
        targets = []
        while True:
            target = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após INTO")
            targets.append(ast.ParameterReference(target.text, target.start))
            if not self._match(","):
                break
        if len(targets) != len(declared.select.items):
            self._fail("FETCH deve ter a mesma quantidade de variáveis e colunas do cursor", self._previous())
        self._match(";")
        self._fetch_seen = True
        return ast.Fetch(declared.name, tuple(targets))

    def _parse_execute(self) -> ast.Statement:
        if self._current().kind is TokenKind.PARAMETER:
            self._fail("EXEC com status de retorno não é suportado")
        if self._current().text == "(":
            self._fail("SQL dinâmico com EXEC não é suportado")
        procedure = self._parse_identifier()
        if procedure.parts[-1].casefold() == "sp_executesql":
            return self._parse_execute_sql(procedure.position)
        arguments: list[ast.ExecuteArgument] = []
        while self._current().text not in {";", ""} and self._current().text.upper() != "END":
            if arguments:
                self._expect(",")
            start = self._current()
            name = None
            if start.kind is TokenKind.PARAMETER and self._peek(1).text == "=":
                name = self._advance().text
                self._advance()
            if self._current().text.upper() == "DEFAULT":
                self._fail("Argumento DEFAULT em EXEC não é suportado")
            value = self._parse_expression()
            output = self._parse_output_mode()
            if output and not isinstance(value, ast.ParameterReference):
                self._fail("Argumento OUTPUT exige uma variável", start)
            if arguments and (name is None) != (arguments[0].name is None):
                self._fail("EXEC não pode misturar argumentos nomeados e posicionais", start)
            arguments.append(ast.ExecuteArgument(value, name, output))
        self._match(";")
        return ast.Execute(procedure, tuple(arguments))

    def _parse_execute_sql(self, position: int) -> ast.Statement:
        """EXEC sp_executesql of a fixed text: its single INSERT, UPDATE or
        DELETE, with each parameter bound to the variable of the same name
        and type (ADR 0013)."""
        text = self._fixed_sql_text(position)
        parameters: dict[str, ast.DataType] = {}
        if self._match(","):
            definition = self._expect_kind(
                TokenKind.STRING, "Parâmetros do sp_executesql devem ser um literal"
            )
            parameters = self._dynamic_sql_parameters(_unescape(definition.text), position)
        names = list(parameters)
        bound: set[str] = set()
        while self._match(","):
            start = self._current()
            name = None
            if start.kind is TokenKind.PARAMETER and self._peek(1).text == "=":
                name = self._advance().text.casefold()
                self._advance()
            elif len(bound) < len(names):
                name = names[len(bound)]  # positional, in declaration order
            value = self._parse_expression()
            if self._parse_output_mode():
                self._fail("Parâmetro OUTPUT em sp_executesql não é suportado", start)
            # The text reads the variable itself: same name, and same type so
            # the conversion to the parameter changes nothing.
            if (
                name not in parameters
                or name in bound
                or not isinstance(value, ast.ParameterReference)
                or value.name.casefold() != name
            ):
                self._fail("Parâmetro de sp_executesql deve receber a variável de mesmo nome", start)
            known = self._variable_types.get(name)
            declared = parameters[name]
            if known is None or (known.name, known.arguments) != (declared.name, declared.arguments):
                self._fail(f"Parâmetro @{value.name} de sp_executesql deve ter o mesmo tipo da variável", start)
            bound.add(name)
        self._match(";")
        for name in names:
            if name not in bound:
                self._fail_at(f"Parâmetro @{name} de sp_executesql não recebe valor", position)
        return self._dynamic_sql_statement(text, parameters, position)

    def _fixed_sql_text(self, position: int) -> str:
        """The text of a literal, or of a variable whose last assignment in
        the current block is a literal and that nothing assigns after it."""
        token = self._advance()
        if token.kind is TokenKind.STRING:
            return _unescape(token.text)
        if token.kind is TokenKind.PARAMETER and self._blocks:
            name = token.text.casefold()
            for statement in reversed(self._blocks[-1]):
                value = _direct_assignment(statement, name)
                if value is None:
                    if any(_assigns(item, name) for item in ast.all_statements((statement,))):
                        break
                    continue
                if not ast.is_text_literal(value):
                    break
                text = _unescape(value.value[1:-1])
                data_type = self._variable_types.get(name)
                if data_type is not None and data_type.arguments and len(text) > data_type.arguments[0]:
                    # SQL Server would truncate the text when assigning it.
                    self._fail_at(f"Texto do SQL dinâmico não cabe em @{token.text}", position)
                return text
        self._fail_at(
            "SQL dinâmico com sp_executesql só é suportado com texto fixo: um literal, ou "
            "variável atribuída com um literal no mesmo bloco e sem outra atribuição até o EXEC",
            position,
        )

    def _dynamic_sql_parameters(self, text: str, position: int) -> dict[str, ast.DataType]:
        parameters: dict[str, ast.DataType] = {}
        try:
            inner = Parser(text)
            while True:
                name = inner._expect_kind(TokenKind.PARAMETER, "Esperado parâmetro")
                data_type = inner._parse_data_type()
                output = inner._parse_output_mode()
                parameters[name.text.casefold()] = data_type
                if output or not inner._match(","):
                    break
            if not output:
                inner._expect_kind(TokenKind.EOF, "Esperado fim dos parâmetros")
        except TranspileError as error:
            self._fail_at(f"Parâmetros do sp_executesql: {error.message}", position)
        if output:
            self._fail_at("Parâmetro OUTPUT em sp_executesql não é suportado", position)
        return parameters

    def _dynamic_sql_statement(
        self, text: str, parameters: dict[str, ast.DataType], position: int
    ) -> ast.Statement:
        try:
            # T-SQL does not require the final ";" that the statement parser expects.
            inner = Parser(text + ";")
        except TranspileError as error:
            self._fail_at(f"SQL dinâmico: {error.message}", position)
        for token in inner.tokens:
            if token.kind is TokenKind.GLOBAL_VARIABLE:
                self._fail_at("SQL dinâmico com variável @@ não é suportado", position)
            if token.kind is TokenKind.PARAMETER and token.text.casefold() not in parameters:
                # SQL Server fails: the text does not see the caller's variables.
                self._fail_at(
                    f"SQL dinâmico usa variável não declarada nos parâmetros: @{token.text}", position
                )
        inner._inside_procedure = self._inside_procedure
        inner._variable_types = dict(parameters)
        try:
            while inner._match(";"):
                pass
            statement = inner._parse_statement()
            while inner._match(";"):
                pass
            complete = inner._current().kind is TokenKind.EOF
        except TranspileError as error:
            self._fail_at(f"SQL dinâmico: {error.message}", position)
        if not complete or not isinstance(statement, (ast.Insert, ast.Update, ast.Delete)):
            self._fail_at(
                "SQL dinâmico com sp_executesql só é suportado com um único INSERT, UPDATE ou DELETE",
                position,
            )
        return statement

    def _parse_effects_reader(self, preceding: ast.Statement | None) -> ast.Expression:
        """Parse an expression that may read effects of the preceding statement.

        A read @@ROWCOUNT is recorded on the preceding statement itself, the
        last one of the current block, so the converter captures its count."""
        self._effects_source = preceding
        try:
            expression = self._parse_expression()
        finally:
            self._effects_source = None
        if preceding is not None and any(isinstance(node, ast.RowCount) for node in ast.walk(expression)):
            block = self._blocks[-1]
            assert block[-1] is preceding  # _parse_block passes its last statement
            block[-1] = dataclasses.replace(preceding, row_count_read=True)
        return expression

    def _parse_conditional(self, preceding: ast.Statement | None = None) -> ast.Conditional:
        condition = self._parse_effects_reader(preceding)
        then_statements = self._parse_statement_body()
        else_statements = ()
        if self._match("ELSE"):
            if self._match("IF"):
                else_statements = (self._parse_conditional(),)
            else:
                else_statements = self._parse_statement_body()
        return ast.Conditional(condition, then_statements, else_statements)

    def _parse_statement_body(self) -> tuple[ast.Statement, ...]:
        if self._current().text.upper() != "BEGIN" or self._peek(1).text.upper() in {
            "TRY", "TRAN", "TRANSACTION"
        }:
            return (self._parse_statement(),)
        self._expect("BEGIN")
        statements = self._parse_block()
        self._expect("END")
        self._match(";")
        return tuple(statements)

    def _parse_declaration(self) -> ast.Declaration:
        declarations = []
        initializers = []
        while True:
            variable = self._expect_kind(TokenKind.PARAMETER, "Esperada variável após DECLARE")
            data_type = self._parse_data_type()
            if self._match("="):
                value = self._parse_expression()
                target = ast.ParameterReference(variable.text, variable.start)
                initializers.append(ast.Assignment(target, value))
            self._variable_types[variable.text.casefold()] = data_type
            declarations.append(ast.LocalVariable(variable.text, data_type, variable.start))
            if not self._match(","):
                break
        self._expect(";")
        return ast.Declaration(tuple(declarations), tuple(initializers))

    def _statement_declarations(
        self, statements: list[ast.Statement] | tuple[ast.Statement, ...]
    ) -> tuple[ast.LocalVariable, ...]:
        declarations = []
        for statement in statements:
            if isinstance(statement, ast.Declaration):
                declarations.extend(statement.variables)
            for block in ast.nested_blocks(statement):
                declarations.extend(self._statement_declarations(block))
        return tuple(declarations)

    def _contains_statement(self, statements, kind: type | tuple[type, ...]) -> bool:
        return self._contains(statements, lambda statement: isinstance(statement, kind))

    def _contains(self, statements, predicate) -> bool:
        return any(
            predicate(statement)
            or any(self._contains(block, predicate) for block in ast.nested_blocks(statement))
            for statement in statements
        )

    def _find_parameter_reference(
        self, expression: ast.Expression, names: set[str]
    ) -> ast.ParameterReference | None:
        if isinstance(expression, ast.ParameterReference):
            return expression if expression.name.casefold() in names else None
        for child in ast.child_expressions(expression):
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
        self._inside_procedure = True
        statements = self._parse_block()
        self._expect("END")
        self._inside_procedure = False
        for statement in ast.all_statements(statements):
            if isinstance(statement, ast.TRANSACTION_STATEMENTS):
                self._fail_transaction(statement)
        if self._contains_statement(statements, ast.Return) and self._contains_statement(
            statements, (ast.CreateTempTable, ast.CreateTempTableAs)
        ):
            # T-SQL drops #tables when the Procedure exits; an early RETURN
            # would skip the explicit DROP in PostgreSQL.
            self._fail("RETURN em Procedure que cria tabela temporária não é suportado")
        declarations = self._statement_declarations(statements)
        self._validate_declarations(parameters, declarations)
        return ast.ProcedureDefinition(name, parameters, declarations, tuple(statements))

    def _validate_query_qualifiers(
        self,
        query: ast.SelectStatement,
        available_ctes: set[str] | None = None,
        outer_qualifiers: set[str] | None = None,
    ) -> None:
        """``outer_qualifiers`` are the tables a correlated subquery may read."""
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
        qualifiers.update(outer_qualifiers or ())

        for operation in query.set_operations:
            # Each branch has its own FROM; it sees the same CTEs.
            self._validate_query_qualifiers(operation.query, known_ctes, outer_qualifiers)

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
        elif isinstance(expression, ast.Subquery):
            self._validate_query_qualifiers(expression.select, outer_qualifiers=qualifiers)
        elif isinstance(expression, ast.FunctionCall):
            for argument in expression.arguments:
                self._validate_expression_qualifiers(argument, qualifiers)
            for part in expression.window_partition:
                self._validate_expression_qualifiers(part, qualifiers)
            for item in expression.window_order or ():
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
                parameters.append(self._parse_parameter())
                if not self._match(","):
                    break
            return tuple(parameters)
        parameters = []
        if not self._match(")"):
            while True:
                parameters.append(self._parse_parameter())
                if self._match(")"):
                    break
                self._expect(",")
        return tuple(parameters)

    def _parse_parameter(self) -> ast.Parameter:
        """Parse ``@name type [= constant] [OUTPUT]``."""
        token = self._expect_kind(TokenKind.PARAMETER, "Esperado parâmetro T-SQL")
        data_type = self._parse_data_type()
        default = None
        if self._match("="):
            start = self._current()
            default = self._parse_expression()
            # T-SQL only accepts a constant or NULL as a parameter default.
            signed_number = (
                isinstance(default, ast.UnaryExpression)
                and default.operator in {"-", "+"}
                and isinstance(default.operand, ast.Literal)
                and default.operand.value[:1].isdigit()
            )
            if not (isinstance(default, ast.Literal) or signed_number):
                self._fail("Valor padrão de parâmetro deve ser constante", start)
        output = self._parse_output_mode()
        self._variable_types[token.text.casefold()] = data_type
        return ast.Parameter(token.text, data_type, token.start, output, default)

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
            if self._match("MAX"):
                if token.text.upper() not in {"VARCHAR", "NVARCHAR", "VARBINARY"}:
                    self._fail("MAX só é suportado em VARCHAR, NVARCHAR e VARBINARY", self._previous())
                self._expect(")")
                return ast.DataType(token.text.upper(), (), token.start, max_length=True)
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
        into_targets: list[ast.Identifier] | None = None,
        ctes: list[ast.CommonTableExpression] | None = None,
        set_operation_branch: bool = False,
    ) -> ast.SelectStatement:
        """A SELECT; a ``set_operation_branch`` ends before the next UNION,
        EXCEPT or INTERSECT and before the ORDER BY of the whole result."""
        ctes = list(ctes or ())
        if not ctes and self._match("WITH"):
            ctes = self._parse_ctes(allow_order_by)
        self._expect("SELECT")
        distinct = self._match("DISTINCT")
        top, has_top = self._parse_top()
        if (
            assignment_targets is None
            and self._current().kind is TokenKind.PARAMETER
            and self._peek(1).text == "="
        ):
            self._fail("SELECT de atribuição só é suportado como comando de Procedure")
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
            item_start = self._current()
            expression = self._parse_expression()
            if isinstance(expression, ast.Subquery) and expression.exists:
                self._fail("EXISTS só é suportado como condição", item_start)
            alias = None
            if self._match("AS"):
                alias = self._parse_identifier_part().text
            elif self._current().kind in {TokenKind.IDENTIFIER, TokenKind.QUOTED_IDENTIFIER} or (
                # A non-reserved keyword (Data, Year…) is an alias only where
                # the item visibly ends right after it.
                self._current().kind is TokenKind.KEYWORD
                and self._current().text.upper() not in _STRUCTURAL_KEYWORDS
                and self._peek(1).text.upper() in _SELECT_ITEM_ENDS
            ):
                alias = self._advance().text
            items.append(ast.SelectItem(expression, alias))
            if not self._match(","):
                break
        if self._match("INTO"):
            if into_targets is None or not self._inside_procedure:
                self._fail("SELECT INTO só é suportado como comando de Procedure", self._previous())
            table = self._parse_identifier()
            if (
                len(table.parts) != 1
                or not table.parts[0].startswith("#")
                or table.parts[0].startswith("##")
            ):
                self._fail("SELECT INTO só é suportado para tabela temporária", self._previous())
            into_targets.append(table)

        source = None
        joins: tuple[ast.Join, ...] = ()
        if self._match("FROM"):
            source, joins = self._parse_from_clause()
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
        if set_operation_branch:
            if top is not None and top.with_ties:
                self._fail("TOP WITH TIES exige ORDER BY")
            return ast.SelectStatement(
                tuple(items), source, tuple(joins), predicate, group_by, distinct=distinct, top=top
            )
        set_operations = []
        while self._current().text.upper() in _SET_OPERATORS:
            if assignment_targets is not None:
                self._fail("UNION, EXCEPT ou INTERSECT em SELECT de atribuição não é suportado")
            operator = self._advance().text.upper()
            if operator == "UNION" and self._match("ALL"):
                operator = "UNION ALL"
            if self._match("("):
                branch = self._parse_select()
                self._expect(")")
            else:
                branch = self._parse_select(set_operation_branch=True)
            set_operations.append(ast.SetOperation(operator, branch))
        order_by = ()
        if self._match("ORDER"):
            if not allow_order_by and not (has_top and not set_operations):
                # SQL Server itself only allows it with TOP in a View, Function,
                # CTE or subquery; after UNION it orders the whole result,
                # which a branch's TOP does not cover.
                self._fail("ORDER BY sem TOP só é suportado em comando de Procedure")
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
        if top is not None and top.with_ties and (not order_by or set_operations):
            # After UNION the ORDER BY is the whole result's, not this branch's.
            self._fail("TOP WITH TIES exige ORDER BY")
        return ast.SelectStatement(
            tuple(items),
            source,
            tuple(joins),
            predicate,
            group_by,
            order_by,
            tuple(ctes),
            distinct,
            top,
            tuple(set_operations),
        )

    def _parse_top(self) -> tuple[ast.Top | None, bool]:
        """TOP n | TOP (expression) [PERCENT] [WITH TIES]; also whether TOP was
        written, since TOP 100 PERCENT limits nothing but allows ORDER BY."""
        if not self._match("TOP"):
            return None, False
        token = self._previous()
        if self._match("("):
            count = self._parse_expression()
            self._expect(")")
        else:
            number = self._advance()
            if number.kind is not TokenKind.NUMBER:
                self._fail("Esperado número após TOP", number)
            count = ast.Literal(number.text)
        if self._match("PERCENT"):
            if not (isinstance(count, ast.Literal) and count.value == "100"):
                self._fail("TOP PERCENT só é suportado como TOP 100 PERCENT", token)
            if self._current().text.upper() == "WITH":
                self._fail("TOP PERCENT WITH TIES não é suportado", token)
            return None, True
        with_ties = False
        if self._current().text.upper() == "WITH" and self._peek(1).text.upper() == "TIES":
            self._advance()
            self._advance()
            with_ties = True
        return ast.Top(count, with_ties), True

    def _top_clause_length(self, offset: int) -> int:
        """Tokens of a TOP clause starting ``offset`` tokens ahead, or 0."""
        if self._peek(offset).text.upper() != "TOP":
            return 0
        length = 1
        if self._peek(offset + length).text == "(":
            depth = 0
            while True:
                text = self._peek(offset + length).text
                length += 1
                depth += {"(": 1, ")": -1}.get(text, 0)
                if depth == 0 or text == "":
                    break
        else:
            length += 1
        if self._peek(offset + length).text.upper() == "PERCENT":
            length += 1
        if (
            self._peek(offset + length).text.upper() == "WITH"
            and self._peek(offset + length + 1).text.upper() == "TIES"
        ):
            length += 2
        return length

    def _parse_ctes(self, allow_order_by: bool) -> list[ast.CommonTableExpression]:
        ctes = []
        while True:
            name = self._parse_identifier()
            if len(name.parts) != 1:
                self._fail("Nome de CTE deve ser não qualificado")
            columns = self._parse_identifier_list() if self._current().text == "(" else ()
            self._expect("AS")
            self._expect("(")
            query = self._parse_select(allow_order_by=allow_order_by)
            self._expect(")")
            ctes.append(ast.CommonTableExpression(name, query, columns))
            if not self._match(","):
                return ctes

    def _parse_from_clause(self) -> tuple[ast.TableReference, tuple[ast.Join, ...]]:
        source = self._parse_table_reference()
        joins = []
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
        return source, tuple(joins)

    def _parse_table_reference(self) -> ast.TableReference:
        name = self._parse_identifier()
        alias = None
        if self._match("AS"):
            alias = self._parse_identifier_part().text
        elif self._current().kind in {TokenKind.IDENTIFIER, TokenKind.QUOTED_IDENTIFIER}:
            alias = self._advance().text
        update_lock = False
        if self._current().text.upper() == "WITH" and self._peek(1).text == "(":
            self._advance()
            self._advance()
            hints = set()
            while True:
                hint = self._advance()
                if hint.text.upper() not in _LOCK_HINTS:
                    self._fail(f"Dica de tabela não suportada: {hint.text.upper()}", hint)
                hints.add(hint.text.upper())
                if self._match(")"):
                    break
                self._expect(",")
            if "UPDLOCK" not in hints:
                self._fail_at(
                    "Dica de tabela só é suportada com UPDLOCK, que vira FOR UPDATE (ADR 0009)",
                    name.position,
                )
            update_lock = True
        return ast.TableReference(name, alias, update_lock)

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
        if token.kind is TokenKind.GLOBAL_VARIABLE and upper == "FETCH_STATUS":
            if not self._fetch_seen:
                self._fail("@@FETCH_STATUS só é suportado após FETCH", token)
            self._advance()
            return ast.FetchStatus(token.start)
        if token.kind is TokenKind.GLOBAL_VARIABLE and upper == "TRANCOUNT":
            if self._try_depth:
                self._fail(
                    "@@TRANCOUNT em BEGIN TRY/CATCH só é suportado em IF @@TRANCOUNT > 0 ROLLBACK",
                    token,
                )
            # Outside TRY/CATCH the converted routine has no transaction of its
            # own: it runs in the caller's and never commits (ADR 0008).
            self._advance()
            return ast.Literal("0")
        if token.kind is TokenKind.GLOBAL_VARIABLE:
            if upper != "ROWCOUNT":
                self._fail(f"Variável global @@{token.text} não é suportada", token)
            if not isinstance(self._effects_source, ast.ROW_AFFECTING_STATEMENTS):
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
        if upper == "EXISTS" and self._peek(1).text == "(" and self._peek(2).text.upper() == "SELECT":
            self._advance()
            self._advance()
            subquery_start = self._current()
            # @@ROWCOUNT reads the statement before; a subquery is not one.
            effects_source, self._effects_source = self._effects_source, None
            try:
                select = self._parse_select()
            finally:
                self._effects_source = effects_source
            self._expect(")")
            return ast.Subquery(select, subquery_start.start, exists=True)
        if self._match("("):
            if self._current().text.upper() == "SELECT":
                subquery_start = self._current()
                # @@ROWCOUNT reads the statement before; a subquery is not one.
                effects_source, self._effects_source = self._effects_source, None
                try:
                    select = self._parse_select()
                finally:
                    self._effects_source = effects_source
                if len(select.items) != 1 or isinstance(select.items[0].expression, ast.Wildcard):
                    self._fail_at("Subconsulta escalar deve retornar uma coluna", subquery_start.start)
                self._expect(")")
                return ast.Subquery(select, subquery_start.start)
            expression = self._parse_expression()
            self._expect(")")
            return expression
        if self._match("*"):
            return ast.Wildcard()
        if token.kind is not TokenKind.QUOTED_IDENTIFIER and self._peek(1).text == "(":
            if upper == "CONVERT":
                return self._parse_convert()
            if upper == "CAST":
                return self._parse_cast()
            if upper == "SCOPE_IDENTITY":
                return self._parse_scope_identity()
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
                function = name.parts[0].upper() if len(name.parts) == 1 else None
                if function == "XACT_STATE":
                    self._fail_at(
                        "XACT_STATE só é suportado em IF XACT_STATE() <> 0 ROLLBACK", token.start
                    )
                if function == "ERROR_MESSAGE" and not self._catch_depth:
                    self._fail_at("ERROR_MESSAGE só é suportado em BEGIN CATCH", token.start)
                arguments = []
                distinct = self._match("DISTINCT")
                if distinct and not (
                    len(name.parts) == 1 and name.parts[0].upper() in _DISTINCT_AGGREGATES
                ):
                    self._fail("DISTINCT só é suportado em COUNT, SUM, AVG, MIN e MAX", self._previous())
                if not self._match(")"):
                    while True:
                        arguments.append(self._parse_expression())
                        if self._match(")"):
                            break
                        self._expect(",")
                window_partition: tuple[ast.Expression, ...] = ()
                window_order = None
                if self._match("OVER"):
                    window_partition, window_order = self._parse_window()
                if distinct and any(isinstance(argument, ast.Wildcard) for argument in arguments):
                    self._fail_at("DISTINCT exige uma expressão, não *", token.start)
                if distinct and window_order is not None:
                    # PostgreSQL has no DISTINCT in window aggregates.
                    self._fail_at("Agregação DISTINCT com OVER não é suportada", token.start)
                return ast.FunctionCall(
                    name, tuple(arguments), token.start, window_order, distinct, window_partition
                )
            return name
        self._fail("Expressão não suportada", token)

    def _parse_convert(self) -> ast.Cast:
        self._advance()
        self._expect("(")
        data_type = self._parse_data_type()
        self._expect(",")
        expression = self._parse_expression()
        self._reject_text_to_bit(expression, data_type, "CONVERT")
        if not self._match(","):
            self._expect(")")
            return ast.Cast(expression, data_type)
        style = self._expect_kind(TokenKind.NUMBER, "Estilo de CONVERT deve ser um número")
        if data_type.name not in _TEXT_TYPES:
            self._fail_at("CONVERT com estilo só é suportado para texto", data_type.position)
        source_type = self._known_type(expression)
        if source_type is None:
            self._fail_at(
                "CONVERT com estilo exige variável, parâmetro ou CAST de tipo de origem conhecido",
                style.start,
            )
        self._expect(")")
        return ast.Cast(expression, data_type, int(style.text), source_type)

    def _known_type(self, expression: ast.Expression) -> ast.DataType | None:
        """The T-SQL type of a variable, parameter or CAST, when the parser knows it."""
        if isinstance(expression, ast.ParameterReference):
            return self._variable_types.get(expression.name.casefold())
        if isinstance(expression, ast.Cast):
            return expression.data_type
        return None

    def _parse_cast(self) -> ast.Cast:
        """CAST(expression AS type)."""
        self._advance()
        self._expect("(")
        expression = self._parse_expression()
        self._expect("AS")
        data_type = self._parse_data_type()
        self._reject_text_to_bit(expression, data_type, "CAST")
        self._expect(")")
        return ast.Cast(expression, data_type)

    def _reject_text_to_bit(self, expression: ast.Expression, data_type: ast.DataType, keyword: str) -> None:
        """Conversion to BIT compares with 0 (converter); SQL Server also reads
        'TRUE' and 'FALSE', which PostgreSQL would fail to compare. Only text
        the parser can see is caught: a literal, variable, parameter or CAST."""
        if data_type.name != "BIT":
            return
        known_type = self._known_type(expression)
        if ast.is_text_literal(expression) or (
            known_type is not None and known_type.name in _TEXT_TYPES
        ):
            self._fail_at(f"{keyword} de texto para BIT não é suportado", data_type.position)

    def _parse_scope_identity(self) -> ast.ScopeIdentity:
        token = self._advance()
        self._expect("(")
        self._expect(")")
        preceding = self._effects_source
        if not isinstance(preceding, ast.Insert) or preceding.query is not None:
            self._fail(
                "SCOPE_IDENTITY() só é suportado em SET ou IF logo após INSERT ... VALUES",
                token,
            )
        return ast.ScopeIdentity(preceding.table, token.start)

    def _parse_window(
        self,
    ) -> tuple[tuple[ast.Expression, ...], tuple[ast.OrderByItem, ...]]:
        """OVER ([PARTITION BY ...] [ORDER BY ...]); frames are not supported."""
        self._expect("(")
        partition = []
        if self._match("PARTITION"):
            self._expect("BY")
            partition.append(self._parse_expression())
            while self._match(","):
                partition.append(self._parse_expression())
        items = []
        if not self._match("ORDER"):
            self._expect(")")
            return tuple(partition), ()
        self._expect("BY")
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
        return tuple(partition), tuple(items)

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
        self._fail_at(message, current.start)

    def _fail_at(self, message: str, position: int) -> None:
        raise TranspileError(message, self.source, position)


def _unescape(text: str) -> str:
    """A string token's text, with each doubled apostrophe made single."""
    return text.replace("''", "'")


def _direct_assignment(statement: ast.Statement, name: str) -> ast.Expression | None:
    """The value a SET or DECLARE initializer assigns to @name, if any."""
    assignments = (
        (statement,) if isinstance(statement, ast.Assignment)
        else statement.initializers if isinstance(statement, ast.Declaration)
        else ()
    )
    for assignment in reversed(assignments):
        if assignment.target.name.casefold() == name:
            return assignment.value
    return None


def _assigns(statement: ast.Statement, name: str) -> bool:
    """Whether the statement itself (not a nested one) may change @name."""
    if _direct_assignment(statement, name) is not None:
        return True
    targets: tuple[ast.Expression, ...] = ()
    if isinstance(statement, (ast.SelectAssignment, ast.Fetch)):
        targets = statement.targets
    elif isinstance(statement, ast.Execute):
        targets = tuple(argument.value for argument in statement.arguments if argument.output)
    return any(
        isinstance(target, ast.ParameterReference) and target.name.casefold() == name
        for target in targets
    )


def parse(source: str) -> ast.Definition:
    return Parser(source).parse()
