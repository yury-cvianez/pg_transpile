# Valor padrão de parâmetro vira DEFAULT, completando os obrigatórios com NULL

Um parâmetro T-SQL com valor padrão constante (`@p INT = 0`) vira `DEFAULT 0` no PostgreSQL. O T-SQL aceita parâmetros obrigatórios depois de um com padrão (o chamador usa argumentos nomeados ou `DEFAULT`); o PostgreSQL exige que todo parâmetro de entrada, inclusive `INOUT`, depois de um com `DEFAULT` também tenha `DEFAULT`. Esses parâmetros obrigatórios recebem `DEFAULT NULL`, sem reordenar a lista, para não quebrar chamadas posicionais.

## Consequências

- A **Equivalência comportamental** só diverge em chamadas que o SQL Server rejeitaria: omitir um parâmetro obrigatório dá erro lá e vira `NULL` aqui.
- Uma Procedure com resultado vira Function (ADR 0005), onde os `OUT "resultado" REFCURSOR` podem vir depois de parâmetros com `DEFAULT`. Em Procedure o PostgreSQL não aceitaria.
- Valores padrão não constantes (`GETDATE()`, variáveis) são rejeitados, como no SQL Server. O tipo do valor não é verificado: um padrão incompatível com o tipo PostgreSQL falha na criação do objeto.
- Não verificado em PostgreSQL real: um `EXEC` convertido que omite um parâmetro `OUTPUT` com padrão pode falhar em PL/pgSQL, que exige variável para todo `INOUT` em `CALL`.
