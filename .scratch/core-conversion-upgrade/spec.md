# Upgrade do núcleo de conversão

Ampliar gradualmente o subconjunto de SQL Server que o transpilador converte para PostgreSQL, cobrindo expressões reutilizadas pelos três tipos de objeto, consultas de Views com JOINs, Functions com fluxo de controle e Procedures com fluxo de controle e alterações básicas de dados.

Cada conversão suportada deve preservar o comportamento observável do Objeto de origem. Sintaxe fora do subconjunto implementado deve continuar falhando com erro de conversão, sem produzir SQL parcial para instalação.

## Escopo inicial

- Expressões `CASE` e verificações `IS NULL` nas expressões suportadas pelo núcleo.
- `INNER JOIN` e `LEFT JOIN` em Views, com aliases e condições `ON`.
- Functions com múltiplas instruções em blocos condicionais e retorno preservado.
- Procedures com variáveis locais, fluxo condicional e operações básicas `INSERT`, `UPDATE` e `DELETE`.

## Fora do escopo inicial

- Sintaxe SQL Server além das construções enumeradas nos tickets.
- Execução automática dos objetos convertidos para comparação de resultados.
