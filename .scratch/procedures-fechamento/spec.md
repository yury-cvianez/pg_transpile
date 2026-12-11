# Migrar as Procedures do fechamento

Fazer migrar as Procedures `usp_ValidarPedido`, `usp_AtualizarIndicadoresCliente` e `usp_ProcessarFechamento`. A migração falhava com "Variáveis globais @@ não são suportadas", mas `@@` era só a primeira construção não suportada. Mesmo sem ela, as três falhavam em seguida (parâmetros `OUTPUT`).

Cada conversão deve preservar o comportamento observável do Objeto de origem. Construções fora do subconjunto continuam falhando sem SQL parcial (ADR 0001).

## Construções necessárias

| Construção | AtualizarIndicadores | ValidarPedido | ProcessarFechamento |
|---|:-:|:-:|:-:|
| Parâmetro `OUTPUT` | ✔ | ✔ | ✔ |
| `SELECT @v = col FROM …` | ✔ | ✔ | ✔ |
| `IN (…)` / `NOT IN (…)` | ✔ | ✔ | ✔ |
| `@@ROWCOUNT` | ✔ | ✔ | |
| `RETURN;` sem valor em Procedure | | ✔ | |
| `WHILE`, `EXEC … OUTPUT` | | | ✔ |
| Cursor (`DECLARE/OPEN/FETCH/CLOSE/DEALLOCATE`) + `@@FETCH_STATUS` | | | ✔ |
| `TRY/CATCH`, `BEGIN TRAN/COMMIT/ROLLBACK`, `THROW;`, `@@TRANCOUNT`, `SET XACT_ABORT` | | | ✔ |
| `SCOPE_IDENTITY()`, `CONVERT`, `OBJECT_ID('tempdb..#x')`, `SELECT … INTO #tmp`, `UPDATE alias … FROM` com CTE | | | ✔ |
| Procedure com `OUTPUT` **e** `SELECT` de resultado | | | ✔ |

## Decisões já tomadas

- `OUTPUT` vira `INOUT`. No T-SQL o valor de entrada de um parâmetro `OUTPUT` é visível dentro da Procedure, e `INOUT` preserva isso.
- `SELECT @v = …` preserva a semântica T-SQL. Com 0 linhas a variável mantém o valor anterior, e com várias linhas fica a última. A conversão usa um `FOR` sobre um `RECORD` oculto, porque `SELECT INTO` e `FOR v IN` atribuem NULL quando não há linhas (verificado no PostgreSQL 17).
- `@@ROWCOUNT` só é aceito em `SET` ou na condição de um `IF`, e só logo após `INSERT`, `UPDATE`, `DELETE` ou `SELECT` de atribuição no mesmo bloco. Qualquer outra posição é rejeitada, porque no T-SQL quase todo comando altera esse valor.
- O corpo PL/pgSQL gerado usa `#variable_conflict use_column`. Toda variável é renderizada qualificada, então um nome sem qualificação numa consulta é sempre coluna.

- `TRY/CATCH` com transação explícita vira bloco `EXCEPTION` (ADR 0002).
- Procedure com `OUTPUT` e `SELECT` de resultado continua Procedure, com `OUT "resultado" REFCURSOR` (ADR 0003).
- Um argumento-variável sem `OUTPUT` no `EXEC` é passado por uma cópia oculta. No PostgreSQL, o `CALL` escreve os valores `INOUT` de volta em qualquer variável.

## Estado

Todas as construções da tabela são suportadas, e as três Procedures convertem. Os tickets 01 a 05 estão resolvidos. O 06 está `needs-info`: falta verificar a execução no PostgreSQL. Os testes ficam em `tests/test_procedure_statements.py` e em `tests/test_fechamento_procedures.py`, com os fontes de origem em `tests/fixtures/`.

No destino, `LotesFechamento.DataFinalizacao` e `FechamentoPedidos.RankingLote` são `NOT NULL` sem valor padrão, mas na origem aceitam NULL. Por isso, a `usp_ProcessarFechamento` convertida falha ao executar até o DDL das tabelas ser corrigido. O problema está nas tabelas, não no transpilador.

## Fora do escopo

- Execução automática dos objetos convertidos para comparar resultados.
