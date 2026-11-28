# Agente de Evidências: contrato de saída (v1.0, rascunho)

> **Para:** quem faz o agente de **análise financeira** (e quem monta o alerta).
> **Status:** contrato **provisório**. Ainda não há implementação. Os exemplos (seção 7) foram produzidos **manualmente** por protótipo de segmentação e rótulos (`papeis`) por inferência de um LLM (Claude). Dá para desenvolver a análise contra eles agora. A saída real deve diferir principalmente nos `papeis`. Veja a seção 10 (o que é estável e o que pode mudar).

## 1. Contexto do projeto

**RiskLens CVM** é um copiloto proativo de risco para gestores de fundos de ações. Transforma novas informações públicas sobre companhias abertas (CVM, B3, BCB) em **alertas priorizados** e **cenários mensuráveis** de impacto sobre carteiras.

- **Princípio:** a IA interpreta e propõe; o **motor quantitativo (Python, separado do LLM)** calcula; o gestor decide. Não recomenda compra/venda e não apresenta cenários como previsões. Resposta livre de LLM nunca vira número financeiro.
- **Fluxo (POC):** documento real da CVM (escolhido à mão) → **evidências** → **análise** → cenários estruturados → motor de impacto → verificador → alerta → conversa opcional do gestor. O monitoramento contínuo fica fora da POC; a POC usa casos fixos.
- **Agentes:** evidências, análise financeira, gerador de cenários, verificador, conversacional; motor quantitativo é código. Modelos **locais** (open-weight) na PGX, com endpoint único compatível com a API da OpenAI.
- **Regra de ouro:** o LLM só entra onde há ambiguidade textual; números, datas, citações e joins são feitos por código.

## 2. Onde esta etapa entra

O agente de evidências é a **primeira etapa** depois da entrada do documento. Recebe um PDF da CVM (IPE) **já baixado** e devolve **trechos literais, rastreáveis e conferidos**. Ele **não interpreta, não classifica risco, não calcula**. A análise só pode citar o que ele devolve.

## 3. O que a análise recebe

Montado pelo orquestrador:

| Campo | De onde |
|---|---|
| `evidencias[]` | agente de evidências; **única fonte de citação** (cite por `segmento_id`) |
| `documento` (companhia, categoria, `assunto_declarado`, `data_entrega`, `sha256`) | agente de evidências |
| `evento_classe` (opcional) | agente de evidências; **tipo do evento** segundo a taxonomia CVM (seção 6b); adote a mesma lista em `evento.classe` |
| `status`, `lacunas`, `avisos` | agente de evidências; base de `evidencia_insuficiente` e `limites` |
| `data_corte` | orquestrador |
| `ativos_candidatos[]` (tickers do emissor, com vigência) | camada de dados; a análise **escolhe** `ativo_afetado` daqui |
| taxonomia e valores fixos (classes, direções, severidades) | contrato D4 |

**Não recebe:** texto integral do documento (se faltar algo, é falha de recall do agente de evidências: avise), exposição de fundos, valores em R$ do portfólio, faixas de choque, preços. Isso evita ancorar a análise.

## 4. Esquema v1.0

