# Funções de data seguem us_english e DATEFIRST 7

As funções de data do T-SQL dependem de configurações da sessão SQL Server: `DATEPART(WEEKDAY)` e `DATEPART(WEEK)` dependem de `@@DATEFIRST`, e `DATENAME` depende de `@@LANGUAGE`. O transpilador fixa as configurações do servidor de origem, verificadas em 2026-12-12: `us_english` e `DATEFIRST 7` (a semana começa no domingo). Os nomes vêm de `to_char` com `FMMonth`/`FMDay`, sempre em inglês, independentemente de `lc_time`.

`DATEADD`, `DATEDIFF`, `DATEPART`, `DATENAME`, `YEAR`, `MONTH`, `DAY`, `DATEFROMPARTS`, `EOMONTH`, `GETUTCDATE` e `FORMAT` são convertidas em `pg_transpile/sql/dates.py`. `DATEDIFF` conta fronteiras cruzadas, como no SQL Server: `DATEDIFF(YEAR, '2024-12-31', '2025-01-01')` dá 1. As partes de hora são calculadas sobre `TIMESTAMP`, sem fuso horário. `FORMAT` só aceita padrão de data literal com `yyyy`, `yy`, `MM`, `dd`, `HH`, `hh`, `mm`, `ss` e `fff`, sem argumento de cultura.

A conversão foi comparada com o SQL Server de origem e o PostgreSQL 17 de destino em 601 expressões. Os valores coincidem.

## Consequências

- Uma sessão de origem com outro `DATEFIRST` ou idioma teria resultados diferentes dos convertidos.
- `DATEADD` sobre um `DATE` devolve `TIMESTAMP` no PostgreSQL, e não `DATE` como no SQL Server. O valor é o mesmo. Atribuições a variáveis e colunas de `RETURNS TABLE` convertem o tipo, mas uma coluna de cursor de resultado ou de tabela temporária fica `TIMESTAMP`.
- Uma data em texto literal (`'2024-01-01'`) vira `CAST(… AS TIMESTAMP)`, porque o T-SQL a lê como `DATETIME` e, no PostgreSQL, um literal sem tipo é ambíguo entre as sobrecargas de data e hora.
- `DATEADD` com quantidade fracionária: o T-SQL trunca o número, e `n * INTERVAL` não trunca.
- Partes de data menores que segundo (`MILLISECOND`, `NANOSECOND`…) e `TZOFFSET` são rejeitadas.
