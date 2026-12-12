# DATETIME2 vira TIMESTAMP, perdendo o sétimo dígito de fração

O `DATETIME2` do SQL Server tem precisão padrão de 7 dígitos de fração (100 ns); o `TIMESTAMP` do PostgreSQL vai até 6 (microssegundos). Antes, `DATETIME2` sem precisão e `DATETIME2(7)` eram rejeitados, o que bloqueava qualquer objeto que os declarasse — e `DATETIME2` sem precisão é a forma mais comum.

Decisão: `DATETIME2` e `DATETIME2(7)` viram `TIMESTAMP` (sem precisão, ou seja, 6 dígitos). `DATETIME2(n)` com n ≤ 6 vira `TIMESTAMP(n)`. O mesmo vale para metadados de resultado (`datetime2(7)`).

## Consequências

- Um valor com o sétimo dígito diferente de zero é arredondado para microssegundos no PostgreSQL. Comparações de igualdade com valores gravados no SQL Server com precisão de 100 ns podem divergir.
- `TIME` sem precisão continua como antes (`TIME`, 6 dígitos), e `time(7)` em metadados de resultado continua rejeitado; não fez parte desta decisão.
