# 02: Converter a Procedure RelatorioVendasClientes

**What to build:** O usuário consegue converter a Procedure `RelatorioVendasClientes` para PostgreSQL e obter o ranking de vendas por cliente para o período informado, incluindo a validação do intervalo de datas.

**Blocked by:** 01: Reconhecer nomes de tabelas temporárias no SQL.

**Status:** resolved

- [x] A validação de datas mantém o erro quando a data inicial é posterior à data final.
- [x] A tabela temporária é criada, preenchida a partir da consulta agregada e descartada com semântica compatível no PostgreSQL.
- [x] O resultado mantém ranking, colunas, filtros, agrupamento e ordenação da procedure de origem.
- [x] Comandos auxiliares `SET NOCOUNT ON` e `THROW` são convertidos ou tratados sem gerar SQL PostgreSQL inválido.
- [x] A migração converte Procedures com `SELECT` de resultado em Functions tabulares e mantém como Procedures as que não retornam linhas.
- [x] Erros de sintaxe não suportada continuam identificando a procedure e não instalam conversão parcial.
- [x] Testes cobrem a conversão e o resultado gerado para o exemplo completo.

## Comments

- Functions tabulares usam os metadados SQL Server das colunas retornadas; para o exemplo com tabela temporária, os tipos são inferidos da declaração da tabela local porque o SQL Server não descreve estaticamente esse resultado.
- `SET NOCOUNT ON/OFF` é tratado como no-op. `THROW` preserva SQLSTATE e mensagem; o estado T-SQL é carregado em `DETAIL`.
- Uma Procedure com vários result sets sequenciais é rejeitada porque uma Function tabular PostgreSQL representa um único formato de resultado.
- O teste completo foi executado pela suíte `python -m unittest discover`.
