# 01: Converter usp_ValidarPedido e usp_AtualizarIndicadoresCliente

**What to build:** As duas Procedures auxiliares do fechamento migram para PostgreSQL e preservam os parâmetros de saída, a validação e a contagem de linhas atualizadas.

**Status:** resolved

- [x] Parâmetros `OUTPUT`/`OUT` viram `INOUT` em Procedures; em Function são rejeitados.
- [x] `SELECT @v = …` preserva a semântica T-SQL com 0 linhas e com várias linhas.
- [x] `IN (…)` e `NOT IN (…)` com listas de valores; `IN` com subconsulta é rejeitado.
- [x] `@@ROWCOUNT` logo após um comando que afeta linhas; as demais posições são rejeitadas.
- [x] `RETURN;` sem valor em Procedure.
- [x] Verificado no PostgreSQL 17 (transação revertida): as duas são criadas e chamadas com `CALL`, e `usp_ValidarPedido` dá o mesmo resultado que o SQL Server nos 8 pedidos de origem.
