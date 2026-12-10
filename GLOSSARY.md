# Migração de SQL Server para PostgreSQL

Este contexto transforma objetos SQL Server em objetos PostgreSQL, buscando preservar o comportamento observável para quem os utiliza.

## Linguagem

**Transpilador**:
Ferramenta que lê definições de objetos do SQL Server e as converte em definições equivalentes para PostgreSQL.
_Evitar_: conversor, quando usado para sugerir uma transformação sem compromisso com o comportamento.

**Objeto de origem**:
Uma procedure, view ou function lida do banco e schema de origem no SQL Server.

**Objeto de destino**:
Uma procedure, view ou function correspondente, criada no banco e schema de destino no PostgreSQL.

**Dependência**:
Um objeto referenciado por outro objeto convertido e cuja existência ou criação é necessária para que o objeto convertido funcione.

**Equivalência comportamental**:
Condição em que o objeto de destino preserva os resultados e efeitos observáveis do objeto de origem.
