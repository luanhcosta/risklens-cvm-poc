# Agente de Evidências: contrato de saída (v2.1)

> **Para:** quem faz o agente de **análise financeira** (e quem monta o alerta).
> **Status:** **v2.1**, que revisa a v2.0 depois do primeiro teste com um modelo pequeno (Qwen3.5-0.8B): na v2.0 o LLM indicava âncoras (primeiras e últimas palavras) de cada trecho e o modelo copiava frases inteiras nelas, repetia e estourava o limite de tokens. Na v2.1 o LLM devolve **só a descrição** de cada evidência (sem âncoras e sem citar trechos); o **código** confere a descrição e acha os trechos de apoio. A estrutura do JSON de saída **não mudou**; mudou o que alguns campos garantem (tabela abaixo). Os exemplos (seção 7) foram produzidos por mim, **à mão**, passando uma resposta escrita pelo Claude por dentro do pipeline real: o código é de verdade; as descrições, os papéis e as classes são o que um LLM bom deveria devolver, não saída de modelo medida. Veja a seção 10 (o que é estável).

**O que mudou da v2.0 para a v2.1 (para quem já consumia a v2.0):**

| v2.0 | v2.1 |
|---|---|
| o LLM indica `pagina` e âncoras de cada trecho; o código os localiza | o LLM devolve só `papeis` e `descricao`; o código acha os `segmentos` |
| `segmentos` = trechos que sustentam a evidência, **escolhidos pelo LLM** (sempre pelo menos 1) | `segmentos` = trechos de **apoio achados por código**: os do corpo em português que contêm os números e as datas da descrição. **Pode vir vazio** (descrição sem número nem data) |
| `descricao`: 1 a 3 frases que reformulam os trechos (até 700 caracteres) | `descricao` **autossuficiente** (a análise não lê o documento): alvo de 400 e máximo de 500 caracteres, sem copiar frases do documento |
| sem limite de evidências; ids na ordem do documento | **no máximo 12 evidências**; o LLM lê o documento todo e lista da **mais importante para a menos importante**; `ev1…` seguem essa ordem |
| todo número e data da descrição existem nos trechos citados | todo número e data da descrição existem no texto do documento; sem isso a evidência é rejeitada |
| `schema_version` `"2.0"` | `"2.1"` |

Não mudam: os campos de `evidencias[]`, `segmentos[]`, `valores[]`, `datas[]`, `lacunas`, `avisos`, `status` e `evento_classe`; o `trecho` é literal (`texto_pagina[char_inicio:char_fim] == trecho`); `valores` e `datas` só trazem o que a descrição menciona e o código confirma nos segmentos. Quem lia a v2.0 só precisa tolerar `segmentos` vazio e não assumir que os segmentos foram escolhidos pelo modelo.

**O que mudou da v1.0 para a v2.0 (histórico):**

| v1.0 | v2.0 |
|---|---|
| uma evidência = uma sentença, id `segmento_id` (`p1.s2`) | uma evidência = um dado ou fato, id `ev{n}` (`ev2`) |
| `trecho`, `pagina`, `char_inicio`, `char_fim` na evidência | vão para cada item de `segmentos[]` (uma evidência pode ter vários trechos, até de páginas diferentes) |
| (não existia) | `descricao`: texto do LLM que reformula o que os trechos dizem |
| `valores`/`datas` por sentença | `valores`/`datas` só do que a **descrição menciona**, com `segmento` (qual trecho confirma) e, em `valores`, `explicito` |
| avisos apontam `segmento_id` | avisos apontam o `id` da evidência |
| `evento_classe` opcional no schema | obrigatório com `status = ok` |

## 1. Contexto do projeto

**RiskLens CVM** é um copiloto proativo de risco para gestores de fundos de ações. Transforma novas informações públicas sobre companhias abertas (CVM, B3, BCB) em **alertas priorizados** e **cenários mensuráveis** de impacto sobre carteiras.

- **Princípio:** a IA interpreta e propõe; o **motor quantitativo (Python, separado do LLM)** calcula; o gestor decide. Não recomenda compra/venda e não apresenta cenários como previsões. Resposta livre de LLM nunca vira número financeiro.
- **Fluxo (POC):** documento real da CVM (escolhido à mão) → **evidências** → **análise** → cenários estruturados → motor de impacto → verificador → alerta → conversa opcional do gestor. O monitoramento contínuo fica fora da POC; a POC usa casos fixos.
- **Agentes:** evidências, análise financeira, gerador de cenários, verificador, conversacional; motor quantitativo é código. Modelos **locais** (open-weight) na PGX, com endpoint único compatível com a API da OpenAI.
- **Regra de ouro:** o LLM só entra onde há ambiguidade textual; números, datas, citações e joins são feitos por código.

## 2. Onde esta etapa entra

O agente de evidências é a **primeira etapa** depois da entrada do documento. Recebe um PDF da CVM (IPE) **já baixado** e devolve **evidências**: dados e fatos do documento, cada um com a **descrição** de o que diz e os **trechos literais** que o sustentam, rastreáveis e conferidos por código. Ele **não avalia, não classifica risco, não calcula**. A análise só pode citar o que ele devolve.

## 3. O que a análise recebe

Montado pelo orquestrador:

| Campo | De onde |
|---|---|
| `evidencias[]` | agente de evidências; **única fonte de citação** (cite pelo `id` da evidência, `ev1`…) |
| `documento` (companhia, categoria, `assunto_declarado`, `data_entrega`, `sha256`) | agente de evidências |
| `evento_classe` | agente de evidências; **tipo do evento** segundo a taxonomia CVM (seção 6b); adote a mesma lista em `evento.classe` |
| `status`, `lacunas`, `avisos` | agente de evidências; base de `evidencia_insuficiente` e `limites` |
| `data_corte` | orquestrador |
| `ativos_candidatos[]` (tickers do emissor, com vigência) | camada de dados; a análise **escolhe** `ativo_afetado` daqui |
| taxonomia e valores fixos (classes, direções, severidades) | contrato D4 |

**Não recebe:** texto integral do documento (se faltar algo, é falha de recall do agente de evidências: avise), exposição de fundos, valores em R$ do portfólio, faixas de choque, preços. Isso evita ancorar a análise.

## 4. Esquema v2.1

```jsonc
{
  "schema_version": "2.1",
  "status": "ok",            // ok | evidencia_insuficiente | texto_insuficiente | formato_nao_suportado | falha
  "motivo_status": null,     // obrigatório se status != ok
  "data_corte": "2025-02-10",
  "modo": "completo",        // o LLM lê o documento inteiro numa chamada e escreve as evidências (selecao_llm: reservado, fora da POC)
  "agente": { "modelo": "…", "prompt_hash": "…", "extracao": "poppler-pdftotext", "ocr_aplicado": false,
              "duracao_ms": {"extracao": 0, "llm": 0, "verificacao": 0} },
  "documento": {
    "protocolo": "…", "versao": 1, "sha256": "…",
    "companhia": {"nome": "… (opcional)", "codigo_cvm": "19836"},
    "categoria": "Fato Relevante", "assunto_declarado": "…", "data_entrega": "2025-02-10"
  },
  "evento_classe": {"taxonomia": "cvm44_art2/1.0", "codigos": ["…"]},   // OBRIGATÓRIO com status = ok; nível do documento; 1–3 códigos (1º = principal) de poc/contratos/taxonomia_evento.json; ver seção 6b
  "evidencias": [{
    "id": "ev1",                // ev{n}: identifica a evidência DENTRO desta saída, na ordem em que o LLM a devolveu (da mais importante para a menos); a análise cita por ele
    "papeis": ["fato_evento"],  // 1–3 papéis (1º = principal); definições na seção 6
    "descricao": "…",           // texto do LLM, autossuficiente (a análise não lê o documento), até 500 caracteres; todo número e toda data dele existem no texto do documento (conferido por código); não avalia nem conclui
    "segmentos": [              // trechos CONTÍGUOS e LITERAIS de APOIO, achados por CÓDIGO (os que contêm os números e as datas da descrição), em ordem de documento; [] se a descrição não tem número nem data
      {"pagina": 1, "char_inicio": 107, "char_fim": 474,   // offsets no texto normalizado da página (seção 5)
       "trecho": "…"}           // idêntico ao texto da página nesses offsets
    ],
    "valores": [{"texto": "US$ 144 milhões", "tipo": "monetario|percentual", "numero": 144000000,
                 "moeda": "USD|BRL|null", "qualificador": "exato|aprox|ate|mais_de|menos_de|faixa",
                 "numero_max": null,   // só em faixa ("entre X e Y"): numero = mínimo, numero_max = máximo
                 "segmento": 0,        // índice, em segmentos, do trecho que confirma o valor
                 "explicito": true}],  // true: moeda ou % colados ao número no trecho; false: número nu de tabela, unidade lida da descrição
    "datas":   [{"texto": "30 de junho de 2025", "iso": "2025-06-30", "posterior_ao_corte": false, "segmento": 0}],
    "verificada_no_original": true  // todos os segmentos são idênticos ao texto da página (por construção; vale também com segmentos vazios)
  }],
  "lacunas": [],  // sem_valor_financeiro | sem_quantificacao | sem_prazo_ou_duracao | sem_impacto_declarado | sem_mitigacao | sem_condicao_ou_incerteza
  "avisos":  []   // [{"codigo": "data_citada_posterior_ao_corte|texto_parcial|versao_nao_vigente", "evidencia": "ev1", "detalhe": "…"}]
}
```