```jsonc
{
  "schema_version": "1.0",
  "status": "ok",            // ok | evidencia_insuficiente | texto_insuficiente | formato_nao_suportado | falha
  "motivo_status": null,     // obrigatório se status != ok
  "data_corte": "2025-02-10",
  "modo": "completo",        // completo = toda sentença PT do corpo passa pelo rotulador; sem papel = descartada
                             // selecao_llm = o LLM escolhe os trechos (documento longo; fora da POC)
  "agente": { "modelo": "…", "prompt_hash": null, "extracao": "poppler-pdftotext", "ocr_aplicado": false,
              "duracao_ms": {"extracao": 0, "llm": 0, "verificacao": 0} },
  "documento": {
    "protocolo": "…", "versao": 1, "sha256": "…",
    "companhia": {"nome": "… (opcional)", "codigo_cvm": "19836"},
    "categoria": "Fato Relevante", "assunto_declarado": "…", "data_entrega": "2025-02-10"
  },
  "evento_classe": {"taxonomia": "cvm44_art2/1.0", "codigos": ["…"]},   // presente sempre que status = ok; nível do documento; 1–3 códigos (1º = principal) de poc/contratos/taxonomia_evento.json; ver seção 6b
  "evidencias": [{
    "segmento_id": "p1.s1",     // ÚNICO id da evidência: p{pagina}.s{n} = segmento n (sentença ou tabela) do corpo da página; estável entre execuções
    "tipo_segmento": "sentenca",// OPCIONAL: sentenca | tabela. Ausente = sentenca (o agente só emite o campo quando é "tabela")
    "tabela_layout": "…",       // OPCIONAL, só quando tipo_segmento = "tabela": a tabela com as colunas alinhadas (pdftotext -layout), linhas separadas por \n. Para LER a tabela, prefira este campo; o trecho segue sendo a citação literal
    "trecho": "…",              // LITERAL, copiado pelo código do texto da página
    "pagina": 1, "char_inicio": 107, "char_fim": 474,   // offsets no texto normalizado da página (seção 5)
    "papeis": ["fato_evento"],  // 1–3 papéis (1º = principal); definições na seção 6
    "valores": [{"texto": "US$ 144 milhões", "tipo": "monetario|percentual", "numero": 144000000,
                 "moeda": "USD|BRL|null", "qualificador": "exato|aprox|ate|mais_de|menos_de|faixa",
                 "numero_max": null}],   // faixa ("entre R$ X e R$ Y"): numero = mínimo, numero_max = máximo
    "datas":   [{"texto": "30 de junho de 2025", "iso": "2025-06-30", "posterior_ao_corte": false}],
    "verificada_no_original": true
  }],
  "lacunas": [],  // sem_valor_financeiro | sem_quantificacao | sem_prazo_ou_duracao | sem_impacto_declarado | sem_mitigacao | sem_condicao_ou_incerteza
  "avisos":  []   // [{"codigo": "data_citada_posterior_ao_corte|texto_parcial|versao_nao_vigente", "evidencia": "p1.s1", "detalhe": "…"}]
}
```

## 5. Regras

- **Texto normalizado da página** (base dos offsets): saída de `pdftotext -f N -l N` (sem `-layout`); cada linha com `strip`; linhas vazias descartadas; linhas unidas por **um espaço**. Offsets em code points, base 0, `char_fim` exclusivo. Vale `texto_pagina[char_inicio:char_fim] == trecho` (o código assere isso).
- **Segmentação (código):** só texto em português, decidido **por sentença** (ver abaixo); cabeçalho (até a linha-título "FATO RELEVANTE"/"COMUNICADO AO MERCADO" + subtítulo em caixa alta) e rodapé (da linha "Cidade, data" em diante) ficam de fora; o corpo é dividido em sentenças.
  - **Fronteira de sentença:** ponto, `!` ou `?` (mais aspas ou parênteses de fechamento) seguido de espaço e maiúscula (aspa ou parêntese de abertura opcionais). Não cortam: abreviações ("Sr.", "Dr.", "art.", "Mr."), iniciais ("S. Paulo"), siglas com pontos ("U.S.") e "S.A."/"Ltda." quando a palavra seguinte não abre frase ("S.A. Brasil"; "…Lei das S.A. O pagamento" corta). Numeração de item de lista ("2.", "i.", "ii.") **abre** a sentença seguinte, em vez de ficar no fim da anterior. Na dúvida estrutural a regra **não corta** (juntar duas frases é menos grave que partir uma no meio).
  - **Idioma, por sentença:** páginas com parágrafos em português e em inglês intercalados são comuns; cada sentença é classificada. Sentença em inglês é descartada; sentença com os dois idiomas misturados (layout em duas colunas lado a lado) é **mantida** com o aviso `texto_parcial` apontando para ela. O número `n` do `segmento_id` conta também as sentenças descartadas por idioma, então o id não depende do classificador.
  - **Cabeçalho:** a linha-título é detectada sem distinguir maiúsculas ("Fato Relevante", "FATO RELEVANTE", "Comunicado ao Mercado"), só nas primeiras linhas da página e ignorando símbolos soltos; o que sobra da linha não pode começar em minúscula ("Fato Relevante divulgado em…" é texto, não título). Após o título, ficam de fora os subtítulos em caixa alta e até 3 linhas curtas sem pontuação final (ex.: "Março | 2025"). Sem linha-título reconhecida, o corpo é a página inteira.
  - **Tabelas:** um bloco de linhas curtas com muitos números (mais a linha de título da tabela, ex.: "Limites de Margem Bruta Ajustada (%)") vira **um segmento só**, com `tipo_segmento = "tabela"`, e não é colado à prosa vizinha. O `trecho` é o texto das células na ordem de leitura do `pdftotext`, separadas por espaço (linhas e colunas **não** são reconstruídas, e a ordem pode vir embaralhada: ex. "… 360,0 400,0 289,4 Atual* Consolidado", com os rótulos depois dos números). **Por isso, quando o `pdftotext -layout` alinha a tabela em colunas, o segmento ganha `tabela_layout`, que é a leitura confiável** (cada linha da tabela inteira, com o rótulo e os números na mesma linha). O `tabela_layout` não substitui o `trecho` como citação (offsets e `verificada_no_original` valem para o `trecho`); toda célula do `trecho` aparece no `tabela_layout`. Tabelas que o `-layout` não alinha (ou falha) caem na heurística de linhas curtas e numéricas e saem **sem** `tabela_layout`. Prosa e tabelas compartilham a numeração `s{n}` da página, na ordem em que aparecem. O LLM rotula a tabela com `papeis` como qualquer segmento (provável `quantificacao`).
  - **`valores` em tabelas:** só entram quando a moeda ou o `%` estão junto do número ("R$ 4.100,0", "12%"). **Números nus** ("34,0", "4.100,0") **não** entram em `valores`, **mesmo quando o título da tabela traz a unidade** ("(R$ Milhões)"), porque inferir a unidade pelo título arrisca errar a escala. Quem precisar desses números lê o `tabela_layout` (ou o `trecho`).
