# TOP vira LIMIT; operações de conjunto mantêm a ordem do T-SQL

`TOP n` e `TOP (expressão)` viram `LIMIT`, depois do `ORDER BY` da mesma consulta. `TOP n WITH TIES` vira `FETCH FIRST n ROWS WITH TIES`, que no PostgreSQL também inclui as linhas empatadas com a última no `ORDER BY`. `TOP 100 PERCENT` não limita nada e só torna o `ORDER BY` válido no SQL Server, então não gera nada. Outro `PERCENT` é rejeitado: exigiria contar as linhas antes de limitar.

`ORDER BY` é aceito onde o SQL Server o aceita. Fora de comando de Procedure (View, Function, CTE, subconsulta), só com `TOP` na mesma consulta. Numa View, a ordem não é garantida para quem lê no SQL Server, e no PostgreSQL ela costuma ser seguida. Isso é um dos comportamentos possíveis do original.

`UNION`, `UNION ALL`, `EXCEPT` e `INTERSECT` são avaliados da esquerda para a direita, com `INTERSECT` antes dos demais, nos dois bancos, então a sequência é copiada sem parênteses. Um `TOP` limita só o próprio ramo e, no PostgreSQL, esse ramo vai entre parênteses. O `ORDER BY` final ordena o resultado inteiro. Como no SQL Server, ele só é aceito em comando de Procedure, e `WITH TIES` não pode depender dele. Cada ramo enxerga as CTEs da consulta. Com tipos de resultado conhecidos (Function de tabela, ADR 0010, ou Procedure com metadados), todo ramo recebe `CAST` para eles. Sem metadados, os tipos inferidos de todos os ramos têm de coincidir, porque um tipo mais estreito, inferido de um só ramo, truncaria os valores dos outros.

`SELECT TOP n @v = …` continua com a semântica da atribuição: a última linha lida vence, agora entre as `n` primeiras. `TOP` com `UPDLOCK` é rejeitado, porque a trava (ADR 0009) cobriria todas as linhas do predicado.

## Consequências

- `TOP (NULL)` falha no SQL Server. `LIMIT NULL` retorna todas as linhas no PostgreSQL. Um `TOP (@p)` com parâmetro que pode ser `NULL` precisa de uma verificação antes.
- A deduplicação de `UNION`, `EXCEPT` e `INTERSECT` segue a collation, como `DISTINCT`. Com a collation case-insensitive usual do SQL Server, `'a'` e `'A'` são uma linha lá e duas no PostgreSQL.
- Sem `ORDER BY`, as linhas escolhidas por `TOP` são arbitrárias nos dois bancos e podem não ser as mesmas.
- Na união de tipos diferentes sem `CAST` (View), o PostgreSQL resolve o tipo pelas regras dele. Uma combinação que o SQL Server converte implicitamente, como texto com número, falha ao criar a View.