## 5. Regras

- **Texto normalizado da página** (base dos offsets): saída de `pdftotext -f N -l N` (sem `-layout`); cada linha com `strip`; linhas vazias descartadas; linhas unidas por **um espaço**. Offsets em code points, base 0, `char_fim` exclusivo. Para todo segmento vale `texto_pagina[char_inicio:char_fim] == trecho` (o código assere isso).
- **O LLM só escreve descrições:** o documento **não** é cortado em frases antes do LLM, e o LLM **não cita trechos nem âncoras**. Ele recebe o texto de todas as páginas, lê o documento inteiro e devolve, para cada evidência, `papeis` e `descricao`, mais a classe do evento. A resposta é controlada pelo schema: **no máximo 12 evidências** e **no máximo 500 caracteres por descrição** (o prompt pede até 400). Se o documento tiver mais informação do que cabe em 12, o LLM deve **escolher as mais importantes** (lendo o documento todo, não as primeiras que aparecerem), agrupar informações do mesmo assunto numa só evidência e **listá-las da mais importante para a menos importante**; `ev1…` seguem essa ordem. Não existe campo de relevância: a ordem é a única indicação.
- **`descricao`:** de 1 a 3 frases (até 4 linhas) com as palavras do modelo, **autossuficientes**: reúnem quem (empresa, segmento, ativo), o quê, quanto, quando e condições, porque a análise **não lê o documento**. Em tabelas, diz a que linha e coluna cada número pertence (com a ajuda da leitura alinhada do `pdftotext -layout`, que vai só no prompt). Ela **só reformula**: não avalia, não compara, não conclui ("abaixo da faixa", "piora" e "risco" são da análise) e não copia frases inteiras do documento. **Conferida por código:** todo número e toda data da descrição precisam existir no texto do documento (frases e tabelas do corpo em português), escritos como no documento; a evidência cuja descrição traga número ou data inexistente é rejeitada (com uma chance de correção) e, se persistir, descartada. Número ou data que existe no documento mas fora do corpo em português (assinatura, cabeçalho cadastral, versão em inglês; a data do documento costuma estar só na assinatura) é aceito, mas não ganha trecho de apoio.
- **`segmentos` (apoio achado por código, literais por construção):** o código procura, entre as frases e tabelas do corpo em português, os trechos que contêm os números e as datas que a descrição menciona (cobertura gulosa: a cada passo, o trecho que cobre mais itens ainda sem trecho; empate = o primeiro do documento). São **apoio**, não a citação escolhida pelo modelo: uma descrição sem número nem data tem `segmentos` vazio; um número comum (por exemplo, um ano) pode casar com uma frase vizinha do mesmo assunto; e os trechos nunca provam que a descrição associa o número ao rótulo certo. O `trecho` é idêntico ao texto da página nos offsets e os segmentos ficam ordenados por página e posição.
- **`valores` e `datas` (por evidência):** são o que a **descrição menciona** e o **código confirma** nos segmentos da própria evidência. O `numero` vem do **texto do segmento**, nunca do que o LLM digitou. `segmento` diz qual trecho confirma. Datas dentro de citação de norma ("Lei nº 6.404, de 15 de dezembro de 1976") são ignoradas.
  - `explicito = true`: moeda ou `%` colados ao número no trecho ("R$ 4.100,0", "34,0%"), lido por regex. Faixas ("entre o mínimo de X e o máximo de Y", "de X a Y") viram um valor `faixa`.
  - `explicito = false`: **número nu de tabela** ("36,6" sob uma coluna "Realizado"): o número existe literalmente no trecho (`texto` é o literal), mas o **tipo e a unidade vêm da leitura da descrição**, que usa o título da tabela. Trate como leitura do LLM, não como texto explícito (a escala, por exemplo "R$ milhões", é afirmação do LLM).
- **Tabelas:** são trechos como quaisquer outros. O `trecho` de uma tabela é o texto das células na ordem de leitura do `pdftotext` (linhas e colunas não são reconstruídas) e pode vir com as células fora de ordem (ex.: "… 360,0 400,0 289,4 Atual* Consolidado", com os rótulos depois dos números). Quando o código detecta, pelo `-layout`, que a ordem do `trecho` difere da leitura visual, a evidência que o cita recebe o aviso `texto_parcial` ("a evidência usa uma tabela cujo trecho tem as células fora da ordem de leitura…"). Nesse caso a **`descricao` é a leitura confiável da tabela**, e o `trecho` é só a citação literal: **não associe números a rótulos só pela ordem do `trecho`**.
- **Saída controlada e novas tentativas:** o código pede ao servidor um `max_tokens` proporcional ao tamanho do documento (a resposta é um resumo). Se a resposta vier **cortada por tamanho** (`finish_reason = length`), a nova tentativa **não repete o mesmo pedido**: pede no máximo 6 evidências com até 250 caracteres e não devolve ao modelo a resposta quebrada. Resposta que não é JSON válido ou foge do schema é pedida de novo (até 3 tentativas); descrições rejeitadas têm uma chance de correção.
- `lacunas`, `avisos` e `status` são derivados por **código**.
- **Derivação das `lacunas`** (sobre o conjunto das evidências):
  - `sem_valor_financeiro`: nenhuma evidência tem valor monetário em `valores`.
  - `sem_quantificacao`: nenhuma evidência com papel `quantificacao` (tamanho do evento, financeiro **ou físico**).
  - `sem_prazo_ou_duracao`, `sem_impacto_declarado`, `sem_mitigacao`, `sem_condicao_ou_incerteza`: nenhuma evidência com o papel correspondente.
  - Dependem do LLM (papéis, quais evidências criou); podem apontar lacuna que na verdade ficou de fora por engano.
- **`avisos`:** `data_citada_posterior_ao_corte` (uma por data futura **citada nos segmentos de apoio** da evidência, mesmo que a descrição não a repita; a data não é removida); `texto_parcial` (evidência com tabela de ordem duvidosa, ou com trecho com português e inglês misturados por layout em duas colunas; ou, sem `evidencia`, páginas sem texto extraível); `versao_nao_vigente` (do documento, `evidencia = null`).
- Se `status != ok`, `motivo_status` é obrigatório e `evidencias` é vazio.
- **Quando cada `status` ocorre:** `texto_insuficiente` = o PDF não tem texto extraível suficiente (ex.: escaneado, sem OCR); `evidencia_insuficiente` = há texto, mas **o LLM não produziu nenhuma evidência válida**; `formato_nao_suportado` = arquivo que não é PDF; `falha` = arquivo ausente, truncado ou ilegível, **LLM fora do ar ou resposta fora do formato após as tentativas**, ou documento grande demais para a chamada única (fora da POC). Todos exigem `motivo_status`. `evidencia_insuficiente` fala de **falta de material**, não de irrelevância do evento.
- **Ids:** `ev1`, `ev2`… na ordem em que o LLM devolveu as evidências (da mais importante para a menos importante, segundo ele; não é um campo de relevância). Valem **dentro da saída**; outra execução ou outro modelo pode criar um conjunto diferente de evidências.
- Valores numéricos são **números**; datas são ISO.

