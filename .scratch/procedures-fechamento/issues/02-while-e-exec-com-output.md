# 02: WHILE e chamada de Procedure com EXEC … OUTPUT

**What to build:** Uma Procedure pode repetir comandos com `WHILE` e chamar outra Procedure com argumentos nomeados e `OUTPUT`, recebendo os valores de volta.

**Status:** needs-triage

- [ ] `WHILE cond BEGIN … END` vira `WHILE … LOOP … END LOOP`.
- [ ] `EXEC schema.proc @p = valor, @q = @v OUTPUT` vira `CALL` com argumentos nomeados, e os valores `INOUT` voltam para as variáveis.
- [ ] Argumentos sem `OUTPUT` não alteram a variável do chamador.
- [ ] Os testes cobrem `WHILE` aninhado com `IF`, e `EXEC` com e sem `OUTPUT`.