- `trecho` é **literal**: nunca é reescrito nem resumido. O LLM devolve só rótulos (`papeis`).
- `valores`, `datas`, `qualificador`, `lacunas` e `avisos` são derivados por **código** (regex e regras). Datas dentro de citação de norma ("Lei nº 6.404, de 15 de dezembro de 1976") são ignoradas.
- **Derivação das `lacunas`:**
  - `sem_valor_financeiro`: nenhum valor monetário nas evidências.
  - `sem_quantificacao`: nenhuma evidência com papel `quantificacao` (tamanho do evento, financeiro **ou físico**).
  - `sem_prazo_ou_duracao`, `sem_impacto_declarado`, `sem_mitigacao`, `sem_condicao_ou_incerteza`: nenhuma evidência com o papel correspondente.
  - Dependem do rotulador de `papeis`; podem apontar lacuna que na verdade foi descartada por engano.
- Se `status != ok`, `motivo_status` é obrigatório e `evidencias` pode ser vazio.
- **Quando cada `status` ocorre** (implementado no pipeline): `texto_insuficiente` = o PDF não tem texto extraível suficiente (ex.: escaneado, sem OCR); `evidencia_insuficiente` = há texto, mas **nenhuma sentença de corpo em português foi encontrada** ou **o rotulador não manteve nenhuma sentença**; `formato_nao_suportado` = arquivo que não é PDF; `falha` = arquivo ausente, truncado ou ilegível. Todos exigem `motivo_status`. `evidencia_insuficiente` fala de **falta de material**, não de irrelevância do evento.
- Valores numéricos são **números**; datas são ISO.

## 6. Os 6 `papeis`

Um papel é a **função** da sentença no documento. É navegação, **não conclusão**: nenhum papel diz direção (negativo/positivo) nem severidade, isso é da análise.

| Papel | A sentença… | Alimenta na análise (expectativa, não testada) |
|---|---|---|
| `fato_evento` | diz o que aconteceu, foi decidido ou anunciado (padrão) | `evento.classe`/`resumo`; `afirmacoes` tipo fato |
| `quantificacao` | dá o **tamanho** do evento ou do impacto, financeiro ou físico (R$, %, toneladas, linhas paradas, dias) | `severidade_sugerida`; impede inventar magnitude |
| `impacto_declarado` | informa (ou nega) efeito sobre operação, ativos ou resultado | `mecanismo`, direção da hipótese |
| `mitigacao` | ações tomadas ou planejadas para conter o problema | contrapeso na severidade; `limites` |
| `condicao_ou_incerteza` | depende de algo, está pendente, é "eventual" ou sujeita a aprovação | `incerteza`; `confianca` |
| `prazo` | diz quando, até quando ou por quanto tempo | `horizonte_dias_sugerido` |

