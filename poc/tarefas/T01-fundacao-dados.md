# T01 — Consolidar a fundação de dados

- **Status:** CONCLUÍDA
- **Prioridade:** P0
- **Responsável sugerido:** Luan
- **Dependências:** nenhuma

## Objetivo

Disponibilizar fontes públicas reproduzíveis para documentos, demonstrações, posições, patrimônio, mercado e macroeconomia.

## Concluído

- [x] CVM IPE, DFP, ITR, FCA e cadastro de companhias, de 2021 a 2026.
- [x] CVM CDA e informe diário de fundos, com doze meses recentes.
- [x] Cadastros atual e histórico de fundos.
- [x] Séries BCB/SGS de câmbio, CDI, Selic e IPCA.
- [x] Histórico Yahoo de 40 ações priorizadas pelo CDA mais o Ibovespa.
- [x] Scripts reproduzíveis, retomada de download, validação de ZIP e hashes SHA-256.
- [x] Catálogo em Excel com cobertura do universo de mercado.

## Evidências

- `data/SOURCES.md`
- `data/SHA256SUMS`
- `scripts/download_data.sh`
- `scripts/download_yahoo_market_data.py`
- `outputs/risklens_yahoo/catalogo_dados_mercado.xlsx`

## Critérios de aceite

- Todos os conjuntos planejados para a fundação local possuem arquivos válidos.
- Os scripts podem ser reexecutados sem duplicar ou corromper downloads existentes.
- O inventário registra fonte, cobertura, limitações e forma de atualização.
- Os hashes incluem os arquivos brutos utilizados pela POC.

## Observação

A série oficial da B3 continua desejável para conferência, mas o Yahoo Finance atende ao primeiro fluxo da POC.
