# sp_executesql com texto fixo vira o próprio comando

SQL dinâmico continua rejeitado em geral: o texto pode ser montado em tempo de execução, e não há o que converter antes disso. `EXEC (…)` segue rejeitado.

`EXEC sp_executesql` é aceito quando o texto é fixo, e então vira o próprio comando, convertido como qualquer outro. O texto é fixo quando é:

- um literal (`EXEC sp_executesql N'…'`); ou
- uma variável cuja última atribuição no mesmo bloco, antes do `EXEC`, é um literal (`SET @SQL = N'…'` ou `DECLARE @SQL … = N'…'`), sem nenhum comando entre os dois que possa alterá-la (`SET`, `SELECT @SQL =`, `FETCH … INTO`, `EXEC … OUTPUT`, inclusive dentro de `IF` ou `WHILE`). Uma atribuição em outro bloco (fora do `IF` ou do `WHILE` que contém o `EXEC`) não conta: dentro de um laço, a variável poderia mudar entre uma execução e outra.

O texto deve conter um único `INSERT`, `UPDATE` ou `DELETE`. Um `CREATE TABLE #t` ou `SELECT … INTO #t` no texto criaria uma tabela que, no SQL Server, some ao fim do lote dinâmico. Uma consulta de resultado mudaria o tipo do Objeto de destino (ADR 0005). Por isso, os dois ficam de fora.

Cada parâmetro declarado (`N'@Estado CHAR(2), …'`) deve receber a variável de mesmo nome e mesmo tipo (`@Estado = @Estado`, ou posicional na ordem declarada). Assim, o texto convertido lê a própria variável, e a conversão para o tipo do parâmetro não muda o valor. O texto não pode usar outra variável, porque no SQL Server ele não enxerga as variáveis de quem chama, nem `@@` variáveis. Parâmetro `OUTPUT` é rejeitado. Um texto que não cabe no tipo da variável é rejeitado, porque o SQL Server o truncaria na atribuição.

## Consequências

- A atribuição `SET @SQL = N'…'` continua no código convertido, sem efeito além do valor da variável.
- No SQL Server, nomes sem schema no texto dinâmico são resolvidos pelo schema padrão de quem executa, e não pelo contexto da Procedure. Na conversão, eles seguem a mesma regra dos nomes do código estático (schema de origem → schema de destino).
- Um erro de conversão dentro do texto aponta para a posição do `EXEC sp_executesql`, com o prefixo "SQL dinâmico:".
- O comando passa pelas mesmas regras de qualquer comando. Por exemplo, dentro de `BEGIN CATCH` ele continua rejeitado (ADR 0002).
