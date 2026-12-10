# 02: Criar o núcleo de análise e conversão SQL

**What to build:** O transpilador interpreta uma fatia inicial de definições T-SQL de Functions, Views e Procedures e gera as definições PostgreSQL equivalentes suportadas.

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] O lexer/tokenizer próprio transforma o texto em tokens de palavras-chave, identificadores, parâmetros, literais, operadores e pontuação, preservando posições para diagnósticos.
- [ ] As palavras-chave T-SQL e PostgreSQL vêm do vocabulário do projeto, que pode ser carregado sem `sqlparse`; a análise não depende de bibliotecas externas de parsing ou tokenização.
- [ ] O parser produz uma AST para uma forma inicial simples de Function, View e Procedure, incluindo corpos com expressões de retorno e consultas SELECT básicas.
- [ ] O conversor gera SQL PostgreSQL a partir da AST para a sintaxe suportada; sintaxe fora desse recorte informa o trecho e a posição sem produzir uma conversão parcial.
- [ ] A análise e conversão de exemplos suportados dos três tipos pode ser executada sem conexão com banco de dados.
