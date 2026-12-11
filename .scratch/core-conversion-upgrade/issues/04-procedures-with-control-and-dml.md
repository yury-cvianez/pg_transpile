# 04: Converter Procedures com fluxo e alterações de dados

**What to build:** Uma Procedure pode usar variáveis locais e condicionais para executar operações básicas de inserção, atualização e remoção de dados no PostgreSQL.

**Blocked by:** 01 — Converter expressões CASE e IS NULL.

**Status:** resolved

- [x] Procedures aceitam variáveis locais, atribuições e blocos condicionais com múltiplas instruções.
- [x] Comandos `INSERT`, `UPDATE` e `DELETE` suportados preservam alvos, colunas, valores e predicados.
- [x] `CASE` e verificações `IS NULL` funcionam nas expressões suportadas dos comandos.
- [x] A conversão preserva a ordem e o efeito observável dos comandos suportados.
- [x] Comandos ou formas não suportados são rejeitados sem SQL parcial.
- [x] Testes cobrem execução condicional de alterações e combinações dos comandos suportados.
