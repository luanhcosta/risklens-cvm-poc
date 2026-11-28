# T02 — Normalizar dados e resolver entidades no tempo

- **Status:** PRÓXIMA
- **Prioridade:** P0
- **Responsável sugerido:** Luan
- **Dependências:** T00, T01

## Objetivo

Criar uma camada analítica consistente que relacione documento, companhia, emissor, ativo, fundo, posição, patrimônio e data sem vazamento temporal.

## Passos

- [ ] Definir esquema das tabelas normalizadas e chaves primárias.
- [ ] Criar dimensões de companhia, valor mobiliário, fundo e documento.
- [ ] Relacionar código CVM, CNPJ, ticker e demais identificadores disponíveis no FCA.
- [ ] Normalizar CDA por fundo, ativo e competência.
- [ ] Relacionar patrimônio do informe diário à data válida de cada carteira.
- [ ] Normalizar preços, benchmark e séries macroeconômicas.
- [ ] Registrar validade inicial/final das associações que mudam no tempo.
- [ ] Gerar relatório de registros não associados e ambiguidades.

## Entregáveis

- Camada `data/processed/` ou banco local equivalente.
- Dicionário de dados.
- Script de construção idempotente.
- Relatório de qualidade e cobertura das associações.

## Critérios de aceite

- O caso da T00 pode ser ligado do documento aos fundos e ao preço do ativo.
- Reexecuções produzem as mesmas chaves e contagens.
- Toda posição conserva competência, moeda, valor e origem.
- Nenhuma associação usa informação posterior à data simulada.
