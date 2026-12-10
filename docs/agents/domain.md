# Domain docs

Este repositório usa um único contexto de domínio. Ao explorar o código:

- Leia `GLOSSARY.md` na raiz, se existir.
- Leia os ADRs relevantes em `docs/adr/`, se existirem.
- Se esses arquivos ainda não existirem, prossiga sem destacar a ausência. Crie-os quando termos ou decisões forem resolvidos durante o trabalho de modelagem de domínio.

Use os termos definidos no glossário em nomes de conceitos, issues, propostas de refatoração e testes. Se o conceito necessário ainda não estiver documentado, considere se é um termo novo ou uma lacuna real no glossário.

Se uma proposta contradisser um ADR existente, indique a contradição explicitamente em vez de substituí-lo silenciosamente.

## Estrutura

```text
/
├── GLOSSARY.md
└── docs/adr/
    ├── 0001-decisao.md
    └── 0002-outra-decisao.md
```
