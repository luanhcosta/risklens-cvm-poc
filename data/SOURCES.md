# Fontes de dados da POC RiskLens CVM

Coleta preparada em 26/11/2026. Os arquivos brutos ficam em `data/raw/` e não são versionados no Git. O arquivo `data/SHA256SUMS` registra a integridade de cada download.

## Cobertura baixada

| Fonte | Conjunto | Cobertura local | Uso na POC |
|---|---|---:|---|
| CVM | IPE - documentos periódicos e eventuais | 2021-2026 | Detectar fatos relevantes, comunicados e recuperar evidências e URLs dos documentos |
| CVM | DFP - demonstrações financeiras padronizadas | 2021-2026 | Receita, lucro, caixa, dívida e demais contas anuais |
| CVM | ITR - informações trimestrais | 2021-2026 | Mudanças trimestrais nas demonstrações financeiras |
| CVM | FCA - formulário cadastral | 2021-2026 | Ligar companhia, valores mobiliários e códigos de negociação |
| CVM | Cadastro de companhias abertas | posição mais recente | Identificar razão social, CNPJ, código CVM e situação do registro |
| CVM | Cadastro de fundos, classes e subclasses | posição mais recente + histórico ICVM 555 | Identificar fundos e resolver CNPJ/nome/situação |
| CVM | CDA - composição das carteiras | nov/2025-out/2026 | Encontrar fundos expostos a cada emissor/ativo |
| CVM | Informe diário de fundos | nov/2025-nov/2026 | Obter patrimônio líquido, cota e número de cotistas |
| BCB/SGS | USD/BRL venda, CDI, meta Selic, IPCA e Selic anualizada | 01/01/2021-26/11/2026 | Contexto macroeconômico e cenários combinados |
| Yahoo Finance | OHLCV, fechamento ajustado, dividendos e desdobramentos | 01/01/2021-data da coleta | Estudo de eventos, volatilidade e calibração de choques |

Os dicionários de dados oficiais acompanham os conjuntos sempre que publicados no catálogo.

## B3 - ação manual necessária

A proposta exige Cotações Históricas da B3 para preços, retornos, volume e estudo de eventos. A página oficial informa que a coleta automatizada é proibida, inclusive por ferramentas de IA. Por isso, o script não baixa essa base.

Baixe manualmente, pelo site oficial, os arquivos anuais de 2021 a 2026 e o layout de interpretação. Coloque os ZIPs sem renomear em:

```text
data/raw/b3/cotahist/
```

- Série histórica: <https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/>
- Layout: <https://www.b3.com.br/data/files/33/67/B9/50/D84057102C784E47AC094EA8/SeriesHistoricas_Layout.pdf>

As cotações históricas da B3 não são ajustadas por inflação nem por proventos. Para estudos de eventos, essa limitação deve aparecer nas premissas do resultado.

## Yahoo Finance - fonte operacional da POC

Para a POC, o histórico de mercado é coletado pelo pacote `yfinance`. O universo é derivado das 40 ações com maior valor de mercado agregado no CDA mais recente, além do Ibovespa (`^BVSP`). A coleta usa preços não ajustados e mantém `Adj Close`, dividendos e desdobramentos em colunas separadas. O reparo estatístico opcional do `yfinance` fica desativado para preservar o dado recebido da fonte.

Arquivos gerados:

```text
data/raw/yahoo/universe.csv
data/raw/yahoo/prices_daily_long.csv
data/raw/yahoo/prices/*.csv
data/raw/yahoo/collection_metadata.json
```

O Yahoo Finance não é uma fonte oficial da B3. A biblioteca `yfinance` usa endpoints públicos não oficiais, destinados a pesquisa e uso educacional/pessoal. Os dados devem ser mantidos em cache e uma amostra deve ser conferida antes da demonstração.

Para atualizar:

```bash
./scripts/setup_data_env.sh
.venv/bin/python scripts/download_yahoo_market_data.py
```

## Catálogos oficiais

- CVM IPE: <https://dados.cvm.gov.br/dataset/cia_aberta-doc-ipe>
- CVM DFP: <https://dados.cvm.gov.br/dataset/cia_aberta-doc-dfp>
- CVM ITR: <https://dados.cvm.gov.br/dataset/cia_aberta-doc-itr>
- CVM FCA: <https://dados.cvm.gov.br/dataset/cia_aberta-doc-fca>
- CVM CDA: <https://dados.cvm.gov.br/dataset/fi-doc-cda>
- CVM cadastro de fundos: <https://dados.cvm.gov.br/dataset/fi-cad>
- CVM informe diário: <https://dados.cvm.gov.br/dataset/fi-doc-inf_diario>
- CVM cadastro de companhias: <https://dados.cvm.gov.br/dataset/cia_aberta-cad>
- Banco Central SGS: <https://www3.bcb.gov.br/sgspub/>

## Atualização

Execute:

```bash
./scripts/download_data.sh
```

O script pula arquivos já existentes, retoma downloads interrompidos, testa todos os ZIPs e recria os checksums. Como arquivos recentes da CVM podem ser reapresentados, remova apenas o arquivo específico que deseja atualizar e execute o script novamente.