- **Lista vazia = sentença descartada** (avisos legais, declarações prospectivas genéricas, perfil da empresa, contatos). Na dúvida, mantém-se com `fato_evento`.
- A análise recebe **todas** as evidências mantidas. Os papéis são uma dica, **não um filtro**. Não existe campo de "relevância para risco".
- `quantificacao` ≠ `valores`: `valores` diz "há número monetário/percentual"; `quantificacao` diz "esta sentença informa o tamanho do evento".

## 6b. `evento_classe`: o tipo do evento

**O que é:** a classe do **documento** (não de cada frase), escolhida da taxonomia em `poc/contratos/taxonomia_evento.json`, baseada na lista de exemplos de ato ou fato relevante da **Resolução CVM nº 44/2021, art. 2º, parágrafo único** (22 itens + `outro`). É **obrigatório quando `status = ok`** e ausente quando `status != ok` (ver a regra de presença abaixo).

**Quem decide:** o LLM do agente de evidências, na **mesma chamada** que rotula os `papeis`. Não é código.

**Como o LLM conhece a taxonomia e o significado de cada classe:** ele não a "sabe de cabeça". O código **lê o arquivo `taxonomia_evento.json` e injeta no prompt**, para cada classe, o `codigo`, o `texto_cvm` (literal da norma) e a `glosa` (explicação curta em linguagem simples), mais as `regras_de_uso`. O JSON Schema da resposta restringe `codigos` aos valores desse arquivo (enum montado em tempo de execução a partir dele), então o modelo não inventa classe. A versão da taxonomia vai em `evento_classe.taxonomia` (ex.: `cvm44_art2/1.0`) e entra no `prompt_hash`.

**Regras:**
- Classifica o **evento reportado**, não suas consequências inferidas; não diz se é bom ou ruim nem a severidade.
- 1 a 3 códigos; o primeiro é o principal. Se nenhum item descreve o evento, use `outro` (não force encaixe). A frequência de `outro` é métrica de qualidade da taxonomia.
- A lista da CVM é **legal e exemplificativa**: define deveres de divulgação, não ranqueia impacto em preço, e inclui itens rotineiros. A classe é **um insumo** para decidir relevância (junto com tamanho do evento e reação histórica), **não é** a relevância.
- Para ajustar o significado de uma classe, edite a `glosa` no arquivo e suba a versão (`1.1`); o contrato não muda.
- **Regra única de presença:** com `status = ok`, o `evento_classe` **sempre vem**, com 1 a 3 códigos (nunca vazio). Se nenhuma classe descreve o evento, ou se o modelo de classificação falhou, ou se foi o baseline sem LLM, vem `["outro"]`. Só não existe quando `status != ok` (não há documento para classificar). **Não há caso de "campo ausente" com `status = ok`.**
- **Como consumir:** `["outro"]` significa "não há classe útil: decida por conta própria". **Não quer dizer documento irrelevante**; não descarte por isso. (A diferença entre "nenhuma classe serve" e "o modelo falhou" existe só nos logs do harness de avaliação, não no contrato.)
- **`outro` não é "fora da curva":** a lista da CVM é exemplificativa e deixa de fora eventos relevantes e frequentes (ex.: aumento ou redução de capital, emissão de dívida, mudança de diretoria ou conselho, rating, sinistro sem paralisação, como o incêndio do Cosan). A taxonomia pode ganhar classes novas (versão 1.1) conforme a frequência de `outro`.

## 7. Exemplos reais

Produzidos manualmente a partir dos PDFs reais (segmentação e regras por protótipo; `papeis` por inferência de LLM). Offsets conferidos por código.

### 7.1 Cosan / Moove (Fato Relevante, 10/02/2025): evento operacional, sem números

