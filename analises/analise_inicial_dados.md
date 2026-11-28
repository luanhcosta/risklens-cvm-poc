# Análise inicial das fontes de dados

Data da análise: 27/11/2026.

Esta análise descreve a estrutura física, a granularidade, o conteúdo e as principais limitações dos dados já baixados para a POC RiskLens CVM. As métricas foram calculadas diretamente sobre os arquivos locais, sem alterar a camada bruta.

## Resumo executivo

A base local contém 117 arquivos e aproximadamente 757 MB. A CVM representa 742 MB, o Yahoo Finance 15 MB e o BCB cerca de 152 KB.

O conjunto é suficiente para iniciar a POC:

- 38 dos 40 tickers do universo foram associados automaticamente ao FCA, uma cobertura de 95%;
- esses tickers representam 35 companhias distintas, pois algumas possuem mais de uma classe de ação;
- as companhias mapeadas possuem 5.066 documentos IPE em 2026;
- 1.287 desses documentos são Fatos Relevantes ou Comunicados ao Mercado;
- o CDA de outubro de 2026 contém 6.475 posições nos 40 ativos, distribuídas entre 744 fundos/classes;
- os 744 fundos possuem patrimônio no arquivo de PL do CDA;
- 742 deles também aparecem no informe diário de novembro de 2026;
- os 41 símbolos de mercado, contando o Ibovespa, possuem histórico local sem fechamento ausente.

A base ainda não está pronta para ser consultada diretamente pela aplicação. Os arquivos possuem granularidades, codificações, frequências e regras de versão diferentes. A próxima camada deve padronizar essas diferenças e criar chaves temporais entre companhia, ticker, fundo, posição e documento.

## Estrutura física

Os dados estão na camada `data/raw/` e separados por origem:

- `data/raw/cvm/`: arquivos oficiais da CVM, em geral compactados por ano ou competência;
- `data/raw/bcb/sgs/`: séries do Banco Central em CSV;
- `data/raw/yahoo/`: histórico de mercado consolidado e um CSV por ticker.

Características comuns dos dados da CVM:

- CSV separado por ponto e vírgula;
- texto majoritariamente em Windows-1252;
- números decimais com ponto nos arquivos analisados;
- CNPJ formatado com pontuação em várias fontes;
- identificadores que podem conter zeros à esquerda;
- arquivos ZIP contendo tabelas relacionadas;
- dicionários de dados oficiais disponíveis na pasta `meta/`.

Os identificadores devem ser armazenados como texto. Converter código CVM, CNPJ, ISIN ou ticker para número pode remover zeros ou alterar o valor.

## CVM IPE

### Estrutura

Cada linha representa um protocolo de documento entregue por uma companhia, incluindo versão e link para download.

Os campos centrais são:

- companhia: `CNPJ_Companhia`, `Nome_Companhia` e `Codigo_CVM`;
- classificação: `Categoria`, `Tipo`, `Especie` e `Assunto`;
- tempo: `Data_Referencia` e `Data_Entrega`;
- controle: `Protocolo_Entrega` e `Versao`;
- evidência: `Link_Download`.

### Conteúdo local

O período 2021–2026 possui 292.254 registros. O arquivo de 2026 tem 41.625 documentos de 721 companhias e 100% das linhas possuem link de download.

As categorias mais frequentes em 2026 são negociação de valores mobiliários, assembleias, reuniões da administração, dados econômico-financeiros, comunicados ao mercado e fatos relevantes. Existem 2.255 Fatos Relevantes e 5.282 Comunicados ao Mercado no conjunto completo de 2026.

### Uso na POC

É a fonte principal para detectar eventos e localizar documentos que serão usados como evidência.

### Cuidados

- `Data_Referencia` não é a mesma coisa que `Data_Entrega`. Uma reunião futura pode ser divulgada antes de ocorrer.
- Foram encontradas 12 referências posteriores a 2027, incluindo anos como 2926, 3026 e 3036. Essas linhas devem ser colocadas em quarentena ou corrigidas por regra explícita.
- Existem versões e protocolos. O pipeline precisa definir quando manter todo o histórico e quando usar apenas a versão mais recente.
- O CSV contém metadados e links, não o texto integral dos documentos. Os arquivos ainda precisam ser baixados e processados.

## CVM DFP

### Estrutura

Cada ZIP anual possui uma tabela de documentos e tabelas contábeis separadas por demonstração:

