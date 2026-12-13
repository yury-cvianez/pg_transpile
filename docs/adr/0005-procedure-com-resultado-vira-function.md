# Procedure com resultado vira Function; OUTPUT e vários resultados via REFCURSOR

Substitui o ADR 0003.

Uma Procedure de origem que devolve resultado (`SELECT` de resultado) vira Function no PostgreSQL; sem resultado, continua Procedure (`OUTPUT` vira `INOUT`, chamada com `CALL`).

- **Um resultado e nenhum `OUTPUT`:** Function tabular (`RETURNS TABLE`), chamada com `SELECT * FROM f(…)`. É o caso comum, e a Function pode ser usada direto numa consulta.
- **Resultado com `OUTPUT`, ou vários resultados:** Function sem `RETURNS` explícito. Os `OUTPUT` viram `INOUT` e cada `SELECT` de resultado é aberto num parâmetro `OUT "resultado" REFCURSOR` (`resultado_2`, … quando houver mais de um). Quem chama faz `SELECT * FROM f(…)`, recebe numa linha os valores de saída e os nomes dos cursores e, na mesma transação, faz `FETCH ALL FROM "resultado"`.

A forma de Procedure com `OUT REFCURSOR` (ADR 0003) foi abandonada: o PostgreSQL não aceita parâmetro `OUT` de Procedure depois de um com `DEFAULT`, o que bloqueava Procedures com valor padrão (ADR 0004). Em Function essa restrição não existe.

## Consequências

- A checagem de existência no destino usa os tipos dos parâmetros de entrada e `INOUT`; os `OUT REFCURSOR` não fazem parte de `proargtypes`.
- O cursor tem nome fixo (`'resultado'`). Duas chamadas na mesma transação sem fechar o primeiro cursor falham com "cursor already in use".
- Tabelas temporárias dessas Functions usam `ON COMMIT DROP`, porque o cursor pode lê-las depois do fim da chamada.
- Comandos de transação já são descartados na conversão (ADR 0002), então a Function não precisa de controle de transação.
- Um destino que já tenha a Procedure criada pela regra antiga (ADR 0003), com os mesmos tipos de argumento, bloqueia a criação da Function, porque Function e Procedure dividem a assinatura em `pg_proc`. A migração detecta isso antes do `CREATE`, nos dois sentidos, e reporta o objeto como já existente no destino, com o tipo que ele tem, sem substituí-lo (ADR 0001). Para criar a Function, remova a Procedure antiga e migre de novo.
- Chamar a Function duas vezes na mesma transação, enquanto o primeiro cursor ainda lê uma tabela temporária, também falha: a tabela não pode ser removida enquanto está em uso. Quem chama precisa de uma transação explícita, porque em autocommit o cursor fecha antes do `FETCH`.
- Um `EXEC` de outra Procedure vira `CALL`. Se a Procedure chamada virou Function, o `CALL` não a encontra: a dependência aparece como Procedure ausente no destino.