```json
{
  "schema_version": "1.0", "status": "ok", "motivo_status": null, "data_corte": "2025-02-10", "modo": "completo",
  "agente": {"modelo": "referencia-manual-claude-sonnet-5-5", "prompt_hash": null, "extracao": "poppler-pdftotext", "ocr_aplicado": false, "duracao_ms": null},
  "documento": {
    "protocolo": "019836IPE100220250104569805-67", "versao": 1,
    "sha256": "9398aa7498e341be7e703c066f4793ee9b9cef5d8ba331a75608b71335454f61",
    "companhia": {"nome": "COSAN S.A.", "codigo_cvm": "19836"},
    "categoria": "Fato Relevante", "assunto_declarado": "Incêndio em planta da Moove", "data_entrega": "2025-02-10"
  },
  "evento_classe": {"taxonomia": "cvm44_art2/1.0", "codigos": ["outro"]},
  "evidencias": [
    {"segmento_id": "p1.s1", "pagina": 1, "char_inicio": 107, "char_fim": 474,
     "trecho": "A COSAN S.A. (B3: CSAN3; NYSE: CSAN) (“Cosan” ou “Companhia”), em cumprimento ao disposto na Resolução CVM nº 44, de 23 de agosto de 2021, vem informar aos acionistas e ao mercado em geral sobre o incêndio ocorrido em parte da planta da sua controlada Moove Lubricants Holdings (“Moove”), em 08 de fevereiro de 2025, localizada na Ilha do Governador – Rio de Janeiro.",
     "papeis": ["fato_evento"], "valores": [],
     "datas": [{"texto": "08 de fevereiro de 2025", "iso": "2025-02-08", "posterior_ao_corte": false}],
     "verificada_no_original": true},
    {"segmento_id": "p1.s2", "pagina": 1, "char_inicio": 475, "char_fim": 632,
     "trecho": "O combate ao fogo que atingiu parte da área produtiva e de salas administrativas que não estavam operantes no dia, já foi finalizado pelo Corpo de Bombeiros.",
     "papeis": ["impacto_declarado", "mitigacao"], "valores": [], "datas": [], "verificada_no_original": true},
    {"segmento_id": "p1.s3", "pagina": 1, "char_inicio": 633, "char_fim": 716,
     "trecho": "A infraestrutura logística, extensa área de tancagem e armazéns não foram afetados.",
     "papeis": ["impacto_declarado"], "valores": [], "datas": [], "verificada_no_original": true},
    {"segmento_id": "p1.s4", "pagina": 1, "char_inicio": 717, "char_fim": 859,
     "trecho": "Não há vítimas e todas as medidas de contenção com vistas a minimizar os impactos, inclusive ambientais, sociais e financeiros foram adotadas.",
     "papeis": ["mitigacao", "impacto_declarado"], "valores": [], "datas": [], "verificada_no_original": true},
    {"segmento_id": "p1.s5", "pagina": 1, "char_inicio": 860, "char_fim": 994,
     "trecho": "Um plano de contingência visando a avaliação e mitigação dos eventuais impactos ao atendimento aos clientes da Moove já está em curso.",
     "papeis": ["mitigacao", "condicao_ou_incerteza"], "valores": [], "datas": [], "verificada_no_original": true}
  ],
  "lacunas": ["sem_valor_financeiro", "sem_quantificacao", "sem_prazo_ou_duracao"],
  "avisos": []
}
```

A classe `outro` é intencional: o texto diz que as áreas atingidas não estavam operantes e que a logística não foi afetada, ou seja, **não** relata paralisação (`paralisacao_ou_retomada_operacao` exigiria isso). Um incêndio sem paralisação não está na lista da CVM.

Para a análise, este caso mostra que o documento **não** informa tamanho nem duração. Quem gera cenários não pode inventar magnitude: ela vem das faixas do motor quantitativo. Também mostra que a empresa afirma que a logística não foi afetada (`impacto_declarado`) e que há incerteza ("eventuais impactos").

### 7.2 MRV / Resia (Fato Relevante, 11/07/2025): números e armadilhas

A 5ª sentença do corpo ("Informações adicionais encontram-se disponíveis…") foi **descartada** (sem papel).

