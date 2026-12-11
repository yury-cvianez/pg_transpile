# 02: Converter a Procedure RelatorioVendasClientes

**What to build:** O usuário consegue converter a Procedure `RelatorioVendasClientes` para PostgreSQL e obter o ranking de vendas por cliente para o período informado, incluindo a validação do intervalo de datas.

**Blocked by:** 01: Reconhecer nomes de tabelas temporárias no SQL.

**Status:** ready-for-agent

- [ ] A validação de datas mantém o erro quando a data inicial é posterior à data final.
- [ ] A tabela temporária é criada, preenchida a partir da consulta agregada e descartada com semântica compatível no PostgreSQL.
- [ ] O resultado mantém ranking, colunas, filtros, agrupamento e ordenação da procedure de origem.
- [ ] Comandos auxiliares `SET NOCOUNT ON` e `THROW` são convertidos ou tratados sem gerar SQL PostgreSQL inválido.
- [ ] Erros de sintaxe não suportada continuam identificando a procedure e não instalam conversão parcial.
- [ ] Testes cobrem a conversão e o resultado gerado para o exemplo completo.