## 6. Os 6 `papeis`

Um papel é a **função** da evidência no documento. É navegação, **não conclusão**: nenhum papel diz direção (negativo/positivo) nem severidade, isso é da análise.

| Papel | A evidência… | Alimenta na análise (expectativa, não testada) |
|---|---|---|
| `fato_evento` | diz o que aconteceu, foi decidido ou anunciado (padrão) | `evento.classe`/`resumo`; `afirmacoes` tipo fato |
| `quantificacao` | dá o **tamanho** do evento ou do impacto, financeiro ou físico (R$, %, toneladas, linhas paradas, dias) | `severidade_sugerida`; impede inventar magnitude |
| `impacto_declarado` | informa (ou nega) efeito sobre operação, ativos ou resultado | `mecanismo`, direção da hipótese |
| `mitigacao` | ações tomadas ou planejadas para conter o problema | contrapeso na severidade; `limites` |
| `condicao_ou_incerteza` | depende de algo, está pendente, é "eventual" ou sujeita a aprovação | `incerteza`; `confianca` |
| `prazo` | diz quando, até quando ou por quanto tempo | `horizonte_dias_sugerido` |

- **Não vira evidência** (o LLM não a cria): avisos legais, declarações prospectivas genéricas, perfil da empresa, contatos, assinaturas. Na dúvida sobre a relevância de um dado do evento, cria-se com `fato_evento`.
- A análise recebe **todas** as evidências mantidas. Os papéis são uma dica, **não um filtro**. Não existe campo de "relevância para risco".
- `quantificacao` ≠ `valores`: `valores` diz "há número monetário/percentual"; `quantificacao` diz "esta evidência informa o tamanho do evento".

## 6b. `evento_classe`: o tipo do evento

**O que é:** a classe do **documento** (não de cada frase), escolhida da taxonomia em `poc/contratos/taxonomia_evento.json`, baseada na lista de exemplos de ato ou fato relevante da **Resolução CVM nº 44/2021, art. 2º, parágrafo único** (22 itens + `outro`). É **obrigatório quando `status = ok`** e ausente quando `status != ok` (ver a regra de presença abaixo).

**Quem decide:** o LLM do agente de evidências, na **mesma chamada** que cria as evidências e rotula os `papeis`. Não é código.

**Como o LLM conhece a taxonomia e o significado de cada classe:** ele não a "sabe de cabeça". O código **lê o arquivo `taxonomia_evento.json` e injeta no prompt**, para cada classe, o `codigo`, o `texto_cvm` (literal da norma) e a `glosa` (explicação curta em linguagem simples), mais as `regras_de_uso`. O JSON Schema da resposta restringe `codigos` aos valores desse arquivo (enum montado em tempo de execução a partir dele), então o modelo não inventa classe. A versão da taxonomia vai em `evento_classe.taxonomia` (ex.: `cvm44_art2/1.0`) e entra no `prompt_hash`.

**Regras:**
- Classifica o **evento reportado**, não suas consequências inferidas; não diz se é bom ou ruim nem a severidade.
- 1 a 3 códigos; o primeiro é o principal. Se nenhum item descreve o evento, use `outro` (não force encaixe). A frequência de `outro` é métrica de qualidade da taxonomia.
- A lista da CVM é **legal e exemplificativa**: define deveres de divulgação, não ranqueia impacto em preço, e inclui itens rotineiros. A classe é **um insumo** para decidir relevância (junto com tamanho do evento e reação histórica), **não é** a relevância.
- Para ajustar o significado de uma classe, edite a `glosa` no arquivo e suba a versão (`1.1`); o contrato não muda.
- **Regra única de presença:** com `status = ok`, o `evento_classe` **sempre vem**, com 1 a 3 códigos (nunca vazio). Se nenhuma classe descreve o evento, ou se o modelo de classificação falhou (resposta inválida após as tentativas), vem `["outro"]`. Só não existe quando `status != ok` (não há documento para classificar). **Não há caso de "campo ausente" com `status = ok`.**
- **Como consumir:** `["outro"]` significa "não há classe útil: decida por conta própria". **Não quer dizer documento irrelevante**; não descarte por isso. (A diferença entre "nenhuma classe serve" e "o modelo falhou" existe só nos logs do harness de avaliação, não no contrato.)
- **`outro` não é "fora da curva":** a lista da CVM é exemplificativa e deixa de fora eventos relevantes e frequentes (ex.: aumento ou redução de capital, emissão de dívida, mudança de diretoria ou conselho, rating, sinistro sem paralisação, como o incêndio do Cosan). A taxonomia pode ganhar classes novas (versão 1.1) conforme a frequência de `outro`.

## 7. Exemplos reais

Documentos reais da CVM. O pipeline é o de verdade (conferência da descrição, trechos de apoio, `valores`, `datas`, `lacunas`, `avisos`); a resposta do LLM (só `papeis` e `descricao`, mais a classe) foi escrita à mão (modelo `referencia-manual-claude-sonnet-5-5`). Offsets conferidos contra o texto das páginas. `duracao_ms` e `prompt_hash` são os do ambiente de geração.

### 7.1 Cosan / Moove (Fato Relevante, 10/02/2025): evento operacional, sem números

```json
{
  "schema_version": "2.1",
  "status": "ok",
  "motivo_status": null,
  "data_corte": "2025-02-10",
  "modo": "completo",
  "agente": {
    "modelo": "referencia-manual-claude-sonnet-5-5",
    "prompt_hash": "657cd5492722d2cb7b2814e381dfaa09998037428601bca019ee60849c24703f",
    "extracao": "poppler-pdftotext",
    "ocr_aplicado": false,
    "duracao_ms": {
      "extracao": 22,
      "llm": 2,
      "verificacao": 0
    }
  },
  "documento": {
    "protocolo": "019836IPE100220250104569805-67",
    "versao": 1,
    "sha256": "9398aa7498e341be7e703c066f4793ee9b9cef5d8ba331a75608b71335454f61",
    "categoria": "Fato Relevante",
    "assunto_declarado": "Incêndio em planta da Moove",
    "data_entrega": "2025-02-10",
    "companhia": {
      "codigo_cvm": "19836",
      "nome": "COSAN S.A."
    }
  },
  "evento_classe": {
    "taxonomia": "cvm44_art2/1.0",
    "codigos": [
      "outro"
    ]
  },
  "evidencias": [
    {
      "id": "ev1",
      "papeis": [
        "fato_evento"
      ],
      "descricao": "A Cosan informa o incêndio ocorrido em 08 de fevereiro de 2025 em parte da planta da sua controlada Moove Lubricants Holdings, localizada na Ilha do Governador, no Rio de Janeiro.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 107, "char_fim": 474, "trecho": "A COSAN S.A. (B3: CSAN3; NYSE: CSAN) (“Cosan” ou “Companhia”), em cumprimento ao disposto na Resolução CVM nº 44, de 23 de agosto de 2021, vem informar aos acionistas e ao mercado em geral sobre o incêndio ocorrido em parte da planta da sua controlada Moove Lubricants Holdings (“Moove”), em 08 de fevereiro de 2025, localizada na Ilha do Governador – Rio de Janeiro."}
      ],
      "valores": [],
      "datas": [
        {"texto": "08 de fevereiro de 2025", "iso": "2025-02-08", "posterior_ao_corte": false, "segmento": 0}
      ],
      "verificada_no_original": true
    },
    {
      "id": "ev2",
      "papeis": [
        "impacto_declarado",
        "mitigacao"
      ],
      "descricao": "O fogo atingiu parte da área produtiva e de salas administrativas que não estavam operantes no dia, e o combate ao fogo já foi finalizado pelo Corpo de Bombeiros.",
      "segmentos": [],
      "valores": [],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev3",
      "papeis": [
        "impacto_declarado"
      ],
      "descricao": "A infraestrutura logística, a extensa área de tancagem e os armazéns não foram afetados.",
      "segmentos": [],
      "valores": [],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev4",
      "papeis": [
        "mitigacao",
        "impacto_declarado"
      ],
      "descricao": "Não há vítimas e todas as medidas de contenção para minimizar os impactos, inclusive ambientais, sociais e financeiros, foram adotadas.",
      "segmentos": [],
      "valores": [],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev5",
      "papeis": [
        "mitigacao",
        "condicao_ou_incerteza"
      ],
      "descricao": "Um plano de contingência para avaliar e mitigar os eventuais impactos ao atendimento aos clientes da Moove já está em curso.",
      "segmentos": [],
      "valores": [],
      "datas": [],
      "verificada_no_original": true
    }
  ],
  "lacunas": [
    "sem_valor_financeiro",
    "sem_quantificacao",
    "sem_prazo_ou_duracao"
  ],
  "avisos": []
}
```

