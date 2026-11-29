# RiskLens CVM

Fundação de dados e implementação do projeto RiskLens CVM para análise financeira auditável de eventos publicados pela CVM.

- Inventário e decisões de coleta: [`data/SOURCES.md`](data/SOURCES.md)
- Sincronização incremental e parametrizada por período: `python3 -m ingest plan|sync|status` (pacote [`ingest/`](ingest/), config em [`config/sources.yml`](config/sources.yml))
- Atalho para a carga histórica completa: [`scripts/download_data.sh`](scripts/download_data.sh)
- Conteúdo integral referenciado pelo IPE: [`scripts/download_ipe_documents.py`](scripts/download_ipe_documents.py)
- Downloader Yahoo isolado (compatibilidade/diagnóstico): [`scripts/download_yahoo_market_data.py`](scripts/download_yahoo_market_data.py)
- Checksums dos arquivos obtidos: [`data/SHA256SUMS`](data/SHA256SUMS)
- Arquitetura, plano central e backlog: [`planejamento/README.md`](planejamento/README.md)
- Fluxo posterior aos agentes, com validação, avaliação histórica e entrega final: [`docs/fluxo-decisao/README.md`](docs/fluxo-decisao/README.md)
- Agente de evidências (contrato v2.0): implementação em [`evidencias/`](evidencias/), contrato em [`poc/contratos/evidencias.md`](poc/contratos/evidencias.md) e decisões em [`poc/contratos/plano_evidencias.md`](poc/contratos/plano_evidencias.md)
- Agente de análise financeira: contrato e regras em [`analise-financeira.md`](analise-financeira.md) e [`analise/`](analise/), schema em [`poc/contratos/analise_financeira.schema.json`](poc/contratos/analise_financeira.schema.json)
- Cadeia de agentes (evidências → análise financeira com LLM): [`agents/README.md`](agents/README.md)

Os arquivos brutos são mantidos localmente em `data/raw/` e ignorados pelo Git para evitar versionar centenas de megabytes de dados públicos reproduzíveis.

## Setup completo

```bash
./scripts/setup_data_env.sh
./scripts/download_data.sh --dry-run
./scripts/download_data.sh
.venv/bin/python -m ingest sync --source market_prices --start 2000   # gera a lista de papéis ativos
.venv/bin/python scripts/download_ipe_documents.py --active-only --workers 4
```

O universo operacional atual trabalha com papéis **ativos** e com os documentos IPE das companhias que os emitem. A avaliação histórica do projeto manterá um universo separado para incluir deslistados, incorporados e mudanças de código; sem ele, os resultados carregam viés de sobrevivência. Detalhes em [`data/SOURCES.md`](data/SOURCES.md#universo-operacional-somente-papéis-ativos) e no [`planejamento`](planejamento/README.md#universos-de-dados).

O downloader documental usa quatro conexões por padrão. A infraestrutura local pode processar muito mais, mas os servidores públicos continuam sendo recursos compartilhados.
