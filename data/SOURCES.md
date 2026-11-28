# Fontes de dados do RiskLens CVM

Fundação atualizada para a carga histórica completa do projeto real. Os arquivos brutos ficam em `data/raw/` e não são versionados no Git. O arquivo `data/SHA256SUMS` registra a integridade de cada download.

## Cobertura-alvo completa

| Fonte | Conjunto | Cobertura local | Uso na POC |
|---|---|---:|---|
| CVM | IPE - documentos periódicos e eventuais | todos os ZIPs desde 2003 + conteúdo dos links | Detectar fatos relevantes, comunicados e recuperar evidências |
| CVM | DFP - demonstrações financeiras padronizadas | todos os ZIPs desde 2010 | Receita, lucro, caixa, dívida e demais contas anuais |
| CVM | ITR - informações trimestrais | todos os ZIPs desde 2011 | Mudanças trimestrais nas demonstrações financeiras |
| CVM | FCA - formulário cadastral | todos os ZIPs desde 2010 | Ligar companhia, valores mobiliários e códigos de negociação |
| CVM | Cadastro de companhias abertas | posição mais recente | Identificar razão social, CNPJ, código CVM e situação do registro |
| CVM | Cadastro de fundos, classes e subclasses | posição mais recente + histórico ICVM 555 | Identificar fundos e resolver CNPJ/nome/situação |
| CVM | CDA - composição das carteiras | histórico anual desde 2005 + todas as competências mensais | Encontrar fundos expostos a cada emissor/ativo |
| CVM | Informe diário de fundos | histórico anual desde 2000 + todas as competências mensais | Obter patrimônio líquido, cota e número de cotistas |
| BCB/SGS | USD/BRL venda, CDI, meta Selic, IPCA e Selic anualizada | início conhecido de cada série até a execução | Contexto macroeconômico e cenários combinados |
| Yahoo Finance | OHLCV, fechamento ajustado, dividendos e desdobramentos | `period=max` para todos os tickers históricos do FCA | Complemento para estudo de eventos e calibração |

Os dicionários de dados oficiais acompanham os conjuntos sempre que publicados no catálogo.

## B3 - ação manual necessária

A proposta exige Cotações Históricas da B3 para preços, retornos, volume e estudo de eventos. A B3 disponibiliza a série desde 1986, mas suas páginas de cotações vedam coleta automatizada e os termos restringem redistribuição. Por isso, o script não raspa o site nem publica essa base.

Obtenha pelos canais oficiais todos os arquivos anuais aplicáveis e o layout de interpretação. Coloque os ZIPs sem renomear em:

```text
data/raw/b3/cotahist/
```

- Série histórica: <https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/mercado-a-vista/cotacoes-historicas/>
- Layout: <https://www.b3.com.br/data/files/33/67/B9/50/D84057102C784E47AC094EA8/SeriesHistoricas_Layout.pdf>

As cotações históricas da B3 não são ajustadas por inflação nem por proventos. Para estudos de eventos, essa limitação deve aparecer nas premissas do resultado.

## Coleta estruturada completa

O coletor `scripts/download_full_data.py` consulta os índices oficiais em cada execução. Ele não contém listas fixas de anos ou competências. Também valida ZIPs, retoma arquivos parciais, limita concorrência e gera um manifesto da execução.

O conteúdo dos documentos apontados pelo IPE é coletado separadamente por `scripts/download_ipe_documents.py`. O manifesto SQLite registra URL, protocolo, versão, metadados, tipo de conteúdo, caminho local, tamanho, hash e falhas.

## Yahoo Finance - fonte operacional complementar

O histórico de mercado complementar é coletado pelo pacote `yfinance`. O universo padrão reúne todos os códigos de negociação encontrados no histórico do FCA, além do Ibovespa (`^BVSP`), e a janela padrão usa `period=max`. A coleta usa preços não ajustados e mantém `Adj Close`, dividendos e desdobramentos em colunas separadas. O reparo estatístico opcional do `yfinance` fica desativado para preservar o dado recebido da fonte.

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
.venv/bin/python scripts/download_yahoo_market_data.py --universe-source fca --period max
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

O script pula arquivos já existentes, retoma downloads interrompidos, testa os ZIPs e recria os checksums. Use `--refresh` para baixar novamente artefatos já existentes quando a fonte publicar uma revisão. O manifesto de execução fica em `data/DOWNLOAD_MANIFEST.json`.