```json
{
  "schema_version": "1.0", "status": "ok", "motivo_status": null, "data_corte": "2025-07-11", "modo": "completo",
  "agente": {"modelo": "referencia-manual-claude-sonnet-5-5", "prompt_hash": null, "extracao": "poppler-pdftotext", "ocr_aplicado": false, "duracao_ms": null},
  "documento": {
    "protocolo": "020915IPE110720250130256062-51", "versao": 1,
    "sha256": "142f68193bcbe92ab7bc32943f0e65bfcce8338a41f96cd31e356e5779634123",
    "companhia": {"nome": "MRV ENGENHARIA E PARTICIPAÇÕES S/A", "codigo_cvm": "20915"},
    "categoria": "Fato Relevante", "assunto_declarado": "Impairment Resia", "data_entrega": "2025-07-11"
  },
  "evento_classe": {"taxonomia": "cvm44_art2/1.0", "codigos": ["mudanca_composicao_patrimonio", "modificacao_projecoes"]},
  "evidencias": [
    {"segmento_id": "p1.s1", "pagina": 1, "char_inicio": 147, "char_fim": 852,
     "trecho": "Belo Horizonte, 11 de julho de 2025 — MRV Engenharia e Participações S.A. (B3: MRVE3) (\"Companhia\"), em cumprimento ao disposto no art. 157, §4º da Lei nº 6.404, de 15 de dezembro de 1976, conforme alterada, e na Resolução da Comissão de Valores Mobiliários nº 44, de 23 de agosto de 2021, e em continuidade ao Fato Relevante divulgado em 5 de dezembro de 2025, comunica aos seus acionistas e ao mercado em geral que, no âmbito da revisão estratégica de sua subsidiária Resia, nos Estados Unidos, definiu quais imóveis estariam contemplados no plano de desinvestimento e, portanto, seriam classificados como “disponíveis para venda”, iniciando estudos para a realização, conforme aplicável, do impairment.",
     "papeis": ["fato_evento"], "valores": [],
     "datas": [{"texto": "11 de julho de 2025", "iso": "2025-07-11", "posterior_ao_corte": false},
               {"texto": "5 de dezembro de 2025", "iso": "2025-12-05", "posterior_ao_corte": true}],
     "verificada_no_original": true},
    {"segmento_id": "p1.s2", "pagina": 1, "char_inicio": 853, "char_fim": 1455,
     "trecho": "Diante das informações recebidas e análises efetuadas baseando-se em: (i) estudos realizados para cada ativo, (ii) características mercadológicas de onde cada ativo está localizado, e (iii) laudos contratados por empresas especializadas no mercado de real estate norte americano, a Companhia reconheceu a redução no valor contábil na recuperabilidade dos ativos classificados como “disponíveis para venda” de até US$ 144 milhões, que restará refletida, após avaliação por empresa de auditoria independente, nas informações financeiras da Companhia relativas ao período encerrado em 30 de junho de 2025.",
     "papeis": ["quantificacao", "impacto_declarado", "condicao_ou_incerteza"],
     "valores": [{"texto": "US$ 144 milhões", "tipo": "monetario", "numero": 144000000, "moeda": "USD", "qualificador": "ate"}],
     "datas": [{"texto": "30 de junho de 2025", "iso": "2025-06-30", "posterior_ao_corte": false}],
     "verificada_no_original": true},
    {"segmento_id": "p1.s3", "pagina": 1, "char_inicio": 1456, "char_fim": 1683,
     "trecho": "Ao final do período de execução deste plano, a companhia terá gerado aproximadamente US$ 493 milhões de caixa, reduzindo sua alavancagem em US$ 365 milhões após retornar US$ 128 milhões de capital aos investidores dos projetos.",
     "papeis": ["quantificacao", "impacto_declarado"],
     "valores": [{"texto": "US$ 493 milhões", "tipo": "monetario", "numero": 493000000, "moeda": "USD", "qualificador": "aprox"},
                 {"texto": "US$ 365 milhões", "tipo": "monetario", "numero": 365000000, "moeda": "USD", "qualificador": "exato"},
                 {"texto": "US$ 128 milhões", "tipo": "monetario", "numero": 128000000, "moeda": "USD", "qualificador": "exato"}],
     "datas": [], "verificada_no_original": true},
    {"segmento_id": "p1.s4", "pagina": 1, "char_inicio": 1684, "char_fim": 1977,
     "trecho": "Com a atualização do plano estratégico da Resia e as projeções mencionadas nesse documento, a companhia atualizará seu guidance de geração de caixa da Resia de US$ 270 milhões em 2025, para R$ 493 milhões até o final de 2026, correspondentes a uma redução da dívida líquida de US$ 365 milhões.",
     "papeis": ["quantificacao", "prazo"],
     "valores": [{"texto": "US$ 270 milhões", "tipo": "monetario", "numero": 270000000, "moeda": "USD", "qualificador": "exato"},
                 {"texto": "R$ 493 milhões", "tipo": "monetario", "numero": 493000000, "moeda": "BRL", "qualificador": "exato"},
                 {"texto": "US$ 365 milhões", "tipo": "monetario", "numero": 365000000, "moeda": "USD", "qualificador": "exato"}],
     "datas": [], "verificada_no_original": true}
  ],
  "lacunas": ["sem_mitigacao"],
  "avisos": [{"codigo": "data_citada_posterior_ao_corte", "evidencia": "p1.s1", "detalhe": "2025-12-05 > data_corte 2025-07-11"}]
}
```