Para a análise, este caso mostra que o documento **não** informa tamanho nem duração (`lacunas`). Quem gera cenários não pode inventar magnitude: ela vem das faixas do motor quantitativo. Também mostra que a empresa afirma que a logística não foi afetada (`ev3`) e que há incerteza ("eventuais impactos", `ev5`). Só `ev1` tem `segmentos` (a data de 08/02/2025 dá ao código onde procurar o trecho); as demais descrições não têm número nem data e ficam sem trecho de apoio. Evidências com tabela aparecem na Tenda.

### 7.2 MRV / Resia (Fato Relevante, 11/07/2025): números e armadilhas

O parágrafo de remissão ("Informações adicionais encontram-se disponíveis…") **não virou evidência**.

```json
{
  "schema_version": "2.1",
  "status": "ok",
  "motivo_status": null,
  "data_corte": "2025-07-11",
  "modo": "completo",
  "agente": {
    "modelo": "referencia-manual-claude-sonnet-5-5",
    "prompt_hash": "657cd5492722d2cb7b2814e381dfaa09998037428601bca019ee60849c24703f",
    "extracao": "poppler-pdftotext",
    "ocr_aplicado": false,
    "duracao_ms": {
      "extracao": 27,
      "llm": 2,
      "verificacao": 1
    }
  },
  "documento": {
    "protocolo": "020915IPE110720250130256062-51",
    "versao": 1,
    "sha256": "142f68193bcbe92ab7bc32943f0e65bfcce8338a41f96cd31e356e5779634123",
    "categoria": "Fato Relevante",
    "assunto_declarado": "Impairment Resia",
    "data_entrega": "2025-07-11",
    "companhia": {
      "codigo_cvm": "20915",
      "nome": "MRV ENGENHARIA E PARTICIPAÇÕES S/A"
    }
  },
  "evento_classe": {
    "taxonomia": "cvm44_art2/1.0",
    "codigos": [
      "mudanca_composicao_patrimonio",
      "modificacao_projecoes"
    ]
  },
  "evidencias": [
    {
      "id": "ev1",
      "papeis": [
        "fato_evento"
      ],
      "descricao": "A MRV comunica que, na revisão estratégica da sua subsidiária Resia, nos Estados Unidos, definiu os imóveis contemplados no plano de desinvestimento, classificados como “disponíveis para venda”, e iniciou estudos para a realização, conforme aplicável, do impairment. O texto cita o Fato Relevante divulgado em 5 de dezembro de 2025.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 147, "char_fim": 852, "trecho": "Belo Horizonte, 11 de julho de 2025 — MRV Engenharia e Participações S.A. (B3: MRVE3) (\"Companhia\"), em cumprimento ao disposto no art. 157, §4º da Lei nº 6.404, de 15 de dezembro de 1976, conforme alterada, e na Resolução da Comissão de Valores Mobiliários nº 44, de 23 de agosto de 2021, e em continuidade ao Fato Relevante divulgado em 5 de dezembro de 2025, comunica aos seus acionistas e ao mercado em geral que, no âmbito da revisão estratégica de sua subsidiária Resia, nos Estados Unidos, definiu quais imóveis estariam contemplados no plano de desinvestimento e, portanto, seriam classificados como “disponíveis para venda”, iniciando estudos para a realização, conforme aplicável, do impairment."}
      ],
      "valores": [],
      "datas": [
        {"texto": "5 de dezembro de 2025", "iso": "2025-12-05", "posterior_ao_corte": true, "segmento": 0}
      ],
      "verificada_no_original": true
    },
    {
      "id": "ev2",
      "papeis": [
        "quantificacao",
        "impacto_declarado",
        "condicao_ou_incerteza"
      ],
      "descricao": "A Companhia reconheceu redução no valor contábil na recuperabilidade dos ativos classificados como “disponíveis para venda” de até US$ 144 milhões, que será refletida, após avaliação por empresa de auditoria independente, nas informações financeiras do período encerrado em 30 de junho de 2025.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 853, "char_fim": 1455, "trecho": "Diante das informações recebidas e análises efetuadas baseando-se em: (i) estudos realizados para cada ativo, (ii) características mercadológicas de onde cada ativo está localizado, e (iii) laudos contratados por empresas especializadas no mercado de real estate norte americano, a Companhia reconheceu a redução no valor contábil na recuperabilidade dos ativos classificados como “disponíveis para venda” de até US$ 144 milhões, que restará refletida, após avaliação por empresa de auditoria independente, nas informações financeiras da Companhia relativas ao período encerrado em 30 de junho de 2025."}
      ],
      "valores": [
        {"texto": "US$ 144 milhões", "tipo": "monetario", "numero": 144000000, "moeda": "USD", "qualificador": "ate", "segmento": 0, "explicito": true}
      ],
      "datas": [
        {"texto": "30 de junho de 2025", "iso": "2025-06-30", "posterior_ao_corte": false, "segmento": 0}
      ],
      "verificada_no_original": true
    },
    {
      "id": "ev3",
      "papeis": [
        "quantificacao",
        "impacto_declarado"
      ],
      "descricao": "Ao final do período de execução do plano, a companhia terá gerado aproximadamente US$ 493 milhões de caixa, reduzindo a alavancagem em US$ 365 milhões após retornar US$ 128 milhões de capital aos investidores dos projetos.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 1456, "char_fim": 1683, "trecho": "Ao final do período de execução deste plano, a companhia terá gerado aproximadamente US$ 493 milhões de caixa, reduzindo sua alavancagem em US$ 365 milhões após retornar US$ 128 milhões de capital aos investidores dos projetos."}
      ],
      "valores": [
        {"texto": "US$ 493 milhões", "tipo": "monetario", "numero": 493000000, "moeda": "USD", "qualificador": "aprox", "segmento": 0, "explicito": true},
        {"texto": "US$ 365 milhões", "tipo": "monetario", "numero": 365000000, "moeda": "USD", "qualificador": "exato", "segmento": 0, "explicito": true},
        {"texto": "US$ 128 milhões", "tipo": "monetario", "numero": 128000000, "moeda": "USD", "qualificador": "exato", "segmento": 0, "explicito": true}
      ],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev4",
      "papeis": [
        "quantificacao",
        "prazo"
      ],
      "descricao": "A Companhia atualizará o guidance de geração de caixa da Resia de US$ 270 milhões em 2025 para R$ 493 milhões até o final de 2026, correspondentes a uma redução da dívida líquida de US$ 365 milhões.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 1456, "char_fim": 1683, "trecho": "Ao final do período de execução deste plano, a companhia terá gerado aproximadamente US$ 493 milhões de caixa, reduzindo sua alavancagem em US$ 365 milhões após retornar US$ 128 milhões de capital aos investidores dos projetos."},
        {"pagina": 1, "char_inicio": 1684, "char_fim": 1977, "trecho": "Com a atualização do plano estratégico da Resia e as projeções mencionadas nesse documento, a companhia atualizará seu guidance de geração de caixa da Resia de US$ 270 milhões em 2025, para R$ 493 milhões até o final de 2026, correspondentes a uma redução da dívida líquida de US$ 365 milhões."}
      ],
      "valores": [
        {"texto": "US$ 270 milhões", "tipo": "monetario", "numero": 270000000, "moeda": "USD", "qualificador": "exato", "segmento": 1, "explicito": true},
        {"texto": "R$ 493 milhões", "tipo": "monetario", "numero": 493000000, "moeda": "BRL", "qualificador": "exato", "segmento": 1, "explicito": true},
        {"texto": "US$ 365 milhões", "tipo": "monetario", "numero": 365000000, "moeda": "USD", "qualificador": "exato", "segmento": 0, "explicito": true}
      ],
      "datas": [],
      "verificada_no_original": true
    }
  ],
  "lacunas": [
    "sem_mitigacao"
  ],
  "avisos": [
    {
      "codigo": "data_citada_posterior_ao_corte",
      "evidencia": "ev1",
      "detalhe": "2025-12-05 > data_corte 2025-07-11"
    }
  ]
}
```

