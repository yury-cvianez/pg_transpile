# 05: Migrar Procedures selecionadas

**What to build:** O usuário converte e cria no PostgreSQL as Procedures selecionadas, preservando resultados e efeitos observáveis quando suportadas.

**Blocked by:** 01: Conectar aos bancos e selecionar objetos; 02: Criar o núcleo de análise e conversão SQL.

**Status:** resolved

- [x] Uma Procedure suportada é lida do SQL Server, convertida e criada no banco e schema de destino.
- [x] Identificadores preservam a grafia original e recebem aspas PostgreSQL quando necessário.
- [x] Uma conversão não suportada informa o nome da Procedure e o trecho não convertido; o objeto não é criado parcialmente.
- [x] Uma falha de criação informa o nome do objeto, o SQL convertido e o erro do PostgreSQL, e o processamento continua para as demais Procedures.
- [x] Uma Procedure existente no destino não é substituída.
- [x] O fluxo é verificado pela Interface de `MigrationRun`, cobrindo criação e falhas observáveis sem executar Procedures para comparar resultados.

## Comments

- Desde `procedures-fechamento`, a forma de destino depende da Procedure. Uma Procedure com `SELECT` de resultado e sem `OUTPUT` vira Function tabular. Uma com `OUTPUT` continua Procedure e devolve as linhas num `OUT REFCURSOR` (ADR 0003).
