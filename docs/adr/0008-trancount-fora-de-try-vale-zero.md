# @@TRANCOUNT fora de BEGIN TRY/CATCH vale 0

Procedures do SQL Server costumam se proteger contra uma transação externa, por exemplo `IF @@TRANCOUNT > 0 THROW …, 'Execute esta procedure fora de uma transação existente.'`, porque elas mesmas fazem `COMMIT`. Na conversão (ADR 0002) a rotina nunca abre nem confirma uma transação: ela roda na transação de quem chama. E o PL/pgSQL não tem um jeito confiável de saber se quem chama abriu uma transação explícita.

Decisão: fora de `BEGIN TRY/CATCH`, `@@TRANCOUNT` vira a constante `0`. É o número de transações que a própria rotina convertida mantém abertas ali, já que comandos de transação fora do padrão do ADR 0002 são rejeitados. Dentro de `BEGIN TRY/CATCH`, onde a rotina de origem pode ter uma transação aberta, `@@TRANCOUNT` só é aceito no padrão `IF @@TRANCOUNT > 0 ROLLBACK`.

## Consequências

- A guarda contra transação externa nunca dispara. No SQL Server, chamar a Procedure dentro de uma transação dá erro; no PostgreSQL, a rotina roda e suas alterações ficam com a transação de quem chama. Esse é o comportamento seguro na conversão, porque a rotina não confirma nada sozinha.
- Ler o valor também dá 0: `SET @n = @@TRANCOUNT` ou um log com `@@TRANCOUNT` registram 0 mesmo quando quem chama tem uma transação aberta.
- Código que dependa de `@@TRANCOUNT` para outra coisa fora de TRY/CATCH (por exemplo, `IF @@TRANCOUNT = 0 BEGIN TRANSACTION`) continua rejeitado pelo controle de transação, não por `@@TRANCOUNT`.