Notas para a análise:
1. `R$ 493 milhões` (`ev4`) contradiz `US$ 493 milhões` (`ev3`) no mesmo documento. É erro do **emissor**; não é corrigido aqui, e a descrição o repete como está no texto. A checagem de moeda é do verificador.
2. `2025-12-05` é posterior ao corte. Fica sinalizado em `avisos` (apontando `ev1`) e permanece em `datas`.
3. Os papéis não dizem se o impacto é bom ou ruim.
4. `evento_classe`: o impairment é uma mudança na composição do patrimônio (IX) e o texto também atualiza o guidance de caixa (XXI). Os dois são julgamento do LLM de referência.

### 7.3 Tenda (Fato Relevante, 07/08/2025): guidance, tabelas e informação espalhada

É o caso que motivou a v2.0 e o que mais exercita os trechos de apoio. A informação sobre a margem da Alea está em duas frases ("anteriormente estimava-se… 20,0% a 24,0%" e depois "passou a oscilar entre… 6,0% e 10,0%"), e os valores "Realizado 6M25" **só existem na tabela**. O resultado líquido tem a prosa na página 1 e a tabela na página 2 (`ev6`, com o aviso de ordem duvidosa). Os trechos de apoio se repetem entre evidências (a frase que apresenta a seção, as frases de faixa e a tabela aparecem em `ev2` e `ev3`) porque as duas descrições mencionam números do mesmo bloco.

