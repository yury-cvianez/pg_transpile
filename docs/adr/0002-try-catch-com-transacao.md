# TRY/CATCH com transação explícita vira bloco EXCEPTION

O PL/pgSQL não permite `COMMIT` nem `ROLLBACK` dentro de um bloco com `EXCEPTION`, e um `BEGIN TRY … END TRY BEGIN CATCH … END CATCH` só tem equivalente em PL/pgSQL como bloco `EXCEPTION`. Por isso, o transpilador converte o padrão canônico do SQL Server

```sql
BEGIN TRY
    BEGIN TRANSACTION;
    …
    COMMIT TRANSACTION;
    SELECT …;            -- opcional: só SELECT de resultado ou SET de variável depois do COMMIT
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;   -- ou IF XACT_STATE() <> 0 ROLLBACK, ou ROLLBACK; sempre o primeiro comando
    …                    -- sem DML; ERROR_MESSAGE() vira SQLERRM
    THROW;               -- opcional
END CATCH
```

em `BEGIN … EXCEPTION WHEN OTHERS THEN … END`. Ele descarta `BEGIN TRANSACTION`, `COMMIT` e o `ROLLBACK` do CATCH: o subbloco desfaz as alterações quando há erro, e a confirmação fica com a transação de quem chama (o `CALL`). `THROW;` vira `RAISE;`, que repassa o erro com o mesmo SQLSTATE. `SET XACT_ABORT ON` não gera nada, porque o PostgreSQL já aborta a transação em qualquer erro. `SET XACT_ABORT OFF` é rejeitado.

Um `BEGIN TRY` **sem** transação só é aceito se não alterar dados. No SQL Server, cada comando que já rodou fica confirmado quando um comando seguinte falha, e o bloco `EXCEPTION` desfaria todos.

Dentro de um `BEGIN TRY` com transação, `RETURN` é rejeitado, porque no SQL Server deixaria a transação aberta. `SELECT` de resultado só é aceito depois do `COMMIT`: antes dele, as linhas chegariam a quem chama mesmo que um erro posterior desfizesse o trabalho.

Fora desse padrão, comandos de transação, `@@TRANCOUNT` e DML dentro do CATCH são rejeitados. O motivo da proibição de DML no CATCH: no SQL Server o DML depois do `ROLLBACK` é confirmado mesmo que o erro seja repassado, enquanto no PostgreSQL o `RAISE;` desfaz esse DML junto com a transação de quem chama.

### Tabelas temporárias e resultados com CATCH que relança

Atualização de 2026-12-12. Um `BEGIN TRY` sem transação também aceita operações em tabela temporária (`CREATE TABLE #t`, `SELECT … INTO #t`, `DROP TABLE [IF EXISTS] #t`, DML em `#t`) e `SELECT` de resultado, desde que o `BEGIN CATCH` termine com `THROW`. Nesse caso a rotina termina com erro nos dois bancos: as tabelas temporárias somem e quem chama recebe o erro, então o que o bloco `EXCEPTION` desfaz nunca é observado. Sem esse `THROW`, continua rejeitado, porque o PostgreSQL desfaria a tabela temporária e fecharia o cursor de resultado enquanto a rotina seguiria executando.

No `BEGIN CATCH`, só `DROP TABLE IF EXISTS #t` é aceito. O PostgreSQL desfaz o bloco antes de executar o `EXCEPTION`, então uma tabela temporária criada no `TRY` já não existe no `CATCH`. Ler, alterar ou remover sem `IF EXISTS` daria um erro diferente do original, e criar uma tabela temporária teria efeito diferente do SQL Server. `DROP TABLE IF EXISTS` tem o mesmo resultado final nos dois bancos.

### Validação antes da transação e DROP de tabela temporária depois do COMMIT

Atualização de 2026-12-12. O `BEGIN TRANSACTION` não precisa mais ser o primeiro comando do `BEGIN TRY`. Antes dele, o `TRY` aceita comandos que não alteram dados nem retornam resultado, como a validação `IF … THROW` e `SET` de variável. Um erro ali vai para o `CATCH` com `@@TRANCOUNT = 0` no SQL Server. No PostgreSQL, o bloco `EXCEPTION` não tem o que desfazer. Nesse caso o `CATCH` deve começar com `IF @@TRANCOUNT > 0 ROLLBACK` (ou `IF XACT_STATE() <> 0 ROLLBACK`): um `ROLLBACK` sem guarda falharia no SQL Server sem transação aberta (erro 3903) e trocaria o erro original, enquanto o PostgreSQL repassaria o original. Alteração de dados ou tabela temporária antes do `BEGIN TRANSACTION` continua rejeitada, porque o SQL Server a manteria depois de um erro e o bloco `EXCEPTION` a desfaria.

Depois do `COMMIT`, `DROP TABLE #t` também é aceito, mas só quando o `CATCH` termina com `THROW`. Se um erro posterior ocorrer, a rotina termina com erro nos dois bancos e a tabela temporária deixa de existir em ambos. Sem o `THROW`, a rotina seguiria e o PostgreSQL teria desfeito o `DROP`. Com resultados em cursor, o `DROP` vira `ON COMMIT DROP` (ADR 0005), porque o cursor ainda lê a tabela depois do retorno.

O DML no `CATCH` continua rejeitado. Um log de erro gravado depois do `ROLLBACK` e antes do `THROW` persiste no SQL Server e seria desfeito no PostgreSQL.

## Consequências

- O momento do `COMMIT` muda. A Procedure convertida não confirma nada sozinha. Se quem chama estiver numa transação explícita, as alterações só valem quando ela for confirmada.
- No SQL Server, se o `SELECT`, `SET` ou `DROP TABLE #t` posterior ao `COMMIT` falhar, o trabalho já confirmado permanece. Na conversão, tudo é desfeito, porque a rotina não confirma nada sozinha. O `SET` de variável foi aceito depois do `COMMIT` em 2026-12-12, pelo mesmo motivo do `SELECT`: não altera dados. Abrir o cursor de resultado não executa a consulta, então essa falha só aparece no `FETCH` de quem chama, depois do `CALL`.
- Com `SELECT` de resultado num `BEGIN TRY` cujo `CATCH` relança, o SQL Server pode entregar linhas ao cliente antes do erro. Na conversão, quem chama recebe só o erro.
- Valores de variáveis e de parâmetros `INOUT` alterados no TRY permanecem no CATCH, como no SQL Server.
