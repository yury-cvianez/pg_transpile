# 01: Reconhecer nomes de tabelas temporárias no SQL

**What to build:** O transpilador reconhece nomes de tabelas temporárias iniciados por `#`, como `#Relatorio`, sem interromper a análise com erro de caractere não suportado.

**Blocked by:** None (can start immediately).

**Status:** resolved

- [x] Nomes como `#Relatorio` são reconhecidos como identificadores.
- [x] Parâmetros T-SQL que começam com `#` continuam inválidos.
- [x] Testes cobrem o nome de tabela temporária e a validação de parâmetros.

## Comments

- Corrigido nesta conversa; `python -m unittest discover` passou com 50 testes.
