# Migração de SQL Server para PostgreSQL

Este contexto transforma objetos SQL Server em objetos PostgreSQL, buscando preservar o comportamento observável para quem os utiliza.

## Linguagem

**Transpilador**:
Ferramenta que traduz definições de objetos do SQL Server para PostgreSQL, preservando o comportamento observável quando a conversão é suportada.
_Evitar_: migrador de dados; o objeto de trabalho aqui é a definição SQL.

**Procedure**:
Operação SQL armazenada que pode produzir resultados, valores de saída e efeitos sobre dados.

**View**:
Consulta nomeada cujo resultado observável é um conjunto de colunas e linhas.

**Function**:
Operação SQL nomeada que retorna um valor escalar ou tabular; seu contrato inclui o resultado e os efeitos observáveis.

**Objeto de origem**:
Uma **Procedure**, **View** ou **Function** selecionada no banco e schema de origem do SQL Server.

**Objeto de destino**:
A definição PostgreSQL correspondente a um **Objeto de origem**.

**Dependência**:
Um objeto referenciado por outro objeto e necessário para criar ou executar corretamente o objeto que o referencia.

**Equivalência comportamental**:
Condição em que o **Objeto de destino** preserva os resultados e efeitos observáveis do **Objeto de origem**.