```json
{
  "schema_version": "2.1",
  "status": "ok",
  "motivo_status": null,
  "data_corte": "2025-08-07",
  "modo": "completo",
  "agente": {
    "modelo": "referencia-manual-claude-sonnet-5-5",
    "prompt_hash": "657cd5492722d2cb7b2814e381dfaa09998037428601bca019ee60849c24703f",
    "extracao": "poppler-pdftotext",
    "ocr_aplicado": false,
    "duracao_ms": {
      "extracao": 41,
      "llm": 8,
      "verificacao": 1
    }
  },
  "documento": {
    "protocolo": "021148IPE070820250156772467-37",
    "versao": 1,
    "sha256": "f91840b4a0c329622a8a9b4f84211d4adf2930fc98bb46be65c2cbf401a53452",
    "categoria": "Fato Relevante",
    "assunto_declarado": "Revisão das projeções (Guidance) 2025",
    "data_entrega": "2025-08-07",
    "companhia": {
      "codigo_cvm": "21148",
      "nome": "CONSTRUTORA TENDA S/A"
    }
  },
  "evento_classe": {
    "taxonomia": "cvm44_art2/1.0",
    "codigos": [
      "modificacao_projecoes"
    ]
  },
  "evidencias": [
    {
      "id": "ev1",
      "papeis": [
        "fato_evento"
      ],
      "descricao": "A Tenda informa a atualização das projeções (guidance) divulgadas anteriormente, em complemento ao Fato Relevante divulgado em 16 de dezembro de 2024.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 148, "char_fim": 714, "trecho": "CONSTRUTORA TENDA S.A. (B3: TEND3) (“Companhia” ou “Tenda”) vem, em cumprimento ao disposto no §4º do artigo 157, da Lei nº 6.404, de 15 de dezembro de 1976, bem como à Instrução CVM nº 44, de 23 de agosto de 2021, e em complemento ao Fato Relevante divulgado em 16 de dezembro de 2024, informar aos seus acionistas e ao mercado em geral sobre a atualização das projeções anteriormente divulgadas, fundamentando-se na atual expectativa da Administração da Companhia, baseada em estudos internos realizados e nas condições econômico-financeiras do mercado de atuação."}
      ],
      "valores": [],
      "datas": [
        {"texto": "16 de dezembro de 2024", "iso": "2024-12-16", "posterior_ao_corte": false, "segmento": 0}
      ],
      "verificada_no_original": true
    },
    {
      "id": "ev2",
      "papeis": [
        "quantificacao"
      ],
      "descricao": "Guidance 2025 de Margem Bruta Ajustada do segmento Tenda: faixa anterior de 34,0% a 36,0%; faixa atual de 36,0% a 37,0%; realizado em 6M25: 36,6%.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 715, "char_fim": 1208, "trecho": "Nesse contexto, apresentamos às seguintes projeções para o exercício de 2025: Em relação a Margem Bruta Ajustada, entendida como a razão entre o resultado bruto do exercício e a receita líquida consolidada do exercício, anteriormente estimava-se uma oscilação entre o mínimo de 34,0% (trinta e quatro por cento) e o máximo de 36,0% (trinta e seis por cento) para o segmento Tenda, e entre o mínimo de 20,0% (vinte por cento) e o máximo de 24,0% (vinte e quatro por cento) para o segmento Alea."},
        {"pagina": 1, "char_inicio": 1209, "char_fim": 1438, "trecho": "Considerando a atualização das projeções, a estimativa para o segmento Tenda passou a oscilar entre o mínimo de 36,0% e o máximo de 37,0%, enquanto para o segmento Alea passou a oscilar entre o mínimo de 6,0% e o máximo de 10,0%."},
        {"pagina": 1, "char_inicio": 1439, "char_fim": 1600, "trecho": "Limites de Margem Bruta Ajustada (%) Anterior Atual Inferior Superior Inferior Superior Realizado 6M25 Tenda 34,0 36,0 36,0 37,0 36,6 ALEA 20,0 24,0 6,0 10,0 5,5"}
      ],
      "valores": [
        {"texto": "34,0% (trinta e quatro por cento) e o máximo de 36,0%", "tipo": "percentual", "numero": 34, "moeda": null, "qualificador": "faixa", "numero_max": 36, "segmento": 0, "explicito": true},
        {"texto": "36,0% e o máximo de 37,0%", "tipo": "percentual", "numero": 36, "moeda": null, "qualificador": "faixa", "numero_max": 37, "segmento": 1, "explicito": true},
        {"texto": "36,6", "tipo": "percentual", "numero": 36.6, "moeda": null, "qualificador": "exato", "segmento": 2, "explicito": false}
      ],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev3",
      "papeis": [
        "quantificacao"
      ],
      "descricao": "Guidance 2025 de Margem Bruta Ajustada do segmento Alea: faixa anterior de 20,0% a 24,0%; faixa atual de 6,0% a 10,0%; realizado em 6M25: 5,5%.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 715, "char_fim": 1208, "trecho": "Nesse contexto, apresentamos às seguintes projeções para o exercício de 2025: Em relação a Margem Bruta Ajustada, entendida como a razão entre o resultado bruto do exercício e a receita líquida consolidada do exercício, anteriormente estimava-se uma oscilação entre o mínimo de 34,0% (trinta e quatro por cento) e o máximo de 36,0% (trinta e seis por cento) para o segmento Tenda, e entre o mínimo de 20,0% (vinte por cento) e o máximo de 24,0% (vinte e quatro por cento) para o segmento Alea."},
        {"pagina": 1, "char_inicio": 1209, "char_fim": 1438, "trecho": "Considerando a atualização das projeções, a estimativa para o segmento Tenda passou a oscilar entre o mínimo de 36,0% e o máximo de 37,0%, enquanto para o segmento Alea passou a oscilar entre o mínimo de 6,0% e o máximo de 10,0%."},
        {"pagina": 1, "char_inicio": 1439, "char_fim": 1600, "trecho": "Limites de Margem Bruta Ajustada (%) Anterior Atual Inferior Superior Inferior Superior Realizado 6M25 Tenda 34,0 36,0 36,0 37,0 36,6 ALEA 20,0 24,0 6,0 10,0 5,5"}
      ],
      "valores": [
        {"texto": "20,0% (vinte por cento) e o máximo de 24,0%", "tipo": "percentual", "numero": 20, "moeda": null, "qualificador": "faixa", "numero_max": 24, "segmento": 0, "explicito": true},
        {"texto": "6,0% e o máximo de 10,0%", "tipo": "percentual", "numero": 6, "moeda": null, "qualificador": "faixa", "numero_max": 10, "segmento": 1, "explicito": true},
        {"texto": "5,5", "tipo": "percentual", "numero": 5.5, "moeda": null, "qualificador": "exato", "segmento": 2, "explicito": false}
      ],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev4",
      "papeis": [
        "quantificacao"
      ],
      "descricao": "Guidance 2025 de Vendas Líquidas do segmento Tenda: faixa anterior de R$ 3.800,0 milhões a R$ 4.000,0 milhões; faixa atual de R$ 4.100,0 milhões a R$ 4.300,0 milhões; realizado em 6M25: R$ 2.039,8 milhões.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 715, "char_fim": 1208, "trecho": "Nesse contexto, apresentamos às seguintes projeções para o exercício de 2025: Em relação a Margem Bruta Ajustada, entendida como a razão entre o resultado bruto do exercício e a receita líquida consolidada do exercício, anteriormente estimava-se uma oscilação entre o mínimo de 34,0% (trinta e quatro por cento) e o máximo de 36,0% (trinta e seis por cento) para o segmento Tenda, e entre o mínimo de 20,0% (vinte por cento) e o máximo de 24,0% (vinte e quatro por cento) para o segmento Alea."},
        {"pagina": 1, "char_inicio": 1601, "char_fim": 2016, "trecho": "No que tange às Vendas Líquidas, definidas como o resultado da subtração entre as vendas brutas do exercício e os distratos realizados do exercício, ajustados todos os valores à participação societária da Tenda, anteriormente se estimava uma oscilação entre o mínimo de R$ 3.800,0 milhões e o máximo de R$ 4.000,0 milhões, e para Alea uma oscilação entre o mínimo de R$ 700,0 milhões e o máximo de R$ 800,0 milhões."},
        {"pagina": 1, "char_inicio": 2017, "char_fim": 2244, "trecho": "Com a atualização das projeções, atualmente se estima uma oscilação entre o mínimo de R$ 4.100,0 milhões e o máximo de R$ 4.300,0 milhões para o segmento Tenda, enquanto para o segmento Alea não houve alteração neste indicador."},
        {"pagina": 1, "char_inicio": 2245, "char_fim": 2431, "trecho": "Limites de Vendas Líquidas (R$ Milhões) Anterior Atual Inferior Superior Inferior Superior Realizado 6M25 Tenda 3.800,0 4.000,0 4.100,0 4.300,0 2.039,8 ALEA 700,0 800,0 700,0 800,0 244,5"}
      ],
      "valores": [
        {"texto": "R$ 3.800,0 milhões e o máximo de R$ 4.000,0 milhões", "tipo": "monetario", "numero": 3800000000, "moeda": "BRL", "qualificador": "faixa", "numero_max": 4000000000, "segmento": 1, "explicito": true},
        {"texto": "R$ 4.100,0 milhões e o máximo de R$ 4.300,0 milhões", "tipo": "monetario", "numero": 4100000000, "moeda": "BRL", "qualificador": "faixa", "numero_max": 4300000000, "segmento": 2, "explicito": true},
        {"texto": "2.039,8", "tipo": "monetario", "numero": 2039800000, "moeda": "BRL", "qualificador": "exato", "segmento": 3, "explicito": false}
      ],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev5",
      "papeis": [
        "quantificacao"
      ],
      "descricao": "Guidance 2025 de Vendas Líquidas do segmento Alea: faixa anterior de R$ 700,0 milhões a R$ 800,0 milhões; faixa atual de R$ 700,0 milhões a R$ 800,0 milhões, sem alteração; realizado em 6M25: R$ 244,5 milhões.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 715, "char_fim": 1208, "trecho": "Nesse contexto, apresentamos às seguintes projeções para o exercício de 2025: Em relação a Margem Bruta Ajustada, entendida como a razão entre o resultado bruto do exercício e a receita líquida consolidada do exercício, anteriormente estimava-se uma oscilação entre o mínimo de 34,0% (trinta e quatro por cento) e o máximo de 36,0% (trinta e seis por cento) para o segmento Tenda, e entre o mínimo de 20,0% (vinte por cento) e o máximo de 24,0% (vinte e quatro por cento) para o segmento Alea."},
        {"pagina": 1, "char_inicio": 1601, "char_fim": 2016, "trecho": "No que tange às Vendas Líquidas, definidas como o resultado da subtração entre as vendas brutas do exercício e os distratos realizados do exercício, ajustados todos os valores à participação societária da Tenda, anteriormente se estimava uma oscilação entre o mínimo de R$ 3.800,0 milhões e o máximo de R$ 4.000,0 milhões, e para Alea uma oscilação entre o mínimo de R$ 700,0 milhões e o máximo de R$ 800,0 milhões."},
        {"pagina": 1, "char_inicio": 2245, "char_fim": 2431, "trecho": "Limites de Vendas Líquidas (R$ Milhões) Anterior Atual Inferior Superior Inferior Superior Realizado 6M25 Tenda 3.800,0 4.000,0 4.100,0 4.300,0 2.039,8 ALEA 700,0 800,0 700,0 800,0 244,5"}
      ],
      "valores": [
        {"texto": "R$ 700,0 milhões e o máximo de R$ 800,0 milhões", "tipo": "monetario", "numero": 700000000, "moeda": "BRL", "qualificador": "faixa", "numero_max": 800000000, "segmento": 1, "explicito": true},
        {"texto": "244,5", "tipo": "monetario", "numero": 244500000, "moeda": "BRL", "qualificador": "exato", "segmento": 2, "explicito": false}
      ],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev6",
      "papeis": [
        "quantificacao"
      ],
      "descricao": "Guidance 2025 de Resultado Líquido: faixa anterior do segmento Tenda de R$ 360,0 milhões a R$ 380,0 milhões e do segmento Alea de zero a R$ 20,0 milhões; faixa atual do Consolidado de R$ 360,0 milhões a R$ 400,0 milhões, excluindo resultados de operações de swap; realizado em 6M25: Tenda R$ 334,8 milhões e Consolidado R$ 289,4 milhões.",
      "segmentos": [
        {"pagina": 1, "char_inicio": 715, "char_fim": 1208, "trecho": "Nesse contexto, apresentamos às seguintes projeções para o exercício de 2025: Em relação a Margem Bruta Ajustada, entendida como a razão entre o resultado bruto do exercício e a receita líquida consolidada do exercício, anteriormente estimava-se uma oscilação entre o mínimo de 34,0% (trinta e quatro por cento) e o máximo de 36,0% (trinta e seis por cento) para o segmento Tenda, e entre o mínimo de 20,0% (vinte por cento) e o máximo de 24,0% (vinte e quatro por cento) para o segmento Alea."},
        {"pagina": 1, "char_inicio": 2432, "char_fim": 2792, "trecho": "Por fim, para o Resultado Líquido, entendido como o lucro ou prejuízo apurado no exercício, após a dedução de todas as despesas operacionais, financeiras e tributárias, estimava-se uma oscilação entre o mínimo de R$ 360,0 milhões e o máximo de R$ 380,0 milhões para o segmento Tenda, e entre o mínimo de zero e o máximo de R$ 20,0 milhões para o segmento Alea."},
        {"pagina": 1, "char_inicio": 2793, "char_fim": 2995, "trecho": "Considerando as mudanças das projeções, a atualização agora considera o Resultado Líquido do Consolidado, e os limites passam a oscilar entre o mínimo de R$ 360,0 milhões e o máximo de R$ 400,0 milhões."},
        {"pagina": 2, "char_inicio": 0, "char_fim": 197, "trecho": "Limites de Resultado Líquido (R$ milhões) Anterior Inferior Superior Realizado 6M25 Tenda 360,0 380,0 334,8 ALEA 0,0 20,0 -45,4 Inferior Superior Realizado 6M25 360,0 400,0 289,4 Atual* Consolidado"}
      ],
      "valores": [
        {"texto": "R$ 360,0 milhões e o máximo de R$ 380,0 milhões", "tipo": "monetario", "numero": 360000000, "moeda": "BRL", "qualificador": "faixa", "numero_max": 380000000, "segmento": 1, "explicito": true},
        {"texto": "R$ 20,0 milhões", "tipo": "monetario", "numero": 20000000, "moeda": "BRL", "qualificador": "exato", "segmento": 1, "explicito": true},
        {"texto": "R$ 360,0 milhões e o máximo de R$ 400,0 milhões", "tipo": "monetario", "numero": 360000000, "moeda": "BRL", "qualificador": "faixa", "numero_max": 400000000, "segmento": 2, "explicito": true},
        {"texto": "334,8", "tipo": "monetario", "numero": 334800000, "moeda": "BRL", "qualificador": "exato", "segmento": 3, "explicito": false},
        {"texto": "289,4", "tipo": "monetario", "numero": 289400000, "moeda": "BRL", "qualificador": "exato", "segmento": 3, "explicito": false}
      ],
      "datas": [],
      "verificada_no_original": true
    },
    {
      "id": "ev7",
      "papeis": [
        "condicao_ou_incerteza"
      ],
      "descricao": "As estimativas e projeções estão sujeitas a diversos riscos e incertezas e dependem das condições de mercado, do desempenho da economia brasileira e de outros fatores, podendo ser objeto de revisão.",
      "segmentos": [],
      "valores": [],
      "datas": [],
      "verificada_no_original": true
    }
  ],
  "lacunas": [
    "sem_prazo_ou_duracao",
    "sem_impacto_declarado",
    "sem_mitigacao"
  ],
  "avisos": [
    {
      "codigo": "texto_parcial",
      "evidencia": "ev6",
      "detalhe": "a evidência usa uma tabela cujo trecho tem as células fora da ordem de leitura; a descrição foi escrita a partir da leitura alinhada: não associe números a rótulos ou colunas só pela ordem do trecho"
    }
  ]
}
```