- BPA: ativo;
- BPP: passivo e patrimônio líquido;
- DRE: resultado;
- DFC: fluxo de caixa, pelos métodos direto e indireto;
- DMPL: mutações do patrimônio líquido;
- DRA: resultado abrangente;
- DVA: valor adicionado;
- composição do capital e parecer do auditor.

As tabelas contábeis existem nas versões consolidada (`con`) e individual (`ind`). Uma linha representa uma conta contábil por companhia, demonstração, período, versão e ordem de exercício.

Campos importantes: `CD_CVM`, `CNPJ_CIA`, `DT_REFER`, `VERSAO`, `GRUPO_DFP`, `ORDEM_EXERC`, `CD_CONTA`, `DS_CONTA`, `VL_CONTA`, `MOEDA` e `ESCALA_MOEDA`.

### Conteúdo local

Há arquivos de 2021 a 2026. O arquivo de 2026 contém somente nove documentos e 19.915 linhas nas tabelas, pois o exercício anual de 2026 ainda não está encerrado para a maioria das companhias. A DFP de 2025 cobre 32 das 35 companhias mapeadas do universo.

### Uso na POC

Fornece valores anuais para receita, lucro, caixa, dívida e outros indicadores. A DFP de 2025 deve ser a referência anual inicial; a de 2026 não deve ser tratada como universo completo.

### Cuidados

- selecionar a maior `VERSAO` válida para cada documento;
- diferenciar consolidado de individual;
- evitar duplicar `ÚLTIMO` e `PENÚLTIMO` ao agregar;
- respeitar `ESCALA_MOEDA`: a maioria está em milhares, mas existem registros em unidade;
- contas específicas podem variar entre companhias, embora contas fixas facilitem parte do mapeamento.

## CVM ITR

### Estrutura

Repete a organização da DFP, mas representa informações trimestrais. O arquivo anual reúne vários trimestres, versões e valores comparativos.

### Conteúdo local

Há arquivos de 2021 a 2026. O ZIP de 2026 contém 19 tabelas e 3.385.715 linhas. Somente a DRE consolidada possui 145.214 linhas, 428 companhias e 220 códigos de conta. Ela cobre 32 das 35 companhias mapeadas do universo da POC.

### Uso na POC

É a melhor fonte para detectar mudanças recentes em receita, lucro, caixa e dívida.

### Cuidados

O volume elevado não significa três milhões de observações independentes. Há repetição por companhia, trimestre, versão, demonstração, consolidado/individual e ordem de exercício. A camada normalizada deve escolher a versão correta e construir valores trimestrais comparáveis sem somar acumulados indevidamente.

## CVM FCA

### Estrutura

O FCA é um conjunto cadastral anual. O ZIP de 2026 contém dez tabelas, incluindo dados gerais, endereços, auditor, diretor de relações com investidores e valores mobiliários.

A tabela geral relaciona CNPJ, código CVM, setor, situação do registro, situação do emissor e informações cadastrais. A tabela de valores mobiliários relaciona companhia, tipo do valor mobiliário, ticker, mercado, segmento e datas de negociação/listagem.

### Conteúdo local

O FCA geral de 2026 possui 678 companhias, das quais 671 aparecem com registro ativo. A tabela de valores mobiliários possui 968 registros e 510 tickers distintos.

### Uso na POC

É a ponte principal entre ticker, CNPJ da companhia e código CVM. Também fornece o setor e as datas em que um ticker esteve em negociação.

### Cuidados

O mapeamento deve respeitar `Data_Inicio_Negociacao` e `Data_Fim_Negociacao`. O snapshot de 2026 não resolveu `EGGY3` e `MBRF3`, provavelmente por mudanças recentes de código ou reorganizações. Esses dois tickers precisam de aliases históricos ou conferência manual.

## Cadastro de companhias abertas

### Estrutura e conteúdo

O arquivo corrente possui 2.680 linhas e 2.569 códigos CVM distintos. Ele inclui situação cadastral, setor, categoria de registro, endereço, responsável por relações com investidores e auditor.

Há 748 registros ativos, 1.919 cancelados e 13 suspensos por decisão administrativa.

### Uso na POC

Complementa o FCA para validar situação da companhia, nomes, setor e identificadores.

### Cuidados

Não filtrar apenas pelo nome. Usar código CVM e CNPJ, mantendo a situação cadastral e as datas. O arquivo inclui companhias antigas e canceladas, o que explica a diferença entre total e universo ativo.

## Cadastro de fundos

### Estrutura

Existem duas gerações de cadastro:

- cadastro moderno, separado em `registro_fundo`, `registro_classe` e `registro_subclasse`;
- cadastro legado e histórico da estrutura anterior à Resolução CVM 175.

O cadastro moderno contém 91.311 registros de fundo, 37.169 classes e 11.993 subclasses. Entre as classes, 33.869 estão em funcionamento normal.

### Informação contida

Os arquivos trazem CNPJ, código CVM, denominação, situação, datas de constituição e registro, classificação, público-alvo, forma de condomínio, gestor, administrador, auditor, custodiante e patrimônio informado no cadastro.

### Uso na POC

Serve para resolver o CNPJ de fundo/classe usado no CDA e apresentar nomes e situação válidos.

### Cuidados

- o CNPJ relevante nas bases novas é frequentemente o da classe, não apenas o do fundo;
- o cadastro legado corrente aparece quase todo cancelado por causa da migração regulatória e não deve ser usado sozinho para definir atividade atual;
- a relação fundo → classe → subclasse precisa ser preservada.

## CVM CDA

### Estrutura

O CDA é mensal e está disponível localmente de novembro de 2025 a outubro de 2026. Cada competência possui vários blocos:

- BLC 1: títulos públicos;
- BLC 2: cotas de fundos;
- BLC 3: swaps;
- BLC 4: ativos com código de mercado, incluindo ações, debêntures, opções, futuros e BDRs;
- BLC 5: depósitos e títulos de instituições financeiras;
- BLC 6: crédito privado e emissores;
- BLC 7: investimentos no exterior;
- BLC 8: disponibilidades e outros ativos;
- arquivos confidenciais e um arquivo separado de patrimônio líquido.

Uma linha de posição representa um fundo/classe, um ativo e uma competência, com quantidade, valor de mercado, valor de custo, compras, vendas e identificadores disponíveis.

### Conteúdo local

A competência de outubro de 2026 possui 587.863 linhas somando todos os arquivos. O BLC 4 possui 138.934 posições, 3.196 fundos/classes, 4.661 códigos de ativo e R$ 373,5 bilhões em valores positivos de posição.

O arquivo de patrimônio possui 25.519 fundos/classes. Foram encontrados 42 patrimônios negativos, que devem permanecer visíveis como exceção e não ser convertidos em zero.

Para os 40 tickers da POC, o CDA possui 6.475 posições em 744 fundos/classes, somando R$ 91,5 bilhões. Todos os 744 possuem patrimônio no CDA.

### Uso na POC

É a fonte central para responder quais fundos estavam expostos a uma companhia e qual era o valor público conhecido da posição.

### Cuidados

- o BLC 4 não contém apenas ações; o filtro deve combinar `TP_APLIC`, `TP_ATIVO` e `CD_ATIVO`;
- parte das aplicações pode ser confidencial e não aparecer com o mesmo detalhe;
- o CDA é uma fotografia mensal e possui defasagem de divulgação;
- o cálculo deve mostrar a competência utilizada e nunca chamar a posição de exposição em tempo real;
- derivativos, empréstimos e obrigações não podem ser somados como se fossem posições longas simples.

## Informe diário de fundos

### Estrutura e conteúdo

Cada linha representa um fundo/classe ou subclasse em uma data. Os campos incluem valor total da carteira, valor da cota, patrimônio líquido, captação, resgate e número de cotistas.

Há competências de novembro de 2025 a novembro de 2026. O arquivo de novembro de 2026 possui 379.638 linhas, 25.388 fundos/classes e datas de 02/11/2026 a 25/11/2026. Não foram encontrados valores ausentes de cota ou patrimônio nesse arquivo.

### Uso na POC

Fornece patrimônio próximo à data do evento e permite contextualizar a posição do CDA.

### Cuidados

O patrimônio diário e a posição mensal têm datas diferentes. A regra de junção precisa ser explícita: usar a data disponível sem avançar no tempo e mostrar a diferença entre as duas datas. Dos 744 fundos expostos ao universo, 742 aparecem no informe diário de novembro.

## Yahoo Finance

### Estrutura e conteúdo

O arquivo consolidado tem uma linha por ticker e dia de negociação. As colunas são data, ticker Yahoo, ticker B3, abertura, máxima, mínima, fechamento, fechamento ajustado, volume, dividendos, desdobramentos e ganhos de capital.

Há 57.621 linhas, 41 símbolos e cobertura de 04/01/2021 a 26/11/2026. Não há fechamento ausente. Foram identificadas 815 linhas com dividendos e 30 com desdobramentos.

