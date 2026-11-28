# T01 — Definir modelo temporal e contratos versionados

- **Status:** PRÓXIMA
- **Prioridade:** P0
- **Dependências:** T00 parcial

## Objetivo

Definir as entidades, relações temporais e contratos que permitem executar e reconstruir a cadeia sem ambiguidades.

## Trabalho

- [ ] Modelar emissor, valor mobiliário, documento, evento, evidência, fundo, posição, preço e benchmark.
- [ ] Registrar `valid_from`, `valid_to`, `published_at`, `available_at` e `as_of` onde aplicável.
- [ ] Resolver CNPJ, código CVM, ticker e sucessões sem usar dados futuros.
- [ ] Versionar schemas de hipótese, cenário, verificação, decisão e resultado observado.
- [ ] Definir convenções para moeda, unidade, sinal, horizonte e arredondamento.
- [ ] Definir `run_id`, idempotência e referência imutável ao snapshot de dados.
- [ ] Criar exemplos válidos e inválidos para cada schema.

## Entregáveis

- diagrama e dicionário de dados;
- schemas JSON versionados;
- camada normalizada ou banco analítico equivalente;
- validadores e fixtures de contrato;
- relatório de entidades não resolvidas.

## Critérios de aceite

- A cadeia completa pode trocar dados sem texto livre em campos financeiros.
- Toda decisão aponta para o evento, o ativo, a data de corte e o snapshot usados.
- Associações que mudam no tempo preservam o intervalo de validade.
- Entradas futuras em relação a `as_of` são rejeitadas automaticamente.
