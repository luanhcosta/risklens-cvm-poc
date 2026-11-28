# RiskLens CVM - POC

Base inicial de dados públicos para a prova de conceito descrita na proposta do projeto.

- Inventário e decisões de coleta: [`data/SOURCES.md`](data/SOURCES.md)
- Sincronização incremental e parametrizada por período: `python3 -m ingest plan|sync|status` (pacote [`ingest/`](ingest/), config em [`config/sources.yml`](config/sources.yml); detalhes em `data/SOURCES.md`)
- Downloader legado da POC (snapshot fixo): [`scripts/download_data.sh`](scripts/download_data.sh)
- Coleta de mercado via Yahoo: [`scripts/download_yahoo_market_data.py`](scripts/download_yahoo_market_data.py)
- Checksums dos arquivos obtidos: [`data/SHA256SUMS`](data/SHA256SUMS)
- Plano central e backlog da POC: [`poc/README.md`](poc/README.md)

Os arquivos brutos são mantidos localmente em `data/raw/` e ignorados pelo Git para evitar versionar centenas de megabytes de dados públicos reproduzíveis.
