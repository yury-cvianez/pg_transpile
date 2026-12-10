# 01: Conectar aos bancos e selecionar objetos

**What to build:** O usuário conecta o transpilador ao SQL Server 2022 e ao PostgreSQL 17 ou 18 usando o arquivo de credenciais e escolhe quais objetos de origem quer migrar.

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] O arquivo de credenciais identifica conexões, bancos e schemas de origem e destino; o transpilador conecta aos dois bancos e valida os pré-requisitos do destino sem criar bancos ou schemas.
- [ ] O transpilador lista os objetos na ordem Function, View e Procedure, permitindo selecionar nomes específicos ou todos em cada tipo.
- [ ] Falhas de conexão ou configuração são apresentadas antes do processamento de objetos.
- [ ] O comportamento do fluxo é verificado pela Interface de `MigrationRun`, usando adapters em memória para os bancos.
