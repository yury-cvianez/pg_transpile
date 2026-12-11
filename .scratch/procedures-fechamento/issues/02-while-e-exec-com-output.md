# 02: WHILE e chamada de Procedure com EXEC … OUTPUT

**What to build:** Uma Procedure pode repetir comandos com `WHILE` e chamar outra Procedure com argumentos nomeados e `OUTPUT`, recebendo os valores de volta.

**Status:** resolved

- [x] `WHILE cond BEGIN … END` vira `WHILE … LOOP … END LOOP`.
- [x] `EXEC schema.proc @p = valor, @q = @v OUTPUT` vira `CALL` com argumentos nomeados, e os valores `INOUT` voltam para as variáveis.
- [x] Argumentos sem `OUTPUT` não alteram a variável do chamador.
- [x] Os testes cobrem `WHILE` aninhado com `IF`, e `EXEC` com e sem `OUTPUT`.

## Comments

- Um argumento-variável sem `OUTPUT` é passado por uma cópia oculta (`__copy_<var>`). O `CALL` do PL/pgSQL escreve os valores `INOUT` de volta em qualquer variável, inclusive entre parênteses ou com `CAST`, e não aceita subconsulta como argumento (verificado no PostgreSQL 17).
- `SELECT` de resultado dentro de `WHILE` é rejeitado.
- Limitação: os nomes de argumento são enviados como foram escritos no `EXEC`. No PostgreSQL eles diferenciam maiúsculas de minúsculas, então um nome com grafia diferente da do parâmetro falha no `CALL`.
