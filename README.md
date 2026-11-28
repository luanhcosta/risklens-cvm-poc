# RiskLens CVM

Fundação de dados e plano de implementação do projeto RiskLens CVM. O repositório começou como POC e agora está sendo preparado para a execução completa na infraestrutura NVIDIA.

- Inventário e decisões de coleta: [`data/SOURCES.md`](data/SOURCES.md)
- Sincronização incremental e parametrizada por período: `python3 -m ingest plan|sync|status` (pacote [`ingest/`](ingest/), config em [`config/sources.yml`](config/sources.yml))
- Atalho para a carga histórica completa: [`scripts/download_data.sh`](scripts/download_data.sh)
- Conteúdo integral referenciado pelo IPE: [`scripts/download_ipe_documents.py`](scripts/download_ipe_documents.py)
- Downloader Yahoo isolado (compatibilidade/diagnóstico): [`scripts/download_yahoo_market_data.py`](scripts/download_yahoo_market_data.py)
- Checksums dos arquivos obtidos: [`data/SHA256SUMS`](data/SHA256SUMS)
- Plano central e backlog da POC: [`poc/README.md`](poc/README.md)

Os arquivos brutos são mantidos localmente em `data/raw/` e ignorados pelo Git para evitar versionar centenas de megabytes de dados públicos reproduzíveis.

## Setup completo

```bash
./scripts/setup_data_env.sh
./scripts/download_data.sh --dry-run
./scripts/download_data.sh
.venv/bin/python -m ingest sync --source market_prices --start 2000   # gera a lista de papéis ativos
.venv/bin/python scripts/download_ipe_documents.py --active-only --workers 4
```

Escopo: a POC trabalha só com papéis **ativos** (negociados recentemente) e com os documentos IPE das companhias que os emitem. Deslistados e incorporados ficam fora; isso introduz viés de sobrevivência em análises históricas. Detalhes em [`data/SOURCES.md`](data/SOURCES.md#premissa-de-escopo-somente-papéis-ativos).

O downloader documental usa quatro conexões por padrão. A infraestrutura local pode processar muito mais, mas os servidores públicos continuam sendo recursos compartilhados.
