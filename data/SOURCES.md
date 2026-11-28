# Fontes de dados do RiskLens CVM

Fundação atualizada para a carga histórica completa do projeto real. Os arquivos brutos ficam em `data/raw/` e não são versionados no Git. O arquivo `data/SHA256SUMS` registra a integridade de cada download.

## Cobertura-alvo completa

| Fonte | Conjunto | Cobertura local | Uso no projeto |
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
| Yahoo Finance | OHLCV, fechamento ajustado, dividendos e desdobramentos | todo o intervalo disponível no período pedido para tickers de CDA + FCA | Complemento para estudo de eventos e calibração |

Os dicionários de dados oficiais acompanham os conjuntos sempre que publicados no catálogo.

## Universo operacional: somente papéis ativos

O universo operacional considera apenas papéis **ativos**: com último pregão no Yahoo em até `active_max_staleness_days` (padrão 15) dias corridos da data final do sync. A decisão vem da cobertura medida em 28/11/2026:

- O universo bruto (todos os códigos do CDA desde 2005 + FCA) tem 1.168 tickers; o Yahoo só tem histórico de 416, todos ainda negociados. Deslistados, incorporados e códigos trocados (ex.: `ELET3`, `BRFS3`, `NTCO3`, `JBSS3`) não existem lá.
- Na carteira CDA mais recente (2026-10), os papéis ativos cobrem 99,8% do valor investido em ações pelos fundos.

"Ativo" é evidência de mercado, não cadastro: o FCA e o cadastro da CVM ainda listam códigos extintos e não listam alguns vigentes (ex.: `CSNA3`, `KLBN4`, `MBRF3`).

**Consequência — viés de sobrevivência.** Estudos de eventos, backtests e avaliações temporais olham só para as empresas que sobreviveram até hoje. Em 2023–2025, 11% a 17% do valor das carteiras estava em papéis hoje fora do universo. Isso deve constar nas premissas de qualquer resultado histórico. Para cobrir deslistados, a fonte é o COTAHIST da B3 (ver abaixo).

Saídas do sync de `market_prices`:

- `data/raw/yahoo/universe.csv`: todo o universo pedido, com `status` = `active` | `stale` | `missing`.
- `data/raw/yahoo/active_securities.csv`: papéis ativos com o CNPJ da companhia emissora. A ligação ticker → CNPJ segue esta ordem: `config/ticker_cnpj.csv` (correspondências conferidas no cadastro da CVM para códigos ausentes no FCA) > código exato no FCA > raiz de 4 letras com um único CNPJ no FCA. Papéis sem CNPJ aparecem em `active_without_cnpj` no metadata.
- `data/raw/yahoo/prices_daily_long.csv`: só papéis ativos (os arquivos por símbolo em `prices/` são preservados).
- `collection_metadata.json`: `coverage_ratio` é a fração do valor da carteira CDA mais recente coberta por papéis ativos; o sync falha abaixo de `min_coverage` (0,95). Também lista os maiores papéis da carteira sem cobertura.

O download dos documentos IPE usa a mesma lista (`--active-only`): só companhias com papel ativo, com todo o histórico delas. Os ZIPs de metadados do IPE continuam completos.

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

O pacote `ingest/` consulta os índices oficiais em cada execução. Ele descobre os anos e competências disponíveis, valida ZIPs, compara revisões da origem e registra arquivos e cobertura no manifesto central.

O conteúdo dos documentos apontados pelo IPE é coletado separadamente por `scripts/download_ipe_documents.py`. O manifesto SQLite registra URL, protocolo, versão, metadados, tipo de conteúdo, caminho local, tamanho, hash e falhas.

## Yahoo Finance - fonte operacional complementar