Notas para a análise:
1. `ev2` e `ev3` compartilham trechos de apoio, mas `valores` traz só o que cada descrição menciona (`ev2`: faixas de 34,0%–36,0% e 36,0%–37,0% e o realizado `36,6`; `ev3`: as da Alea).
2. `"explicito": false` em `36,6`, `5,5`, `2.039,8`, `244,5`, `334,8` e `289,4`: são números nus de tabela, e a unidade (`%` ou R$ milhões) vem do título da tabela, lido pela descrição.
3. `ev7` (a ressalva sobre riscos e incertezas) não tem número nem data: `segmentos` vazio.
4. `ev6` tem o aviso `texto_parcial`: o `trecho` da tabela da página 2 termina em "289,4 Atual* Consolidado", com os rótulos depois dos números. A `descricao` associa `289,4` ao Consolidado, que é o correto.

## 8. Como consumir (recomendações)

- Cite evidências sempre pelo `id` (`ev2`). Use a **`descricao`** como a leitura da informação (ela é autossuficiente: a análise não precisa do texto do documento) e `segmentos[].trecho`, quando existir, como **apoio literal** (para o gestor abrir o original e para o verificador conferir). Cada segmento traz página e offsets.
- `status != ok` → `evidencia_insuficiente = true`, com o `motivo_status`.
- Use `lacunas` para preencher `limites` e `incerteza`. Com `sem_quantificacao` ou `sem_valor_financeiro`, **não infira magnitude**; ela vem das faixas do motor.
- Em `valores`, `explicito = false` é leitura do LLM sobre um número nu de tabela (a unidade e a escala vêm da descrição): confira antes de usar como número de entrada.
- Trate `avisos` como sinais para o verificador e para a interface. `texto_parcial` com `evidencia` quer dizer: leia a `descricao`, não a ordem das células do `trecho`.
- Papéis são dica de navegação, não filtro nem conclusão. A análise recebe **todas** as evidências.
- A mesma informação pode aparecer em mais de uma evidência (trechos de apoio repetidos): é intencional.
- `segmentos` vazio não quer dizer evidência sem base: quer dizer que a descrição não tem número nem data para o código localizar. A ordem `ev1…` é a ordem de importância dada pelo LLM.
- Se faltar uma informação que você precisaria, **avise**: é falha de recall do agente de evidências, não motivo para ler o PDF por conta própria.

## 9. Garantias e limites

- **Garantido por código:** cada `segmentos[].trecho` é **literal** e verificável no original (`pagina`, offsets, `verificada_no_original`); todo número e toda data da `descricao` existem no texto do documento; no máximo 12 evidências e 500 caracteres por descrição (schema); `valores` e `datas` (o `numero` vem do texto do segmento); `lacunas`; `avisos`; `status`.
- **Inferência de LLM (sujeita a erro):** quais evidências existem, o que cada uma resume, a ordem de importância, os `papeis`, o **texto da `descricao`** (inclusive a leitura de linhas e colunas de tabelas e a unidade dos números nus), o `evento_classe` e o que **deixou de fora**.
- **O que o código NÃO garante sobre a descrição:** que ela diga o que o trecho diz sem distorcer (só que os números e as datas existem no documento); que os segmentos de apoio sejam a frase que sustenta a descrição (são achados por número e data); que associe o número ao rótulo certo; que não contenha juízo de valor ("abaixo da faixa"). O prompt proíbe, e a análise deve tratar a descrição como leitura, com o `trecho` como prova.
- **Limites conhecidos:** o LLM pode **pular** informação (cobertura medida só no harness: frases com valor ou data cujos números nenhuma descrição menciona; não faz parte do contrato); com mais de 12 pontos relevantes o LLM escolhe os mais importantes e o restante fica de fora; tabela com ordem de células duvidosa tem aviso, e a leitura confiável é a `descricao`; layout em duas colunas lado a lado (PT | EN) sai intercalado e o trecho fica marcado com `texto_parcial`; tabela como imagem não é lida; documentos longos (acima de ~120 mil caracteres) ficam fora da chamada única e dão `falha`; PDF escaneado sem OCR devolve `texto_insuficiente`; só português; sem hora de entrega.

## 10. Estabilidade e mudanças esperadas

- **Estável (pode desenvolver sem medo):** a **estrutura** (campos de `evidencias[]`, `segmentos[]`, `valores[]`, `datas[]`), `status`, `avisos` e o formato de `lacunas`; a regra de que o `trecho` é literal e de que os números da `descricao` existem no documento.
- **Não estável entre execuções ou modelos:** o **conjunto** de evidências (quantas, como foram agrupadas, a ordem de criação) e o **texto** da `descricao`. O `id` só vale dentro da saída. Comparar modelos entre si deve ser feito sobre o resultado final do pipeline, não evidência por evidência.
- **Pode mudar de novo (introduzido na v2.1):** a heurística que acha os `segmentos` (por números e datas), os limites de 12 evidências e de 500 caracteres por descrição e a regra de ordenar por importância.
- **Pode mudar com ajuste pequeno:**
  - lista de `papeis` e de códigos de `lacunas` (acréscimo ou renome);
  - `evento_classe` e a taxonomia (`taxonomia_evento.json`): glosas e códigos podem ser refinados (a versão sobe; o formato do campo não muda);
  - novos `qualificador`;
  - campos extras de `documento`.
