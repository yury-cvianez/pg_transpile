# 02: Converter Views com JOINs

**What to build:** Uma View pode combinar tabelas relacionadas usando junções internas ou à esquerda e referenciar tabelas e colunas por alias.

**Blocked by:** 01 — Converter expressões CASE e IS NULL.

**Status:** resolved

- [x] Views convertem `INNER JOIN` e `LEFT JOIN` com condições `ON`.
- [x] Aliases de tabelas e referências qualificadas a colunas são preservados corretamente.
- [x] Expressões `CASE` e verificações `IS NULL` podem aparecer nos contextos suportados da View.
- [x] Formas não suportadas de JOIN são rejeitadas com erro de conversão, sem SQL parcial.
- [x] Testes cobrem Views com uma ou mais junções e predicados associados.
