# T01 — Consolidar a fundação completa de dados

- **Status:** EM ANDAMENTO
- **Prioridade:** P0
- **Responsável sugerido:** Luan
- **Dependências:** nenhuma

## Objetivo

Disponibilizar a série histórica completa publicada pelas fontes oficiais para documentos, demonstrações, posições, patrimônio e macroeconomia, além do universo integral de tickers conhecido no FCA. A coleta deve ser reiniciável, incremental e auditável para o setup do projeto real.

## Restrições que existiam na POC

- CVM IPE, DFP, ITR e FCA limitados a 2021–2026.
- CDA limitado a doze competências recentes.
- Informe diário limitado a treze competências recentes.
- Séries do BCB iniciadas em 2021 e encerradas em data fixa.
- Mercado limitado às 40 ações com maior exposição no CDA.
- Yahoo iniciado em 2021, sem todo o histórico disponível.
- IPE limitado aos metadados e links, sem baixar o conteúdo dos documentos.
- Série oficial da B3 não incorporada automaticamente.

Esses cortes foram decisões de prazo e armazenamento da POC, não limitações analíticas desejáveis para o projeto real.

## Escopo completo do projeto real

- [x] Descoberta dinâmica dos arquivos publicados, sem anos ou competências codificados no script.
- [x] IPE completo desde 2003, conforme disponibilidade atual da CVM.
- [x] DFP e FCA completos desde 2010; ITR completo desde 2011.
- [x] CDA histórico anual desde 2005 e competências mensais publicadas desde 2023.
- [x] Informe diário histórico desde 2000 e competências mensais publicadas desde 2021.
- [x] Cadastros atual e histórico de companhias, fundos, classes e subclasses.
- [x] Séries BCB/SGS divididas por ano desde o início conhecido de cada série até a data da execução.
- [x] Universo Yahoo derivado de todos os tickers encontrados no histórico do FCA, com `period=max` e coleta em lotes.
- [x] Downloader separado para todos os documentos apontados pelo IPE, com manifesto SQLite, retomada, hash e registro de falhas.
- [ ] Obter e armazenar a série oficial completa da B3 conforme os termos de fornecimento aplicáveis.
- [ ] Executar a carga completa na infraestrutura NVIDIA e registrar volume, duração, falhas e cobertura final.
- [ ] Criar política de atualização incremental e monitoramento diário.

## Evidências

- `data/SOURCES.md`
- `data/SHA256SUMS`
- `scripts/download_data.sh`
- `scripts/download_full_data.py`
- `scripts/download_ipe_documents.py`
- `scripts/download_yahoo_market_data.py`
- `outputs/risklens_yahoo/catalogo_dados_mercado.xlsx`

## Critérios de aceite

- Todos os artefatos publicados nos índices oficiais selecionados possuem arquivos válidos ou uma falha registrada para repetição.
- Os scripts podem ser reexecutados sem duplicar ou corromper downloads existentes.
- O inventário registra fonte, cobertura, limitações e forma de atualização.
- Os hashes incluem os arquivos brutos utilizados pelo projeto.
- O manifesto documental permite provar quais URLs foram baixadas, quais falharam e qual hash corresponde a cada arquivo.
- Nenhuma regra de coleta limita anos, competências, companhias, fundos ou tickers por conveniência da antiga POC.

## Restrições que continuam válidas

- Infraestrutura maior não autoriza ignorar termos de uso, limites de requisição ou políticas de redistribuição.
- A coleta usa no máximo quatro conexões por padrão e pode ser retomada; aumentos devem ser graduais para não sobrecarregar CVM, BCB ou RAD.
- Yahoo Finance não substitui a fonte oficial da B3 e pode não fornecer tickers antigos ou deslistados.
- Os arquivos COTAHIST e outros produtos da B3 devem ser obtidos pelos canais e condições permitidos pela B3.
- “Completo” significa todo o histórico publicado e acessível nas fontes selecionadas, não dados privados, intradiários ou posições protegidas por confidencialidade.

## Execução no servidor

```bash
./scripts/setup_data_env.sh

# Descobrir e revisar o volume sem baixar
./scripts/download_data.sh --dry-run

# Baixar todas as fontes estruturadas
./scripts/download_data.sh --workers 4

# Baixar o conteúdo integral dos documentos IPE
.venv/bin/python scripts/download_ipe_documents.py --workers 4

# Complemento de mercado: todos os tickers históricos do FCA
.venv/bin/python scripts/download_yahoo_market_data.py \
  --universe-source fca \
  --period max \
  --batch-size 50
```
