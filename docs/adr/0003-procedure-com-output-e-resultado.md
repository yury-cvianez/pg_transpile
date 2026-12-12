# Procedure com OUTPUT e resultado continua Procedure com REFCURSOR

**Status: substituído pelo ADR 0005.**

Uma Procedure de origem com `SELECT` de resultado vira, na migração, uma Function tabular (`RETURNS TABLE`), chamada com `SELECT * FROM …`. Uma Function tabular não devolve valores de parâmetros. Por isso, quando a Procedure também tem parâmetros `OUTPUT`, ela continua sendo Procedure: os `OUTPUT` viram `INOUT`, e cada `SELECT` de resultado é aberto num parâmetro `OUT "resultado" REFCURSOR` (`resultado_2`, … quando houver mais de um).

Quem chama faz `CALL` e, na mesma transação, `FETCH ALL FROM "resultado"`. Procedures com resultado e sem `OUTPUT` continuam virando Function tabular, e forçar essa forma numa Procedure com `OUTPUT` é rejeitado.

## Consequências

- A checagem de existência no destino usa só os tipos dos parâmetros de entrada e `INOUT`. O PostgreSQL 17 não inclui os `OUT REFCURSOR` de uma Procedure em `proargtypes`.
- O cursor tem nome fixo (`'resultado'`). Duas chamadas na mesma transação sem fechar o primeiro cursor falham com "cursor already in use".
- Tabelas temporárias dessas Procedures usam `ON COMMIT DROP`, porque o cursor pode lê-las depois do fim do `CALL`.