Notas para a análise:
0. `evento_classe`: o impairment é uma mudança na composição do patrimônio (IX) e o texto também atualiza o guidance de caixa (XXI). Os dois são julgamento do LLM de referência.
1. `R$ 493 milhões` (`p1.s4`) contradiz `US$ 493 milhões` (`p1.s3`) no mesmo documento. É erro do **emissor**; não é corrigido aqui. A checagem de moeda é do verificador.
2. `2025-12-05` é posterior ao corte. Fica sinalizado em `avisos`, **não é removido**.
3. Os papéis não dizem se o impacto é bom ou ruim.

## 8. Como consumir (recomendações)

- Cite evidências sempre por `segmento_id`; é o único id.
- `status != ok` → `evidencia_insuficiente = true`, com o `motivo_status`.
- Use `lacunas` para preencher `limites` e `incerteza`. Com `sem_quantificacao` ou `sem_valor_financeiro`, **não infira magnitude**; ela vem das faixas do motor.
- Trate `avisos` como sinais para o verificador e para a interface.
- Papéis são dica de navegação, não filtro nem conclusão.
- Se faltar um trecho que você precisaria, **avise**: é falha de recall do agente de evidências, não motivo para ler o PDF por conta própria.

## 9. Garantias e limites

- **Garantido por código:** `trecho` literal e verificável no original, `pagina`, offsets, `verificada_no_original`, `valores`, `datas`, `lacunas`, `avisos`.
- **Inferência de LLM (sujeita a erro):** apenas `papeis`, o descarte de boilerplate e o `evento_classe`.
- **Limites conhecidos:** tabelas (ex.: guidance, cronograma de pagamentos) são um segmento próprio (`tipo_segmento = "tabela"`); a leitura confiável é o `tabela_layout`, que só existe quando o `-layout` alinha a tabela, e o `trecho` pode vir com células fora de ordem; **números nus de tabela não entram em `valores`** (nem com a unidade no título); layout em duas colunas lado a lado (PT | EN) sai intercalado, e essas sentenças ficam marcadas com `texto_parcial`; sem linha-título reconhecida (ex.: documento que começa por manchete) o cabeçalho pode vazar para a primeira sentença; assinatura, contatos e avisos legais ao fim podem aparecer como segmentos (o rotulador os descarta); PDF escaneado sem OCR devolve `texto_insuficiente`; só português; sem hora de entrega.

## 10. Estabilidade e mudanças esperadas

- **Estável (pode desenvolver sem medo):** `segmento_id`, `tipo_segmento` e `tabela_layout` (quando presentes), `trecho`, `pagina`, offsets, `valores`, `datas`, `status`, `avisos` e o formato de `lacunas`.
- **Pode mudar com ajuste pequeno:**
  - lista de `papeis` e de códigos de `lacunas` (acréscimo ou renome);
  - `evento_classe` e a taxonomia (`taxonomia_evento.json`): glosas e códigos podem ser refinados (a versão sobe; o formato do campo não muda);
  - novos `qualificador` (ex.: `faixa`, já previsto);
  - `fatos[]` estruturados em v1.1 (aditivo, só se a análise mostrar necessidade);
  - id `protocolo#p1.s2` quando houver evidência de outro documento (v2);
  - tratamento de tabelas (hoje: segmento próprio, sem reconstruir linhas e colunas) e campos extras de `documento`.
- **Versionamento:** adicionar campo mantém a versão; renomear ou remover sobe `schema_version`, e a mudança é registrada na seção 12.

## 11. Fatos do IPE úteis para quem analisa

- `Data_Entrega` é só **data**, sem hora: não dá para saber se saiu antes ou depois do pregão.
- `Tipo` e `Espécie` vêm vazios em Fato Relevante; a classe do evento só sai do texto.
- `Assunto` é texto livre da companhia.
- Há reapresentações (`Versao` > 1); usa-se a versão vigente.
- Fatos Relevantes costumam ser bilíngues: página em PT e página em EN, parágrafos PT e EN intercalados na mesma página, ou duas colunas lado a lado. A classificação é por sentença; só o português entra.
- Documentos podem ter erros do emissor (ver MRV acima).

## 12. Histórico

