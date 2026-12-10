# 06: Migrar lotes respeitando dependências

**What to build:** O usuário migra uma seleção mista de Functions, Views e Procedures; o transpilador cria primeiro as dependências resolvidas, sinaliza as pendentes e continua com objetos independentes.

**Blocked by:** 03: Migrar Functions selecionadas; 04: Migrar Views selecionadas; 05: Migrar Procedures selecionadas.

**Status:** ready-for-agent

- [ ] As dependências entre objetos selecionados são ordenadas antes da criação, preservando as definições de cada tipo.
- [ ] Antes de criar um objeto, as dependências necessárias são verificadas no PostgreSQL de destino; referências ao banco e schema de origem mapeados usam o destino configurado, e referências a outros schemas são verificadas pelo nome qualificado correspondente.
- [ ] Uma dependência em outro banco SQL Server é sinalizada como não resolvida na primeira versão; o transpilador não tenta reescrevê-la para acesso remoto.
- [ ] Um objeto inicialmente bloqueado recebe uma única nova tentativa no final do processamento, em ordem de dependência; se continuar falhando, seu nome e a dependência pendente são informados.
- [ ] Falhas de dependência não interrompem objetos independentes, e nenhuma definição parcial é criada.
- [ ] O fluxo combinado é verificado pela Interface de `MigrationRun`, incluindo a ordem, a única repetição e o relatório por objeto.
