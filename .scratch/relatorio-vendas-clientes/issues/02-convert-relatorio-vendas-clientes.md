# 02: Converter a Procedure RelatorioVendasClientes

**What to build:** O usuário consegue converter a Procedure `RelatorioVendasClientes` para PostgreSQL e obter o ranking de vendas por cliente para o período informado, incluindo a validação do intervalo de datas.

**Blocked by:** 01: Reconhecer nomes de tabelas temporárias no SQL.

**Status:** resolved

- [x] A validação de datas mantém o erro quando a data inicial é posterior à data final.
- [x] A tabela temporária é criada, preenchida a partir da consulta agregada e descartada com semântica compatível no PostgreSQL.
- [x] O resultado mantém ranking, colunas, filtros, agrupamento e ordenação da procedure de origem.
- [x] Comandos auxiliares `SET NOCOUNT ON` e `THROW` são convertidos ou tratados sem gerar SQL PostgreSQL inválido.
- [x] Cada conjunto de resultados de Procedure é retornado por um cursor de saída, mantendo a Procedure PostgreSQL.
- [x] Erros de sintaxe não suportada continuam identificando a procedure e não instalam conversão parcial.
- [x] Testes cobrem a conversão e o resultado gerado para o exemplo completo.

## Comments

- A tabela temporária usa `ON COMMIT DROP` enquanto o cursor de saída está aberto; a chamada precisa ocorrer dentro de transação, fazer `FETCH` e fechar os cursores antes de reutilizar a Procedure, e então executar `COMMIT`.
- `SET NOCOUNT ON/OFF` é tratado como no-op. `THROW` preserva SQLSTATE e mensagem; o estado T-SQL é carregado em `DETAIL`.
- O teste completo foi executado pela suíte `python -m unittest discover`.
