# 03: Cursores locais e @@FETCH_STATUS

**What to build:** Uma Procedure pode percorrer uma consulta com um cursor `LOCAL`/`FAST_FORWARD` no padrão `FETCH NEXT … WHILE @@FETCH_STATUS = 0`.

**Blocked by:** 02

**Status:** needs-triage

- [ ] `DECLARE c CURSOR … FOR SELECT`, `OPEN`, `FETCH NEXT FROM c INTO @v`, `CLOSE` e `DEALLOCATE` são convertidos.
- [ ] `@@FETCH_STATUS = 0` é aceito só depois de um `FETCH` e corresponde a `FOUND`; as demais formas são rejeitadas.
- [ ] Os testes cobrem cursor vazio, com uma linha e com várias linhas.
