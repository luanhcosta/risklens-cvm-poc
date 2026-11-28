# RiskLens CVM

Fundação de dados e plano de implementação do projeto RiskLens CVM. O repositório começou como POC e agora está sendo preparado para a execução completa na infraestrutura NVIDIA.

- Inventário e decisões de coleta: [`data/SOURCES.md`](data/SOURCES.md)
- Coleta histórica estruturada: [`scripts/download_full_data.py`](scripts/download_full_data.py)
- Atalho de execução: [`scripts/download_data.sh`](scripts/download_data.sh)
- Conteúdo integral do IPE: [`scripts/download_ipe_documents.py`](scripts/download_ipe_documents.py)
- Coleta complementar de mercado via Yahoo: [`scripts/download_yahoo_market_data.py`](scripts/download_yahoo_market_data.py)
- Checksums dos arquivos obtidos: [`data/SHA256SUMS`](data/SHA256SUMS)
- Plano central e backlog da POC: [`poc/README.md`](poc/README.md)

Os arquivos brutos são mantidos localmente em `data/raw/` e ignorados pelo Git para evitar versionar centenas de megabytes de dados públicos reproduzíveis.

## Setup completo

```bash
./scripts/setup_data_env.sh
./scripts/download_data.sh --dry-run
./scripts/download_data.sh --workers 4
.venv/bin/python scripts/download_ipe_documents.py --workers 4
.venv/bin/python scripts/download_yahoo_market_data.py --universe-source fca --period max
```

O limite padrão de quatro conexões é deliberado: a infraestrutura local pode processar muito mais, mas os servidores públicos continuam sendo recursos compartilhados.
