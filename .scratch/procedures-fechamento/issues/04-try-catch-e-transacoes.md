# 04: TRY/CATCH, transações explícitas e THROW;

**What to build:** Uma Procedure com `BEGIN TRY … BEGIN TRANSACTION … COMMIT … END TRY BEGIN CATCH … ROLLBACK … THROW; END CATCH` preserva a atomicidade e repassa o erro.

**Status:** resolved

Exige uma decisão de arquitetura (ADR). O PL/pgSQL não permite `COMMIT` dentro de um bloco com `EXCEPTION`. Um caminho possível é converter `TRY/CATCH` em `BEGIN … EXCEPTION WHEN OTHERS`, descartar o controle explícito de transação e deixar a atomicidade com o subbloco e a transação do chamador. Isso muda o momento do `COMMIT`.

- [x] ADR registrado com a semântica escolhida para `TRY/CATCH`, `BEGIN TRAN`/`COMMIT`/`ROLLBACK`, `@@TRANCOUNT` e `SET XACT_ABORT ON`.
- [x] `THROW;` sem argumentos repassa o erro original (`RAISE;`).
- [x] Os testes cobrem a conversão do caminho de sucesso e do de erro.
- [ ] Verificar o estado dos dados depois de cada caminho executando no PostgreSQL (não feito).

## Comments

- ADR 0002. `TRY` sem transação que altera dados também é rejeitado, porque no T-SQL os comandos que já rodaram persistem e o bloco `EXCEPTION` desfaria todos.
