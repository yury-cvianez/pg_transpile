# Pesquisa: escopo do protótipo de parser T-SQL

## Conclusão

`prototype-parser.html` demonstra uma AST externa mínima, não um parser das gramáticas de `CREATE FUNCTION`, `CREATE VIEW` ou `CREATE PROCEDURE`. Isso combina com o aviso explícito da página de que os exemplos são mínimos e os corpos não são validados nem convertidos. A demonstração é útil para discutir uma fronteira de análise, mas não sustenta por si só reconhecimento correto de definições T-SQL nem geração de objetos PostgreSQL.

## O que a gramática oficial exige antes de `AS`

- **Function:** no SQL Server, uma função escalar contém nome, lista de parâmetros, `RETURNS` com tipo, opções opcionais `WITH`, e só então `AS` opcional e o corpo. Funções table-valued têm formas diferentes: inline usa `RETURNS TABLE` e `RETURN select_stmt`; multi-statement declara uma variável de retorno `TABLE` antes do corpo. A documentação também lista função CLR com `AS EXTERNAL NAME`. Logo, ler tudo até o primeiro token `AS` como um campo `name` inclui parâmetros, tipo de retorno e opções no nome; ainda assim, não modela essas partes. [Microsoft: CREATE FUNCTION (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-function-transact-sql?view=sql-server-ver17)
- **View:** o nome pode ser seguido por uma lista de colunas, atributos `WITH` como `ENCRYPTION`, `SCHEMABINDING` ou `VIEW_METADATA`, e a consulta começa em `AS`. Há também `WITH CHECK OPTION` depois da consulta. A gramática varia entre SQL Server, Synapse e Fabric, então a plataforma alvo precisa ser definida. [Microsoft: CREATE VIEW (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-view-transact-sql?view=sql-server-ver17)
- **Procedure:** depois do nome podem vir o número opcional de procedimento, parâmetros (com tipos, valores padrão, `OUTPUT`, `READONLY` etc.), opções `WITH` e `FOR REPLICATION`; `AS` inicia as instruções. CLR procedure usa `AS EXTERNAL NAME`, e procedure compilada nativamente tem uma forma `BEGIN ATOMIC WITH`. [Microsoft: CREATE PROCEDURE (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-procedure-transact-sql?view=sql-server-ver17)

Consequentemente, procurar o primeiro token chamado `AS` sem estado gramatical não identifica de modo seguro o separador entre cabeçalho e corpo. O parser precisa primeiro reconhecer a estrutura específica de cada tipo e as opções da variante de SQL Server suportada. A própria gramática admite `AS` opcional em parâmetros de function; `EXECUTE AS` também aparece em opções de procedure. (Fontes: [CREATE FUNCTION](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-function-transact-sql?view=sql-server-ver17), [CREATE PROCEDURE](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-procedure-transact-sql?view=sql-server-ver17).)

## Limites do corpo opaco

Preservar o corpo como texto/tokens não interpretados é uma fronteira de protótipo defensável, desde que a AST o marque como não analisado e o conversor não alegue equivalência. As gramáticas deixam claro que “corpo” não é uma forma uniforme: uma view tem `select_statement`; procedure tem uma ou mais instruções T-SQL com `BEGIN`/`END` opcionais; function pode ter retorno escalar, `RETURN SELECT` inline ou bloco que popula variável de tabela. [Microsoft: CREATE VIEW](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-view-transact-sql?view=sql-server-ver17), [CREATE PROCEDURE](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-procedure-transact-sql?view=sql-server-ver17), [CREATE FUNCTION](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-function-transact-sql?view=sql-server-ver17)

Copiar o trecho após `AS` não o traduz para PostgreSQL: as formas de destino são diferentes. PostgreSQL define view com `AS query`; procedure e function exigem argumentos e cláusulas como linguagem e aceitam `AS 'definition'` ou `sql_body`, conforme a forma. A sintaxe de uma função PostgreSQL ainda exige que o corpo seja string constante quando usada a forma `AS`; comentários, delimitadores e semântica do corpo não viram automaticamente SQL PostgreSQL válido por retenção textual. [PostgreSQL: CREATE VIEW](https://www.postgresql.org/docs/current/sql-createview.html), [CREATE PROCEDURE](https://www.postgresql.org/docs/current/sql-createprocedure.html), [CREATE FUNCTION](https://www.postgresql.org/docs/current/sql-createfunction.html)

## `CREATE OR ALTER` não é um operador de destino direto

Microsoft documenta `CREATE OR ALTER` como sintaxe de origem para os três tipos (sujeita a versão/plataforma). PostgreSQL documenta `CREATE OR REPLACE` para function, procedure e view, mas não `CREATE OR ALTER`. As regras de substituição também não são idênticas: PostgreSQL não permite trocar nome/argumentos de function/procedure pela cláusula `OR REPLACE`, e `CREATE OR REPLACE VIEW` impõe compatibilidade às colunas existentes. Assim, o booleano `alter` da demo não basta para decidir uma tradução com o mesmo comportamento; isso exige política explícita por tipo e validação dos contratos que o PostgreSQL preserva. [Microsoft: CREATE FUNCTION](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-function-transact-sql?view=sql-server-ver17), [CREATE VIEW](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-view-transact-sql?view=sql-server-ver17), [CREATE PROCEDURE](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-procedure-transact-sql?view=sql-server-ver17); [PostgreSQL: CREATE FUNCTION](https://www.postgresql.org/docs/current/sql-createfunction.html), [CREATE PROCEDURE](https://www.postgresql.org/docs/current/sql-createprocedure.html), [CREATE VIEW](https://www.postgresql.org/docs/current/sql-createview.html)

## Código local consultado

`keywords.py` é uma implementação de tokenização de `sqlparse` com regexes e classificação ampla de vocabulário; não especifica gramática T-SQL e não é autoridade para a sintaxe discutida. No HTML, o conjunto `KEYWORDS` é deliberadamente curto e o lexer omite, por exemplo, comentários de bloco e diretivas/batches `GO`; o parser coleta tokens até `AS`, junta-os como nome e devolve o restante como `UnparsedBody`. Essas observações descrevem o protótipo local; as limitações gramaticais acima são fundamentadas nas documentações oficiais citadas.

## Fontes primárias

- [Microsoft Learn — CREATE FUNCTION (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-function-transact-sql?view=sql-server-ver17)
- [Microsoft Learn — CREATE VIEW (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-view-transact-sql?view=sql-server-ver17)
- [Microsoft Learn — CREATE PROCEDURE (Transact-SQL)](https://learn.microsoft.com/en-us/sql/t-sql/statements/create-procedure-transact-sql?view=sql-server-ver17)
- [PostgreSQL — CREATE FUNCTION](https://www.postgresql.org/docs/current/sql-createfunction.html)
- [PostgreSQL — CREATE VIEW](https://www.postgresql.org/docs/current/sql-createview.html)
- [PostgreSQL — CREATE PROCEDURE](https://www.postgresql.org/docs/current/sql-createprocedure.html)
