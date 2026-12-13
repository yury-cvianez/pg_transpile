# Function de tabela inline vira Function SQL com tipos do catálogo

Uma Function de tabela inline do SQL Server (`RETURNS TABLE AS RETURN (SELECT …)`, com CTEs ou sem) vira uma Function `LANGUAGE SQL` que retorna `RETURNS TABLE (coluna tipo, …)`. O corpo é a mesma consulta. O PostgreSQL exige o tipo de cada coluna, e o SQL Server não o declara: ele o deduz da consulta.

Os tipos vêm do catálogo do SQL Server, não de inferência no transpilador. O adaptador compila, sem executar, `SELECT * FROM schema.nome(NULL, …)` com `sys.dm_exec_describe_first_result_set`, passando `NULL` para cada parâmetro, e lê `system_type_name` de cada coluna. É o mesmo formato já usado para o resultado de Procedures (ADR 0005). Inferir tipos de `CASE`, funções de janela, agregados e literais erraria em muitos casos: `SUM` de `DECIMAL(18,2)` vira `DECIMAL(38,2)`, um `CASE` de literais vira `VARCHAR` do maior literal. Sem os metadados, a conversão falha em vez de adivinhar.

Cada coluna do `SELECT` final recebe `CAST` para o tipo do catálogo, como no resultado de Procedures. Os parâmetros são qualificados pelo nome da Function (`"Nome"."param"`) para que uma coluna de mesmo nome nunca os esconda. Um parâmetro com o nome de uma coluna de resultado é renomeado para `__source_<nome>`, porque no PostgreSQL ele colidiria com o parâmetro `OUT` da coluna.

Uma tabela, um alias ou uma CTE com o nome da Function é rejeitado: `"Nome"."param"` passaria a ler uma coluna em vez do parâmetro, em silêncio.

Function de tabela com várias instruções (`RETURNS @t TABLE (…)`) continua rejeitada. Corpo com `TOP`, `UNION` ou `ORDER BY` também era rejeitado.

### TOP, ORDER BY e operações de conjunto

Atualização de 2026-12-12, que substitui a rejeição de `TOP`, `UNION` e `ORDER BY` acima (ADR 0011). Com `UNION`, `EXCEPT` ou `INTERSECT`, cada ramo recebe o `CAST` para os tipos do catálogo, porque o tipo de uma união no SQL Server é o tipo de maior precedência entre os ramos, e o primeiro ramo sozinho poderia ser mais estreito.

## Consequências

- Um parâmetro `BIT` vira `SMALLINT`. Chamar a Function com um literal inteiro (`f(…, 1)`) não encontra a Function no PostgreSQL. É preciso `1::smallint`, como em qualquer rotina convertida com parâmetro `BIT`.
- Os parâmetros com valor padrão podem ser omitidos na chamada no PostgreSQL. No SQL Server eles exigem `DEFAULT`.
- Um parâmetro renomeado por colidir com uma coluna muda o nome usado em chamadas com argumento nomeado (`f(param => …)`).
- Uma alteração na Function de origem que mude o tipo de uma coluna exige migrá-la de novo. A Function existente no destino não é substituída.
