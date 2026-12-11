# 06: Converter usp_ProcessarFechamento

**What to build:** A Procedure `usp_ProcessarFechamento` migra para PostgreSQL e preserva o lote, os pedidos processados e rejeitados, os indicadores e o resultado final.

**Blocked by:** 02, 03, 04, 05

**Status:** needs-triage

Hoje, uma Procedure com `SELECT` de resultado vira Function tabular, e essa forma rejeita parâmetros `OUTPUT`. É preciso decidir a forma de destino: Procedure com `INOUT` mais um cursor `OUT REFCURSOR`, ou outra.

- [ ] Forma de destino decidida para Procedure com `OUTPUT` e `SELECT` de resultado.
- [ ] Verificação no PostgreSQL em transação revertida, comparando com a execução de origem.
