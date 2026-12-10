# Issue tracker: Local Markdown

Issues e specs deste repositório ficam em arquivos Markdown dentro de `.scratch/`.

## Convenções

- Use um diretório por feature: `.scratch/<feature-slug>/`.
- A spec fica em `.scratch/<feature-slug>/spec.md`.
- Crie um arquivo por issue de implementação em `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numerado a partir de `01`.
- Quando o fluxo exigir estado, registre-o em uma linha `Status:` perto do início do arquivo.
- Acrescente comentários e histórico ao final do arquivo, sob o título `## Comments`.

## Publicar no issue tracker

Crie um arquivo em `.scratch/<feature-slug>/`, criando o diretório se necessário.

## Buscar uma issue

Leia o arquivo indicado pelo usuário, normalmente pelo caminho ou número da issue.

## Operações de wayfinding

Usadas pelo `/wayfinder`. O mapa tem um arquivo filho para cada ticket.

- **Mapa**: `.scratch/<effort>/map.md`, com as seções Notes, Decisions-so-far e Fog.
- **Ticket filho**: `.scratch/<effort>/issues/NN-<slug>.md`, numerado a partir de `01` e contendo a pergunta no corpo. Uma linha `Type:` registra `research`, `prototype`, `grilling` ou `task`; `Status:` registra `claimed` ou `resolved`.
- **Bloqueio**: uma linha `Blocked by: NN, NN` perto do início. O ticket fica desbloqueado quando todos os arquivos listados estão `resolved`.
- **Fronteira**: percorra `.scratch/<effort>/issues/` em ordem numérica e encontre tickets abertos, desbloqueados e não reivindicados; o primeiro vence.
- **Reivindicar**: defina `Status: claimed` e salve antes de começar o trabalho.
- **Resolver**: acrescente a resposta sob `## Answer`, defina `Status: resolved` e adicione ao `Decisions-so-far` do mapa um resumo com link para o contexto.
