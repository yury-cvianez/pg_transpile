# 03: Cursores locais e @@FETCH_STATUS

**What to build:** Uma Procedure pode percorrer uma consulta com um cursor `LOCAL`/`FAST_FORWARD` no padrão `FETCH NEXT … WHILE @@FETCH_STATUS = 0`.

**Blocked by:** 02

**Status:** resolved

- [x] `DECLARE c CURSOR … FOR SELECT`, `OPEN`, `FETCH NEXT FROM c INTO @v`, `CLOSE` e `DEALLOCATE` são convertidos.
- [x] `@@FETCH_STATUS` é aceito em qualquer expressão depois de um `FETCH` e lê um status oculto (`0` ou `-1`), atualizado por cada `FETCH`. Antes de qualquer `FETCH`, é rejeitado.
- [x] Os testes cobrem cursor vazio, com uma linha e com várias linhas.

## Comments

- O `FETCH` grava num `RECORD` oculto e só atribui às variáveis quando encontra linha, como no T-SQL. `@@FETCH_STATUS` vem de um status oculto (`0`/`-1`).
- `OPEN` deve vir logo depois do `DECLARE CURSOR`, porque o T-SQL fixa os valores das variáveis da consulta no `DECLARE`. Só cursores `LOCAL` são aceitos.
