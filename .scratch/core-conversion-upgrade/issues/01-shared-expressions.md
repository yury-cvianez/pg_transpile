# 01: Converter expressões CASE e IS NULL

**What to build:** Functions, Procedures e Views suportadas podem usar expressões condicionais `CASE` e verificações `IS NULL`, com o mesmo resultado observável no PostgreSQL.

**Blocked by:** None (can start immediately).

**Status:** resolved

- [x] `CASE` pesquisado e `CASE` simples são convertidos com seus ramos `WHEN`, `THEN`, `ELSE` e `END`.
- [x] Verificações `IS NULL` e `IS NOT NULL` são convertidas preservando a semântica de valores nulos.
- [x] As construções funcionam nos contextos de expressão já suportados em Functions, Procedures e Views.
- [x] Sintaxe não suportada gera erro de conversão sem emitir uma definição parcial.
- [x] Testes cobrem resultados de conversão e precedência em combinações com expressões existentes.