Os históricos mais curtos são `EGGY3.SA`, iniciado em 08/04/2026, e `AXIA7.SA`, iniciado em 23/12/2025.

### Uso na POC

Permite calcular retornos, volatilidade, janelas de eventos, retorno relativo ao Ibovespa e cenários históricos.

### Cuidados

- usar `Adj Close` para retornos comparáveis quando o ajuste por proventos for desejado;
- manter `Close` para explicar o preço observado no pregão;
- o Yahoo Finance não é a fonte oficial da B3;
- tickers renomeados podem apresentar histórico associado ou continuidade diferente da entidade econômica esperada;
- eventos anteriores ao início de um ticker não podem ser analisados com esse histórico.

## Banco Central SGS

### Estrutura e conteúdo

Cada CSV possui somente `data` e `valor`, mas as frequências e unidades mudam por série:

- série 1: USD/BRL de venda, em reais por dólar, diária;
- série 12: CDI diário, em percentual ao dia;
- série 432: meta Selic, taxa anual repetida por dia;
- série 433: IPCA mensal, variação percentual do mês;
- série 1178: Selic anualizada com base em 252 dias úteis.

As séries diárias de câmbio, CDI e Selic anualizada possuem 1.480 observações entre 04/01/2021 e 25/11/2026. O IPCA possui 70 observações mensais até outubro de 2026. Não foram encontrados valores ausentes.

### Uso na POC

Fornece contexto macroeconômico e pode alimentar cenários combinados de ação, câmbio e juros.

### Cuidados

As séries não podem ser combinadas sem padronizar frequência e unidade. CDI diário não deve ser comparado diretamente com uma taxa Selic anual. O IPCA mensal precisa de regra própria de alinhamento com eventos diários.

## Prontidão dos relacionamentos

O encadeamento principal já é viável:

1. ticker → companhia pelo FCA;
2. companhia → documentos pelo código CVM no IPE;
3. companhia → contas financeiras pelo código CVM em ITR e DFP;
4. ticker → posições pelo código do ativo no CDA;
5. CNPJ de fundo/classe → cadastro, patrimônio do CDA e informe diário;
6. ticker e data → preço Yahoo;
7. data → contexto macro no BCB.

As lacunas atuais são:

- dois tickers sem associação automática no FCA: `EGGY3` e `MBRF3`;
- três companhias mapeadas sem DRE consolidada na DFP 2025 e no ITR 2026: `BNBR3`, `BRAP4` e `CEGR3`;
- dois fundos expostos sem registro no informe diário mais recente;
- documentos IPE ainda não baixados e sem texto extraído;
- ausência de uma chave temporal única e de regras para versões e datas.

## Modelo normalizado recomendado

A primeira camada processada deve produzir, no mínimo:

- `dim_company`: CNPJ, código CVM, nomes, setor e validade;
- `dim_security`: ticker, ISIN, tipo, companhia e vigência de negociação;
- `dim_fund`: fundo, classe, subclasse, situação e participantes;
- `fact_document`: protocolo, versão, categoria, datas, URL e arquivo local;
- `fact_financial_account`: companhia, período, demonstração, conta, escala e valor;
- `fact_position`: fundo/classe, competência, ativo, tipo, quantidade e valores;
- `fact_fund_daily`: fundo/classe, data, cota, patrimônio, captação e resgate;
- `fact_market_daily`: ticker, data, OHLC, fechamento ajustado, volume e eventos;
- `fact_macro`: série, data, frequência, unidade e valor;
- `bridge_entity_alias`: aliases históricos de ticker, CNPJ e código CVM com início e fim de validade.

## Próximos passos recomendados

1. Implementar a camada normalizada e os testes de chaves, tipos e datas.
2. Resolver manualmente ou por histórico os aliases de `EGGY3` e `MBRF3`.
3. Criar regras de seleção de versão para IPE, DFP e ITR.
4. Separar valores anuais, acumulados e trimestrais nas demonstrações.
5. Baixar os documentos do caso demonstrativo e preservar página, trecho e hash.
6. Criar a visão de exposição unindo CDA e patrimônio, sempre com data de competência.
7. Construir o estudo de eventos com `Adj Close` e `^BVSP`.
8. Manter uma tabela de exceções para datas implausíveis, PL negativo e joins não resolvidos.

## Artefatos da análise

- Perfil reproduzível: `scripts/profile_data_sources.py`.
- Métricas completas em JSON: `outputs/data_analysis/source_profile.json`.
