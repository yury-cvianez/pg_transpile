# 06: Converter usp_ProcessarFechamento

**What to build:** A Procedure `usp_ProcessarFechamento` migra para PostgreSQL e preserva o lote, os pedidos processados e rejeitados, os indicadores e o resultado final.

**Blocked by:** 02, 03, 04, 05

**Status:** needs-info

Hoje, uma Procedure com `SELECT` de resultado vira Function tabular, e essa forma rejeita parâmetros `OUTPUT`. É preciso decidir a forma de destino: Procedure com `INOUT` mais um cursor `OUT REFCURSOR`, ou outra.

- [x] Forma de destino decidida para Procedure com `OUTPUT` e `SELECT` de resultado.
- [ ] Verificação no PostgreSQL em transação revertida, comparando com a execução de origem.

## Comments

- Forma de destino decidida: Procedure com `INOUT` e `OUT "resultado" REFCURSOR`. Procedures com resultado e sem `OUTPUT` continuam virando Function.
- No destino, `LotesFechamento.DataFinalizacao` e `FechamentoPedidos.RankingLote` são `NOT NULL` sem valor padrão, e na origem aceitam NULL. Com isso, os `INSERT` da Procedure falham ao executar. O problema está no DDL das tabelas, não no transpilador.
- Não foi verificado executando no PostgreSQL. Os testes ficaram em `transpile_sql`, como combinado.
- Fica `needs-info` até a execução no PostgreSQL ser verificada e o DDL do destino ser corrigido.