- **v1.0 (28/11/2026):** publicado o JSON Schema (`evidencias.schema.json`) e os exemplos validados (`exemplos/`). Nenhum campo do esquema mudou. Esclarecimentos (não alteram a estrutura): o schema é **permissivo com campos extras**, então **consumidores devem ignorar campos desconhecidos**; `agente.duracao_ms` e `avisos[].evidencia` aceitam `null`, mas o agente real deve preenchê-los sempre que possível; `papeis` nunca é vazio na saída (vazio só existe internamente, para sentença descartada).
- **v1.0 (28/11/2026), acréscimo:** quando `status != ok` o bloco `documento` só exige `protocolo` e `versao` (o documento pode não estar no corpus, então `sha256`, `categoria`, `assunto_declarado` e `data_entrega` podem vir `null`, e `companhia` pode faltar). Com `status = ok` o `documento` continua completo, como na seção 4. Consumidores devem checar `status` antes de ler `documento`.
- **v1.0 (28/11/2026), acréscimo:** novo campo **opcional** `evento_classe` (seção 6b) e arquivo `poc/contratos/taxonomia_evento.json` (taxonomia baseada na Res. CVM 44/2021, art. 2º, parágrafo único). Exemplos e `evidencias.schema.json` atualizados (propriedade opcional). Nada foi renomeado nem removido; quem já consome o contrato pode ignorar o campo.
- **v1.0 (28/11/2026), acréscimo:** novo campo **opcional** `evidencias[].tipo_segmento` (`sentenca` | `tabela`; ausente = `sentenca`; o agente só o emite quando é `tabela`). Blocos tabulares (ex.: guidance) agora são um segmento próprio, em vez de sentenças achatadas coladas à prosa, e o cabeçalho com título em caixa mista ("Fato Relevante") deixou de vazar para a primeira sentença (regras na seção 5). Efeitos: o `segmento_id` de documentos **com tabela** ou com cabeçalho em caixa mista pode mudar em relação ao que o agente emitia antes; os exemplos Cosan e MRV não mudaram. Números nus de tabela continuam fora de `valores` (seção 9). Consumidores que ignoram campos desconhecidos não precisam mudar nada.
- **v1.0 (28/11/2026), esclarecimento (sem mudança de campos):** a segmentação em sentenças deixou de cortar em siglas com pontos ("S.A.", "U.S."), iniciais ("S. Paulo"), abreviações comuns ("Ltda.", "Sr.", "art.") e passou a abrir a sentença no número de itens de lista ("2. O Conselho…"), em vez de deixar o número no fim da sentença anterior. A regra de `faixa` em `valores` passou a reconhecer "mínimo de X e máximo de Y" (com o extenso entre parênteses) e "de X até Y". Efeito: o `segmento_id` de documentos com esses padrões pode mudar em relação a versões anteriores do agente; os exemplos Cosan e MRV não mudaram.
- **v1.0 (28/11/2026), acréscimo:** novo campo **opcional** `evidencias[].tabela_layout` (só quando `tipo_segmento = "tabela"`): a tabela com as colunas alinhadas, lida com `pdftotext -layout`. Resolve o caso em que o `trecho` da tabela sai com os rótulos separados dos números (ex.: "… 360,0 400,0 289,4 Atual* Consolidado") e passa a detectar tabelas que a heurística anterior não via (ex.: cronograma de datas de pagamento). O `trecho`, os offsets e `verificada_no_original` não mudam. Aditivo: quem ignora campos desconhecidos não precisa mudar nada, mas **a análise deve preferir `tabela_layout` ao `trecho` ao interpretar uma tabela**.
- **v1.0 (28/11/2026), esclarecimento (sem mudança de campos):** (1) o filtro de idioma passou de **por página** para **por sentença**: antes, uma página com parágrafos PT e EN intercalados em que o inglês dominava a contagem era descartada inteira (o corpo de um Fato Relevante chegou a sumir); agora só as sentenças em inglês são descartadas. Sentenças com os dois idiomas misturados são mantidas com o aviso `texto_parcial` (`evidencia` = o segmento). (2) A segmentação passou a tratar aspas e parênteses em volta do ponto final, numeração romana de itens ("i.", "ii."), "S.A."/"Ltda." no fim de frase e rodapés do tipo "São Paulo/SP," e "Brasília (DF),". Efeito: o `segmento_id` pode mudar em documentos com esses padrões em relação a versões anteriores do agente; os exemplos Cosan e MRV não mudaram.