- **Versionamento:** adicionar campo mantém a versão; renomear ou remover sobe `schema_version`, e a mudança é registrada na seção 12.

## 11. Fatos do IPE úteis para quem analisa

- `Data_Entrega` é só **data**, sem hora: não dá para saber se saiu antes ou depois do pregão.
- `Tipo` e `Espécie` vêm vazios em Fato Relevante; a classe do evento só sai do texto.
- `Assunto` é texto livre da companhia.
- Há reapresentações (`Versao` > 1); usa-se a versão vigente.
- Fatos Relevantes costumam ser bilíngues: página em PT e página em EN, parágrafos PT e EN intercalados na mesma página, ou duas colunas lado a lado. O LLM lê o texto inteiro e cita só o português (trecho em inglês é rejeitado).
- Documentos podem ter erros do emissor (ver MRV acima).

## 12. Histórico

- **v2.1 (SUBE `schema_version` para 2.1; estrutura do JSON inalterada, mudam as garantias):** primeiro teste com um modelo pequeno (Qwen3.5-0.8B): ele copiava frases inteiras nas âncoras de início e fim, repetia, quebrava o JSON ou estourava o limite de tokens (mais de 15 mil caracteres para um documento de 2 mil), e cada nova tentativa refazia a geração inteira. **Decisão:** o LLM deixa de indicar trechos e devolve só a `descricao` (autossuficiente, alvo de 400 e máximo de 500 caracteres) e os `papeis`; o código confere a descrição contra o documento inteiro e acha os `segmentos` de apoio. **Mudanças:** (1) sem âncoras: `segmentos` passam a ser achados por código (números e datas da descrição) e podem vir vazios; (2) schema da resposta com no máximo 12 evidências e descrições de até 500 caracteres; (3) o LLM lê o documento todo e lista da mais importante para a menos importante (`ev1…` seguem essa ordem), em vez de uma evidência por dado em ordem de documento; (4) `max_tokens` proporcional ao documento; (5) resposta cortada por tamanho gera nova tentativa menor (6 evidências, 250 caracteres), sem devolver a resposta quebrada ao modelo; (6) config do cliente aceita `frequency_penalty` e `extra_body`; (7) a cobertura (diagnóstico) passa a medir se os números das frases aparecem nas descrições. **Efeito conhecido:** a verificação por citação literal escolhida pelo modelo deixa de existir; o que resta é "todo número e data da descrição existem no documento" e trechos de apoio achados por código. Resultados de benchmark da v2.0 não valem para a v2.1.
- **v2.0 (28/11/2026), MUDANÇA DE ESTRUTURA (sobe `schema_version` para 2.0):** o agente deixa de quebrar o documento em frases antes do LLM, porque isso dificultava tabelas e perdia informação espalhada em frases diferentes. O LLM lê o documento inteiro e cria as evidências. **Mudanças:** (1) a evidência deixa de ser uma sentença: o id `segmento_id` (`p1.s2`) é substituído por `id` (`ev1`…); (2) `trecho`, `pagina`, `char_inicio` e `char_fim` saem do nível da evidência e passam a `segmentos[]` (vários trechos, inclusive de páginas diferentes); (3) novo campo `descricao` (texto do LLM, com todo número e data conferidos nos trechos); (4) `valores` e `datas` passam a conter só o que a descrição menciona e o código confirma nos segmentos, ganham `segmento` e, em `valores`, `explicito` (números nus de tabela entram com `explicito = false`); (5) `avisos[].evidencia` aponta o `id`; (6) `evento_classe` passa a obrigatório com `status = ok`; (7) `data_citada_posterior_ao_corte` é calculado sobre os trechos citados; (8) `texto_parcial` também cobre evidência com tabela de ordem duvidosa. Os trechos continuam literais (localizados por código a partir de âncoras dadas pelo LLM). **Quem consumia a v1.0 precisa migrar** (tabela no início do documento). A descrição é inferência de LLM: o código só garante que números e datas existem nos trechos.
- **v1.0 (28/11/2026):** publicado o JSON Schema (`evidencias.schema.json`) e os exemplos validados (`exemplos/`). Nenhum campo do esquema mudou. Esclarecimentos (não alteram a estrutura): o schema é **permissivo com campos extras**, então **consumidores devem ignorar campos desconhecidos**; `agente.duracao_ms` e `avisos[].evidencia` aceitam `null`, mas o agente real deve preenchê-los sempre que possível; `papeis` nunca é vazio na saída (vazio só existe internamente, para sentença descartada).
- **v1.0 (28/11/2026), acréscimo:** quando `status != ok` o bloco `documento` só exige `protocolo` e `versao` (o documento pode não estar no corpus, então `sha256`, `categoria`, `assunto_declarado` e `data_entrega` podem vir `null`, e `companhia` pode faltar). Com `status = ok` o `documento` continua completo, como na seção 4. Consumidores devem checar `status` antes de ler `documento`.
- **v1.0 (28/11/2026), acréscimo:** novo campo **opcional** `evento_classe` (seção 6b) e arquivo `poc/contratos/taxonomia_evento.json` (taxonomia baseada na Res. CVM 44/2021, art. 2º, parágrafo único). Exemplos e `evidencias.schema.json` atualizados (propriedade opcional). Nada foi renomeado nem removido; quem já consome o contrato pode ignorar o campo.
- **v1.0 (28/11/2026), esclarecimento (sem mudança de campos):** a segmentação em sentenças deixou de cortar em siglas com pontos ("S.A.", "U.S."), iniciais ("S. Paulo"), abreviações comuns ("Ltda.", "Sr.", "art.") e passou a abrir a sentença no número de itens de lista ("2. O Conselho…"), em vez de deixar o número no fim da sentença anterior. A regra de `faixa` em `valores` passou a reconhecer "mínimo de X e máximo de Y" (com o extenso entre parênteses) e "de X até Y". Efeito: o `segmento_id` de documentos com esses padrões pode mudar em relação a versões anteriores do agente; os exemplos Cosan e MRV não mudaram.
- **v1.0 (28/11/2026), esclarecimento (sem mudança de campos):** tabelas (ex.: guidance, cronograma de pagamentos) passam a ser detectadas como um segmento próprio, em vez de ficarem coladas à sentença vizinha, e são entregues como **evidência comum** (mesmos campos, `segmento_id` normal). Quando a ordem das células do `trecho` é duvidosa (rótulos depois dos números, colunas embaralhadas), o agente emite o aviso `texto_parcial` apontando para o segmento. Os campos `tipo_segmento` e `tabela_layout`, cogitados durante o desenvolvimento, **não** fazem parte do contrato.
- **v1.0 (28/11/2026), esclarecimento (sem mudança de campos):** (1) o filtro de idioma passou de **por página** para **por sentença**: antes, uma página com parágrafos PT e EN intercalados em que o inglês dominava a contagem era descartada inteira (o corpo de um Fato Relevante chegou a sumir); agora só as sentenças em inglês são descartadas. Sentenças com os dois idiomas misturados são mantidas com o aviso `texto_parcial` (`evidencia` = o segmento). (2) A segmentação passou a tratar aspas e parênteses em volta do ponto final, numeração romana de itens ("i.", "ii."), "S.A."/"Ltda." no fim de frase e rodapés do tipo "São Paulo/SP," e "Brasília (DF),". Efeito: o `segmento_id` pode mudar em documentos com esses padrões em relação a versões anteriores do agente; os exemplos Cosan e MRV não mudaram.
