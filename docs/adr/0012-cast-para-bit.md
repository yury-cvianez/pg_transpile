# CAST para BIT compara com zero

`BIT` vira `SMALLINT`, mas um `CAST` simples manteria o valor, e no SQL Server todo valor diferente de zero vira 1. `CAST(x AS BIT)` e `CONVERT(BIT, x)` viram `CAST(CAST((x) <> 0 AS INTEGER) AS SMALLINT)`. `NULL` continua `NULL`, e `x` é avaliado uma vez só. O `INTEGER` intermediário existe porque o PostgreSQL não converte `boolean` direto para `smallint`.

Texto é rejeitado quando o parser enxerga o tipo: literal, variável, parâmetro ou `CAST`. O SQL Server lê `'TRUE'` e `'FALSE'`, e o PostgreSQL falharia ao comparar esse texto com 0. Até `'1'` é rejeitado, por simplicidade.

## Consequências

- Uma coluna ou expressão de texto não é detectada na conversão. Sem `CAST` explícito, o PostgreSQL rejeita `texto <> 0` ao criar a View, e numa Procedure ou Function só quando ela executa. O mesmo vale para operandos de data.
