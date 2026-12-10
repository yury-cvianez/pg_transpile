# Criar objetos de forma independente

Na primeira versão, o transpilador converte e cria cada objeto separadamente no PostgreSQL. Se uma conversão ou criação falhar, ele identifica o objeto, apresenta o trecho não convertido ou o SQL gerado junto ao erro de criação, e segue para os objetos independentes; assim, um objeto problemático não bloqueia o restante da migração e uma conversão parcial nunca é instalada.

Dependências são ordenadas e verificadas no destino; objetos bloqueados recebem uma única nova tentativa no final, em ordem de dependência, e falhas persistentes são sinalizadas. Dependências de outro banco SQL Server ficam sem resolução automática na primeira versão. Bancos e schemas de destino devem existir previamente, objetos existentes não são substituídos e as rotinas criadas não são executadas para comparar resultados.
