# 03: Converter Functions com blocos de controle completos

**What to build:** Uma Function escalar pode calcular seu resultado por meio de variáveis locais e múltiplas instruções em blocos condicionais, retornando o valor determinado pelo fluxo executado.

**Blocked by:** 01 — Converter expressões CASE e IS NULL.

**Status:** resolved

- [x] Functions aceitam múltiplas instruções por ramo condicional e blocos condicionais aninhados.
- [x] Declarações e referências a variáveis locais preservam tipo e escopo.
- [x] A Function converte para um corpo PostgreSQL cujo retorno corresponde ao caminho executado.
- [x] `CASE` e verificações `IS NULL` funcionam em condições, atribuições e expressões de retorno.
- [x] Comandos e formatos de bloco não suportados são rejeitados sem SQL parcial.
- [x] Testes cobrem caminhos alternativos, aninhamento e retorno.