O histórico de mercado complementar é coletado pelo pacote `yfinance`. O universo consultado combina todos os códigos de negociação encontrados nos históricos do CDA e do FCA, além do Ibovespa (`^BVSP`); dele, só os papéis ativos seguem para as análises (ver [premissa de escopo](#premissa-de-escopo-somente-papéis-ativos)). A coleta usa preços não ajustados e mantém `Adj Close`, dividendos e desdobramentos em colunas separadas. O reparo estatístico opcional do `yfinance` fica desativado para preservar o dado recebido da fonte.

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
.venv/bin/python -m ingest sync --source market_prices --start 2000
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

## Atualização (comando `ingest`)

```bash
python3 -m ingest plan                      # mostra o que seria baixado, sem baixar dados
python3 -m ingest sync                      # carga inicial e atualizações (mesmo comando)
python3 -m ingest sync --start 2000         # backfill; cada fonte é ajustada ao seu primeiro dado
python3 -m ingest sync --source bcb_sgs --start 2015-01 --end 2024-12
python3 -m ingest sync --since-last         # parte da última cobertura registrada
python3 -m ingest status
```

Períodos ficam em `config/sources.yml` (padrão `2021-01` até `today`) e a linha de comando os sobrescreve. Aceita `AAAA`, `AAAA-MM`, `AAAA-MM-DD` e `today`.

**Pedir um início anterior ao dado da fonte não gera erro**: o início é ajustado ao primeiro dado e o plano mostra um aviso. O piso é descoberto na origem (índice da CVM, sondagem do BCB), não escrito no código. Referência verificada em 28/11/2026:

| Fonte | Primeiro dado |
|---|---|
| CVM IPE | 2003 |
| CVM DFP / FCA | 2010 |
| CVM ITR | 2011 |
| CVM CDA | 2005 (`HIST/` anual até 2022; mensal depois) |
| CVM informe diário | 2000 (`HIST/` anual até 2020; mensal depois) |
| BCB SGS 433 / 1 / 12 / 1178 / 432 | 1980 / 1984-11 / 1986-03 / 1986-06 / 1999-03 |

Comportamento:

- Arquivos da CVM são comparados com o índice da origem (data e tamanho): só o que é novo ou foi reapresentado é baixado. Uma segunda execução sem mudanças na origem não baixa nada.
- Os ZIPs `HIST/` do CDA ficam em `data/raw/cvm/cda/hist/`, para não colidir com `cda_fi_AAAAMM.zip`.
- Cadastros (snapshots) ignoram o período; a versão anterior é preservada em `data/raw/_versions/`.
- BCB: consultas em janelas de até 9 anos (a API recusa mais de 10 em séries diárias); janela sem dados (HTTP 404 "Value(s) not found") é tratada como vazia; a data final é `today`. Execuções seguintes buscam só o trecho ainda não coberto.
- Preços (`market_prices`): universo = união dos emissores encontrados nos CDAs e nos FCAs locais; recoleta a cauda (`overlap_days`) e faz upsert por data. Classifica cada papel como ativo/inativo e regera `active_securities.csv` a cada execução, mesmo sem downloads novos. Falha se os ativos cobrirem menos que `min_coverage` do valor da carteira CDA mais recente. Depende de CDA/FCA já baixados.
- Planos acima de `confirm_over_gb` pedem `--yes`. `--start 2000` completo estima ~4,3 GB.
- O manifest (`data/manifest.db`, não versionado) registra origem, assinatura, SHA-256 e data de cada arquivo; `data/SHA256SUMS` é regenerado ao final.

O atalho `./scripts/download_data.sh` executa o mesmo motor incremental com `--start 2000 --yes`, isto é, pede todo o histórico disponível e deixa cada fonte ajustar o seu piso real. Argumentos adicionais são repassados ao comando `ingest`.

### Conteúdo integral dos documentos IPE

O sync de `cvm_ipe` baixa os metadados anuais. Depois dele, os arquivos efetivamente apontados por `Link_Download` podem ser materializados com:

```bash
.venv/bin/python scripts/download_ipe_documents.py --active-only --dry-run
.venv/bin/python scripts/download_ipe_documents.py --active-only --workers 4
```

`--active-only` restringe às companhias de `data/raw/yahoo/active_securities.csv` (gerado pelo sync de `market_prices`, que precisa rodar antes). `--exclude-category "<Categoria>"` (repetível) descarta categorias inteiras, por exemplo `"Valores Mobiliários negociados e detidos (art. 11 da Instr. CVM nº 358)"`. Sem os filtros, o script baixa todo o IPE (~751 mil documentos).

Essa segunda etapa indexa os protocolos em `data/raw/cvm/ipe/documents_manifest.sqlite`, retoma transferências interrompidas e registra caminho, tipo, tamanho e SHA-256. Ela fica separada do plano principal porque o inventário histórico tem centenas de milhares de documentos e volume final dependente dos tipos retornados pela CVM.

`scripts/download_yahoo_market_data.py` permanece apenas para diagnóstico isolado. A carga oficial do projeto é `python3 -m ingest sync --source market_prices`, que faz upsert incremental e registra cobertura no manifesto central.
