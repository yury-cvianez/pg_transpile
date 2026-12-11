# 05: SCOPE_IDENTITY, CONVERT, SELECT INTO #tmp e UPDATE … FROM

**What to build:** Uma Procedure pode obter a identidade gerada por um `INSERT`, montar uma tabela temporária com `SELECT … INTO` e atualizar uma tabela a partir de um JOIN com CTE.

**Status:** resolved

- [x] `INSERT … VALUES …; SET @id = SCOPE_IDENTITY()` vira `currval` da sequência identity/serial da tabela. Só é aceito logo após o `INSERT … VALUES`.
- [x] `CONVERT(tipo, expr)` vira `CAST`.
- [x] `IF OBJECT_ID('tempdb..#x') IS NOT NULL DROP TABLE #x` vira `DROP TABLE IF EXISTS`.
- [x] `SELECT … INTO #tmp FROM …` vira `CREATE TEMP TABLE … AS`.
- [x] `;WITH cte AS (…) UPDATE alias SET … FROM tabela alias JOIN cte …` vira `UPDATE … FROM` do PostgreSQL.

## Comments

- `SCOPE_IDENTITY()` só é aceito logo depois de `INSERT … VALUES` e vira `currval` da sequência identity/serial da tabela, que não é afetada por sequências usadas em triggers.
- `OBJECT_ID('tempdb..#x')` vira `to_regclass('pg_temp."x"')`.
- Limitação: se a coluna usar uma sequência que não pertence à tabela (sem `OWNED BY`), `pg_get_serial_sequence` não a encontra e o resultado é NULL, sem erro. Colunas `IDENTITY` e `serial` sempre têm a sequência associada.
- `CONVERT` para tipo inteiro trunca como o SQL Server (`trunc(CAST(x AS NUMERIC))`). `CONVERT` para `CHAR`/`VARCHAR` sem tamanho usa 30. `CONVERT` para `BIT` é rejeitado.
