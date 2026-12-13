# UPDLOCK vira FOR UPDATE antes do SELECT

`SELECT … FROM t WITH (UPDLOCK, HOLDLOCK)` no SQL Server trava, até o fim da transação, as linhas lidas e o intervalo de chaves da consulta. Assim, outra sessão não altera essas linhas nem insere novas que a consulta enxergaria. O PostgreSQL não tem trava de intervalo. A dica vira uma trava das linhas lidas:

```sql
PERFORM 1 FROM t AS "T" WHERE <mesmo predicado> FOR UPDATE OF "T";
-- depois, o SELECT original, sem alteração
```

A trava é um comando separado porque o PostgreSQL rejeita `FOR UPDATE` junto com agregações, `GROUP BY` ou `DISTINCT`, e o caso comum é `SELECT @n = COUNT(*) … WITH (UPDLOCK, HOLDLOCK)`. Só as tabelas com a dica entram em `FOR UPDATE OF`. A trava dura até o fim da transação de quem chama (ADR 0002).

São aceitas as dicas `UPDLOCK`, `HOLDLOCK` e `ROWLOCK`, sempre com `UPDLOCK`, e só em `SELECT` de comando de Procedure (de resultado, de atribuição ou `SELECT … INTO`). As demais dicas (`NOLOCK`, `HOLDLOCK` sozinho, …) e a dica em View, Function, subconsulta, CTE ou tabela do lado opcional de um `LEFT JOIN` são rejeitadas. Também é rejeitado o `SELECT` com a dica que tem `WITH` (a trava separada não carrega as CTEs) ou `TOP` (a trava cobriria todas as linhas do predicado, não só as `n` primeiras; ver ADR 0011). Todas essas regras ficam na validação do parser; o converter só gera a trava.

## Consequências

- **A proteção de intervalo do `HOLDLOCK` se perde.** Outra transação pode inserir uma linha que satisfaz o predicado entre a trava e o fim da transação. Por exemplo, um pagamento novo para o pedido que está sendo cancelado. Se isso importar, a regra tem de vir de outro mecanismo no destino, como uma constraint, `SERIALIZABLE` ou uma trava no registro pai.
- O predicado é avaliado duas vezes, uma na trava e outra na consulta. Em `READ COMMITTED` a consulta usa um snapshot novo, mas as linhas travadas não mudam entre os dois comandos.
- Ler linhas travadas por outra transação espera, como no SQL Server.
- **Fora de transação explícita a trava dura mais.** No SQL Server, sem `BEGIN TRANSACTION` (ou depois do `COMMIT`, ou no CATCH depois do `ROLLBACK`), a trava é liberada no fim do próprio comando. No destino ela dura até o fim da transação de quem chama. O resultado lido é o mesmo, mas outras sessões podem esperar mais.
