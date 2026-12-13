# 01: Listar na seleção só os objetos que não existem no destino

**Status:** resolved

**What to build:** na seleção do terminal, cada tipo (View, Function, Procedure) lista só os Objetos de origem cujo Objeto de destino ainda não existe no PostgreSQL. Sem nenhum existente, o fluxo não muda. Com existentes, eles são omitidos da lista, e o seletor informa quantos foram omitidos. Se todos existirem, o seletor diz isso e não pede seleção.

Selecionar um objeto existente não tem efeito: objetos existentes não são substituídos (ADR 0001), e o resultado seria só "já existe no destino".

## Critérios

- [x] "Existe" segue a mesma regra da migração. Function e View contam pelo nome. Procedure conta pelo Objeto de destino (ADR 0005): uma Function ou Procedure com os mesmos tipos de argumento.
- [x] Uma Procedure cuja definição não pode ser lida ou convertida continua listada, para que a falha apareça no resultado da migração.
- [x] Os números da seleção são as posições na lista exibida, sem os omitidos.
- [x] Ao final de cada rodada, os objetos criados deixam de aparecer na rodada seguinte.
- [x] A migração mantém a checagem de existência. Um objeto criado entre a listagem e a migração continua aparecendo como "já existe".

## Comments

- Implementado em `MigrationRun.execute` (`_exists_in_target`) e `ConsoleSelector.select` (`existing_count`). A regra de existência é a mesma de `_convert_object` (`_existing_routine_kind`).
- Custo: cada Procedure tem a definição lida duas vezes, uma na listagem e outra na migração. Function e View só consultam o destino pelo nome.
- Verificado nos bancos reais com um seletor que não seleciona nada: Functions 1 listada e 4 omitidas, Views 1 e 3, Procedures 2 e 8.
