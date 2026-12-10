# 04: Migrar Views selecionadas

**What to build:** O usuário converte e cria no PostgreSQL as Views selecionadas, preservando colunas e linhas observáveis quando suportadas.

**Blocked by:** 01: Conectar aos bancos e selecionar objetos; 02: Criar o núcleo de análise e conversão SQL.

**Status:** ready-for-agent

- [ ] Uma View suportada é lida do SQL Server, convertida e criada no banco e schema de destino.
- [ ] Identificadores preservam a grafia original e recebem aspas PostgreSQL quando necessário.
- [ ] Uma conversão não suportada informa o nome da View e o trecho não convertido; o objeto não é criado parcialmente.
- [ ] Uma falha de criação informa o nome do objeto, o SQL convertido e o erro do PostgreSQL, e o processamento continua para as demais Views.
- [ ] Uma View existente no destino não é substituída.
- [ ] O fluxo é verificado pela Interface de `MigrationRun`, cobrindo criação e falhas observáveis.
