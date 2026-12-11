# TRY/CATCH com transação explícita vira bloco EXCEPTION

O PL/pgSQL não permite `COMMIT` nem `ROLLBACK` dentro de um bloco com `EXCEPTION`, e um `BEGIN TRY … END TRY BEGIN CATCH … END CATCH` só tem equivalente em PL/pgSQL como bloco `EXCEPTION`. Por isso, o transpilador converte o padrão canônico do SQL Server

```sql
BEGIN TRY
    BEGIN TRANSACTION;
    …
    COMMIT TRANSACTION;
    SELECT …;            -- opcional: só SELECT de resultado depois do COMMIT
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;   -- ou ROLLBACK; sempre o primeiro comando
    …                    -- sem DML
    THROW;               -- opcional
END CATCH
```

em `BEGIN … EXCEPTION WHEN OTHERS THEN … END`. Ele descarta `BEGIN TRANSACTION`, `COMMIT` e o `ROLLBACK` do CATCH: o subbloco desfaz as alterações quando há erro, e a confirmação fica com a transação de quem chama (o `CALL`). `THROW;` vira `RAISE;`, que repassa o erro com o mesmo SQLSTATE. `SET XACT_ABORT ON` não gera nada, porque o PostgreSQL já aborta a transação em qualquer erro. `SET XACT_ABORT OFF` é rejeitado.

Um `BEGIN TRY` **sem** transação só é aceito se não alterar dados. No SQL Server, cada comando que já rodou fica confirmado quando um comando seguinte falha, e o bloco `EXCEPTION` desfaria todos.

Dentro de um `BEGIN TRY` com transação, `RETURN` é rejeitado, porque no SQL Server deixaria a transação aberta. `SELECT` de resultado só é aceito depois do `COMMIT`: antes dele, as linhas chegariam a quem chama mesmo que um erro posterior desfizesse o trabalho.

Fora desse padrão, comandos de transação, `@@TRANCOUNT` e DML dentro do CATCH são rejeitados. O motivo da proibição de DML no CATCH: no SQL Server o DML depois do `ROLLBACK` é confirmado mesmo que o erro seja repassado, enquanto no PostgreSQL o `RAISE;` desfaz esse DML junto com a transação de quem chama.

## Consequências

- O momento do `COMMIT` muda. A Procedure convertida não confirma nada sozinha. Se quem chama estiver numa transação explícita, as alterações só valem quando ela for confirmada.
- No SQL Server, se o `SELECT` posterior ao `COMMIT` falhar, o trabalho já confirmado permanece. Na conversão, tudo é desfeito. Abrir o cursor de resultado não executa a consulta, então essa falha só aparece no `FETCH` de quem chama, depois do `CALL`.
- Valores de variáveis e de parâmetros `INOUT` alterados no TRY permanecem no CATCH, como no SQL Server.
