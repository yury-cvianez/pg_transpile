# 05: SCOPE_IDENTITY, CONVERT, SELECT INTO #tmp e UPDATE … FROM

**What to build:** Uma Procedure pode obter a identidade gerada por um `INSERT`, montar uma tabela temporária com `SELECT … INTO` e atualizar uma tabela a partir de um JOIN com CTE.

**Status:** needs-triage

- [ ] `INSERT …; SET @id = SCOPE_IDENTITY()` vira `INSERT … RETURNING … INTO`, aceito só logo após o `INSERT`.
- [ ] `CONVERT(tipo, expr)` vira `CAST`.
- [ ] `IF OBJECT_ID('tempdb..#x') IS NOT NULL DROP TABLE #x` vira `DROP TABLE IF EXISTS`.
- [ ] `SELECT … INTO #tmp FROM …` vira `CREATE TEMP TABLE … AS`.
- [ ] `;WITH cte AS (…) UPDATE alias SET … FROM tabela alias JOIN cte …` vira `UPDATE … FROM` do PostgreSQL.
