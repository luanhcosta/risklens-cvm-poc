# Agente de Análise Financeira: racional e contrato de saída (v0.2, rascunho)

> **Para:** quem faz o gerador de cenários (T07) e quem monta o alerta.
> **Status:** contrato **provisório**, ainda sem implementação (só este documento). Revisado contra `evidencias.md` **v2.0** (mudança grande de estrutura — ver seção 0). Escopo **reduzido ao máximo** para viabilizar o primeiro teste end-to-end da POC (ver seção 9): severidade só **contextual** nesta rodada (sem T04), sem checagem de contradição numérica (isso é do verificador), parâmetros numéricos hardcoded a validar depois.

## 0. O que mudou desde a v0.1 (para quem já lia este documento)

O agente de evidências foi redesenhado (contrato `evidencias.md` v2.0, mergeado em `main` via PR #2, `73cf61c`): o LLM deixou de rotular sentença por sentença e passou a **ler o documento inteiro e criar as evidências**. Efeitos diretos neste documento:

| v0.1 (contra `evidencias.md` v1.0) | v0.2 (contra `evidencias.md` v2.0) |
|---|---|
| cita por `segmento_id` (`p1.s2`) | cita por `id` da evidência (`ev1`); cada evidência pode ter **vários** `segmentos[]` |
| `evento_classe` opcional, cogitava-se "ausente" | `evento_classe` **obrigatório com `status = ok`** — nunca ausente nesse caso; toda a lógica de "classe ausente" foi removida (seção 4.1) |
| havia dúvida sobre um filtro de relevância vindo do agente de evidências | **confirmado que não existe** (`evidencias.md` §6: "não existe campo de relevância para risco") |
| contradição numérica do emissor (caso MRV) cogitava virar `aviso` proposto por esta análise | **confirmado que é escopo do verificador**, não desta análise (decisão registrada no plano do agente de evidências) |
| severidade combinava quantificação+T04 com sinais contextuais | **nesta rodada, só contextual** — T04 segue sem entregar, e decidiu-se não esperar por ela para testar a POC |

## 1. Contexto do projeto

**RiskLens CVM** é um copiloto proativo de risco para gestores de fundos de ações. Transforma novas informações públicas sobre companhias abertas (CVM, B3, BCB) em **alertas priorizados** e **cenários mensuráveis** de impacto sobre carteiras.

- **Princípio:** a IA interpreta e propõe; o **motor quantitativo (Python, separado do LLM)** calcula; o gestor decide. Não recomenda compra/venda e não apresenta cenários como previsões.
- **Regra de ouro:** o LLM só entra onde há ambiguidade textual; números, datas, razões financeiras e joins são feitos por código.

## 2. Onde esta etapa entra

O agente de análise financeira é a **segunda etapa**, depois do agente de evidências. Recebe evidências já recuperadas e conferidas (nunca o PDF ou o texto integral) — cada uma com uma `descricao` (leitura do LLM do agente de evidências, conferida por código quanto a números/datas) e `segmentos[]` (trechos literais que a sustentam) — e devolve uma **hipótese estruturada** sobre o evento: o que aconteceu, qual ativo é afetado, direção, severidade sugerida, confiança e horizonte. Ele **não calcula choque em % ou R$** — isso é do motor quantitativo, via o gerador de cenários (T07). A saída desta etapa é a entrada do contrato de cenários.

## 3. O que esta análise recebe

Montado pelo orquestrador, a partir do contrato `evidencias.md` v2.0:

| Campo | De onde |
|---|---|
| `evidencias[]` (`id`, `papeis`, `descricao`, `segmentos[]`, `valores[]`, `datas[]`, `verificada_no_original`) | agente de evidências; **única fonte de citação** — cite pelo `id` (`ev1`…) |
| `documento` (protocolo, versão, sha256, companhia, categoria, `assunto_declarado`, `data_entrega`) | agente de evidências |
| `evento_classe` (`{taxonomia, codigos[1..3]}`) | agente de evidências; **obrigatório quando `status = ok`** (nunca ausente nesse caso) — classificação do **documento** segundo a taxonomia da Resolução CVM nº 44/2021, art. 2º (`poc/contratos/taxonomia_evento.json`, 22 itens + `outro`) |
| `status`, `lacunas[]`, `avisos[]` | agente de evidências; base de `limites` e de `confianca` |
| `data_corte` | orquestrador |
| `ativos_candidatos[]` (tickers do emissor, com vigência) | camada de dados (T02) |
| indicadores financeiros da companhia (porte, por período) | **T04** — ainda não entregue; **não bloqueia esta rodada** (severidade é só contextual, seção 4.4) |

**Não recebe:** texto integral do documento (se faltar algo relevante, é falha de recall do agente de evidências — avisar, nunca ler o PDF por conta própria), exposição de fundos, valores em R$ do portfólio, faixas de choque, preços. Mesma lógica do agente de evidências: evita ancorar a interpretação em números que são do motor quantitativo.

**Confirmado, sem pendência:** a análise recebe **todas** as evidências que o agente de evidências manteve. Não existe, e não está previsto, nenhum filtro de relevância anterior a esta etapa.

## 4. Racional — como cada campo da saída é decidido

### 4.0 Gate de entrada

- `status != "ok"` (`evidencia_insuficiente` | `texto_insuficiente` | `formato_nao_suportado` | `falha`) → não analisa; propaga o `status`/`motivo_status` recebido e para. `evento_classe` não existe nesse caso (regra do próprio `evidencias.md`).
- `status = "ok"` mas nenhuma evidência com papel `fato_evento` sobrevivente → não há evento reconhecível; saída de insuficiência própria (`evento_nao_reconhecido`). Deve ser raro: o agente de evidências sempre tenta criar ao menos uma evidência `fato_evento` quando `status = ok`.

### 4.1 Classe do evento (`evento.classe`) — pass-through direto, sem ramo de "ausente"

Com `status = ok`, `evento_classe` **sempre vem** (1 a 3 códigos; `["outro"]` quando nenhuma classe serve ou a classificação falhou — regra do `evidencias.md` §6b). Isso elimina o ramo de "classe ausente" que o rascunho anterior precisava tratar: não há mais decisão a tomar aqui, só pass-through.

#### 4.1.1 `evento.classe` (pass-through de `evento_classe`)

- `evento.classe = evento_classe.codigos` (cópia direta, sem reinterpretação pelo LLM desta análise).
- `evento.classe_taxonomia = evento_classe.taxonomia` (ex. `cvm44_art2/1.0`).
- `evento.resumo` continua sendo produzido por esta análise (paráfrase do(s) `fato_evento`), campo distinto da classe legal.
- `["outro"]` **não** significa documento irrelevante (regra explícita do `evidencias.md` §6b) — não tratar como sinal de baixa importância.

#### 4.1.2 `evento.grupo_severidade` (derivado por código, interno — só para o racional de severidade/horizonte, seções 4.4 e 4.7)

Agrupamento próprio, por lookup determinístico a partir do código **principal** (1º) de `evento.classe` — os 22 itens da CVM são granulares demais para pesar diretamente a severidade. **Ainda não validado** por quem for calibrar o motor quantitativo/T07 (ver seção 9).

| `grupo_severidade` | códigos CVM mapeados (inciso) |
|---|---|
| `societario_governanca` | `transferencia_controle_contrato` (I), `mudanca_controle` (II), `acordo_acionistas` (III), `ingresso_saida_socio` (IV), `cancelamento_registro` (VI), `transformacao_ou_dissolucao` (VIII) |
| `m_and_a` | `reorganizacao_societaria` (VII) |
| `financeiro` | `mudanca_composicao_patrimonio` (IX), `mudanca_criterios_contabeis` (X), `resultado_ou_proventos` (XVI), `modificacao_projecoes` (XXI) |
| `divida_liquidez` | `renegociacao_dividas` (XI) |
| `valores_mobiliarios` | `autorizacao_negociacao_valores` (V), `plano_opcao_acoes` (XII), `alteracao_direitos_valores` (XIII), `desdobramento_grupamento_bonificacao` (XIV), `recompra_ou_alienacao_acoes_proprias` (XV) |
| `operacional` | `celebracao_ou_extincao_contrato` (XVII), `projeto_aprovacao_alteracao_atraso` (XVIII), `paralisacao_ou_retomada_operacao` (XIX), `tecnologia_ou_recursos` (XX) |
| `juridico_regulatorio` | `recuperacao_judicial_falencia_litigio` (XXII) |
| `outro` | `outro` |

- `evento.grupo_severidade` = grupo do código principal.
- `evento.grupos_secundarios[]` = grupos dos demais códigos (2º/3º), só quando diferentes do principal — sinal de que o evento combina naturezas distintas; não substitui o grupo principal.
- Caminho do arquivo-fonte **resolvido**: `poc/contratos/taxonomia_evento.json` (branch `feat/evidencias-agent`) — o mesmo caminho que `evidencias.md` referencia. Sem mais divergência de caminho.

### 4.2 Ativo(s) afetado(s) (`ativos_afetados[]`)

- Escolhidos **só** dentre `ativos_candidatos[]` recebidos — nunca inventados.
- Evento numa subsidiária/segmento sem ticker próprio (ex.: Moove dentro da Cosan) → o ativo afetado é o da controladora listada, com o `mecanismo` explicando a transmissão (consolidação).
- Mais de um ticker vigente do mesmo emissor (ON/PN) → todos entram, salvo evidência que distinga o efeito entre classes de ação.

### 4.3 Direção (`direcao`)

- Valores: `negativo` | `positivo` | `misto` | `indeterminado`.
- Vem de evidências com papel `impacto_declarado`.
- **Sem evidência de `impacto_declarado`, a direção é `indeterminado`** — não se infere direção só pela classe/grupo do evento.
- Mitigação (`mitigacao`) não inverte a direção; só modera confiança/severidade.

### 4.4 Severidade sugerida (`severidade_sugerida`) — **só contextual nesta rodada**

- Valores: `baixa` | `media` | `alta` | `null`. **Rótulo, nunca número** — a magnitude do choque (%/R$) nunca sai desta análise.
- **Escopo reduzido para o primeiro teste da POC:** `severidade_base.fonte` é sempre `"contextual"`. A via `quantitativa`/`mista` (comparar `quantificacao` a um indicador de porte da T04) fica **fora desta rodada** — T04 não existe ainda e não vale esperar por ela para testar o pipeline. O campo continua no esquema (seção 5) para não quebrar o contrato quando a T04 chegar.
- O julgamento contextual combina, quando disponíveis (nenhum sinal isolado decide sozinho):
  - **Escopo/abrangência** (`fato_evento`/`impacto_declarado`): evento localizado numa unidade/segmento vs. afetando toda a operação.
  - **Reversibilidade e mitigação** (`mitigacao`, `prazo`): problema já contido/mitigado tende a reduzir a severidade percebida.
  - **Natureza do evento** (`evento.grupo_severidade`): grupos como `juridico_regulatorio` e `societario_governanca` carregam risco relevante mesmo sem número associado.
  - **Impacto sobre o núcleo do negócio**: impacto declarado sobre ativos/resultado centrais pesa mais do que impacto periférico.
  - **Valores citados, quando existirem** (`valores[]` das evidências com papel `quantificacao`): entram como insumo qualitativo de magnitude ("centenas de milhões", "faixa ampla") — **sem comparação com indicador de porte** (isso é a via quantitativa, adiada). Atenção ao `explicito = false` (número nu de tabela, unidade lida pelo LLM na `descricao`): tratar com mais cautela que um valor `explicito = true`.
- **Severidade não é `null` só por falta de `quantificacao`.** Só fica `null` quando não há evidência suficiente para nenhum julgamento razoável (ex. única evidência é um `fato_evento` genérico sem nenhum outro papel).
- Limiares/pesos de cada sinal ainda **não têm critério fechado** (ver seção 9) — nesta rodada o racional é qualitativo e auditável (`severidade_base.racional` + `evidencias`), não uma fórmula.

### 4.5 Mecanismo (`mecanismo`)

Texto curto citando evidência (`impacto_declarado` e/ou `fato_evento`) explicando a cadeia causal entre o fato e o ativo (ex.: "interrupção de parte da produção reduz volume vendido no curto prazo").

### 4.6 Incerteza e confiança (`incerteza[]`, `confianca`)

- `incerteza[]` = condições citadas via papel `condicao_ou_incerteza`.
- `confianca` (`baixa`|`media`|`alta`) é rebaixada quando: existe `condicao_ou_incerteza` relevante não resolvida; existe `aviso` herdado (`texto_parcial`, `versao_nao_vigente`) sobre a evidência usada; `status` já veio `evidencia_insuficiente`; ou poucas evidências sustentam a classe/direção escolhida.
- **Contradição numérica do emissor (ex. caso MRV, R$/US$ misturados) não é verificada por esta análise** — é escopo do verificador, conforme decisão registrada pelo próprio agente de evidências. Esta análise só herda os `avisos[]` como vierem; não propõe nem assume um código de aviso novo para isso.
- Nunca `alta` se existe aviso herdado não resolvido sobre a evidência citada.

### 4.7 Horizonte sugerido (`horizonte_dias_sugerido`)

- Derivado de evidências com papel `prazo`, convertendo a data/prazo citado em dias desde `data_corte` (cálculo por código, não pelo LLM).
- Sem papel `prazo`: horizonte padrão **por `evento.grupo_severidade`**, valores **hardcoded nesta rodada** (a validar — ver seção 9), não um número livre do LLM.

### 4.8 Afirmações (`afirmacoes[]`)

Frases factuais curtas que entram no alerta final — **cada uma obrigatoriamente ligada a 1+ `id` de evidência** (`ev1`…). Afirmações sem evidência não entram no alerta final.

### 4.9 Limites (`limites[]`)

Espelha as `lacunas[]` recebidas (mesmos 6 códigos do `evidencias.md`: `sem_valor_financeiro`, `sem_quantificacao`, `sem_prazo_ou_duracao`, `sem_impacto_declarado`, `sem_mitigacao`, `sem_condicao_ou_incerteza`) + limitações próprias da análise (ex.: "direção indeterminada por ausência de impacto_declarado").

### 4.10 O que esta análise nunca faz

- Não calcula choque em %/R$ — isso é do motor quantitativo, via T07.
- Não infere **magnitude** numérica sem evidência de `quantificacao` — mas pode, e deve, julgar a **severidade** (rótulo qualitativo) a partir do contexto declarado, mesmo sem número.
- Não corrige nem formaliza contradições do emissor — só herda `avisos[]`; a checagem é do verificador.
- Não recomenda compra/venda.
- Não usa data posterior a `data_corte` como informação disponível na época do evento, mesmo citada no documento.
- Não trata `["outro"]` em `evento.classe` como sinal de irrelevância.

## 5. Esquema v0.2

```jsonc
{
  "schema_version": "0.2",
  "status": "ok",              // ok | evidencia_insuficiente | texto_insuficiente | formato_nao_suportado | falha | evento_nao_reconhecido
  "motivo_status": null,       // obrigatório se status != ok
  "data_corte": "2025-02-10",
  "agente": { "modelo": "…", "prompt_hash": null, "duracao_ms": {"llm": 0, "verificacao": 0} },

  "documento_ref": { "protocolo": "…", "versao": 1, "sha256": "…" },  // pass-through, não reprocessa

  "evento": {
    "classe": ["outro"],                    // pass-through de evento_classe.codigos; sempre presente com status = ok
    "classe_taxonomia": "cvm44_art2/1.0",   // espelha evento_classe.taxonomia
    "grupo_severidade": "outro",            // derivado por código a partir do código principal de "classe" (seção 4.1.2)
    "grupos_secundarios": [],               // grupos dos demais códigos de "classe", quando diferentes do principal
    "resumo": "…",                          // 1-2 frases, só paráfrase do(s) fato_evento, sem opinião
    "evidencias": ["ev1"]                   // ids das evidências usadas para o resumo
  },

  "ativos_afetados": [
    { "ticker": "CSAN3", "mecanismo": "consolidação: evento na controlada Moove afeta resultado da Cosan" }
  ],

  "direcao": "indeterminado",          // negativo | positivo | misto | indeterminado
  "mecanismo": "…",                    // texto curto, citando evidências por id
  "severidade_sugerida": "baixa",       // baixa | media | alta | null
  "severidade_base": {
    "fonte": "contextual",              // nesta rodada: sempre "contextual" (quantitativa | mista reservados pós-T04)
    "racional": "Evento localizado (parte de uma planta), sem vítimas, contido pelo Corpo de Bombeiros, logística e tancagem não afetadas, plano de contingência em curso.",
    "razao": null,                      // reservado pós-POC: {"quantificacao_valor":…, "indicador_t04_usado":…, "valor":…}
    "evidencias": ["ev1", "ev2", "ev3", "ev4", "ev5"]
  },
  "confianca": "media",                // baixa | media | alta
  "incerteza": ["eventuais impactos ao atendimento aos clientes da Moove"],
  "horizonte_dias_sugerido": 5,
  "metodo_sugerido": "parametrico",    // parametrico | historico | sugerido_ia — ADVISÓRIO; T07 decide; nesta rodada sempre "parametrico" (sem base quantitativa própria)

  "afirmacoes": [
    { "texto": "A companhia declara que logística e tancagem não foram afetadas.",
      "evidencias": ["ev3"] }
  ],

  "limites": ["sem_valor_financeiro", "sem_quantificacao", "sem_prazo_ou_duracao"],
  "avisos_herdados": []                // repassa avisos[] do agente de evidências sem alterar ({codigo, evidencia, detalhe}, evidencia = id)
}
```

## 6. Exemplos aplicados aos casos reais do `evidencias.md` v2.0

### 6.1 Cosan / Moove (7.1 em `evidencias.md`): evento operacional, sem números

- `evento.classe = ["outro"]` (pass-through direto); `grupo_severidade = "outro"`.
- `direcao = "indeterminado"`: há `impacto_declarado` dizendo que a logística e a tancagem **não** foram afetadas (`ev3`), mas nenhuma evidência declara efeito negativo sobre operação, ativos ou resultado.
- `severidade_sugerida = "baixa"`, `severidade_base.fonte = "contextual"`: evento **localizado** em parte da planta (`ev1`), incêndio já **contido** pelo Corpo de Bombeiros (`ev2`), logística e tancagem **não afetadas** (`ev3`), sem vítimas e com plano de contingência em curso (`ev4`, `ev5`). `grupo_severidade = outro` não carrega peso contextual próprio, então o julgamento se apoia nos outros sinais.
- `confianca = "media"` (há `condicao_ou_incerteza` em `ev5` — "eventuais impactos" — o que impede `alta` apesar do quadro favorável).
- `horizonte_dias_sugerido` = padrão hardcoded de `grupo_severidade = outro` (sem papel `prazo` nas evidências).
- `limites = ["sem_valor_financeiro", "sem_quantificacao", "sem_prazo_ou_duracao"]` (herdado de `lacunas`).

### 6.2 MRV / Resia (7.2 em `evidencias.md`): números e a contradição R$/US$

- `evento.classe = ["mudanca_composicao_patrimonio", "modificacao_projecoes"]` (pass-through); ambos mapeiam para `grupo_severidade = "financeiro"`; `grupos_secundarios = []` (mesmo grupo).
- `direcao = "negativo"` (`impacto_declarado` em `ev2`: redução no valor contábil de até US$ 144 milhões).
- `severidade_sugerida`: leitura contextual pendendo para `media`/`alta` — valor citado em centenas de milhões (`ev2`, `ev3`, `ev4`), revisão de guidance de caixa e redução de alavancagem (`ev3`, `ev4`), `grupo_severidade = financeiro` afetando o núcleo financeiro da companhia.
- `confianca`: rebaixada para `baixa`/`media` pelo `aviso` herdado `data_citada_posterior_ao_corte` (aponta `ev1`). A contradição `US$ 493 milhões` (`ev3`) × `R$ 493 milhões` (`ev4`) **não** é checada por esta análise — fica para o verificador; esta análise só repassa `ev3`/`ev4` como estão, sem tentar resolver qual moeda está certa.
- `horizonte_dias_sugerido`: derivado de `ev4` (prazo "até o final de 2026").
- `avisos_herdados = [{"codigo": "data_citada_posterior_ao_corte", "evidencia": "ev1", "detalhe": "2025-12-05 > data_corte 2025-07-11"}]`.

### 6.3 Tenda (7.3 em `evidencias.md`) — não detalhado aqui, mas relevante para testar

Caso com tabelas e `valores[].explicito = false` (números nus de tabela, ex. `36,6`, `5,5`, `334,8`): bom teste de que a análise trata esses valores como leitura do LLM (seção 4.4), não como citação explícita. Também tem o aviso `texto_parcial` em `ev6` (ordem de células duvidosa) — a `descricao` já é a leitura confiável; a análise não deve tentar reassociar números a rótulos pela ordem do `trecho`.

## 7. Como o gerador de cenários (T07) deve consumir

- Usa `ativos_afetados[].ticker` para `ativo`, `direcao` para `direção`, `horizonte_dias_sugerido` para `horizonte`, `severidade_sugerida` como ponto de partida para `severidade` — mas o choque numérico em si nunca vem desta análise, vem das faixas paramétricas/históricas do motor quantitativo.
- Nesta rodada, `severidade_base.fonte` é sempre `"contextual"` e `metodo_sugerido` é sempre `"parametrico"` (sem base numérica própria para calibrar além das faixas de referência). Quando a T04 existir, isso muda sem quebrar o esquema (campos já reservados).
- `afirmacoes[]` e `mecanismo` alimentam a "fundamentação" do alerta; `limites` e `avisos_herdados` alimentam os avisos do verificador e da interface.
- `severidade_sugerida = null` ou `direcao = indeterminado` não bloqueiam a geração de cenários paramétricos de referência (ex. 3%/7%/12%), só impedem calibração mais específica.

## 8. Garantias e limites

- **Garantido por código:** pass-through de `evento.classe`/`classe_taxonomia` a partir de `evento_classe`; lookup de `evento.grupo_severidade`/`grupos_secundarios` a partir de `evento.classe`; conversão de prazo em dias; herança de `lacunas`/`avisos`; vínculo obrigatório `afirmacao → evidência (id)`.
- **Inferência de LLM desta análise (sujeita a erro):** `evento.resumo`, `direcao`, `mecanismo`, `incerteza`, `confianca`, `metodo_sugerido`, e o rótulo de `severidade_sugerida` com seu `severidade_base.racional`. `evento.classe` em si **não** é inferência desta análise — é inferência do agente de evidências.
- **Limites conhecidos:** sem evidência de `impacto_declarado`/`quantificacao`/`prazo`, os campos correspondentes ficam `indeterminado`/`null`/padrão; eventos em subsidiárias sem ticker dependem de `ativos_candidatos` já trazer o mapeamento correto; a leitura contextual de severidade pode divergir de analista para analista em casos de fronteira — por isso carrega sempre `racional` e `evidencias` para auditoria; contradições numéricas do emissor não são resolvidas aqui (verificador); nesta rodada a severidade nunca tem base quantitativa própria (T04 pendente).

## 9. Pontos em aberto

**Resolvidos nesta revisão** (constavam da v0.1):
- ~~Caminho do `taxonomia_evento.json`~~ — confirmado `poc/contratos/taxonomia_evento.json`, igual ao que `evidencias.md` referencia.
- ~~`evento_classe` ausente~~ — não existe mais esse caso: obrigatório com `status = ok`.
- ~~Filtro de relevância~~ — confirmado que **não existe** (`evidencias.md` §6 + decisão registrada no plano do agente de evidências).
- ~~Código de aviso formal para contradição numérica do emissor~~ — **não é escopo desta análise**; é do verificador (decisão registrada no plano do agente de evidências).

**Seguem em aberto:**
1. **Mapeamento `grupo_severidade`** (7 grupos, seção 4.1.2) é proposta própria, ainda não validada por quem for calibrar severidade/horizonte no motor quantitativo/T07.
2. **T04** ainda não existe — não bloqueia esta rodada (severidade contextual), mas bloqueia a via `quantitativa`/`mista` de `severidade_base` quando for retomada.
3. **Pesos do julgamento contextual de severidade** — hoje descrito qualitativamente (seção 4.4), sem fórmula; precisa de mais exemplos rotulados antes de fixar critério.
4. **Horizontes padrão por `grupo_severidade`** — valores hardcoded nesta rodada, sem fonte oficial; a validar com quem fizer o motor quantitativo/T07.
5. ~~Branch `feat/evidencias-agent` não mergeada~~ — **resolvido**: mergeada em `main` via PR #2 (`73cf61c`). `python3 -m unittest discover -s tests -t . -p "test_evidencias*.py"` roda local e passa (244 testes, 4 skipped — os `RealPdfTest` condicionais, que precisam dos PDFs locais fora do repo). `jsonschema` já está disponível no ambiente.
6. **Nenhum LLM real rodou no agente de evidências ainda** — endpoint em `config/evidencias.yml` segue com `modelo: CONFIGURAR`; bake-off ainda não feito. **Esta é hoje a única pendência que impede um teste end-to-end com documento real/novo.** Para testar esta análise sem esperar o bake-off: usar os 3 exemplos reais do `evidencias.md` §7 (resposta escrita à mão, pipeline real) ou gerar saídas com o `LLMFalsoHeuristico` (`evidencias/dev.py`, via `python -m evidencias.eval`) sobre os documentos locais em `tmp/evidencias_proto/`.
7. **Esta análise ainda não tem nenhum código** — só este documento de contrato/racional.

## 10. Histórico

- **v0.2 (28/11/2026):** revisado contra `evidencias.md` v2.0 (evidências por `id` com `descricao`/`segmentos[]`, não mais `segmento_id` por sentença). `evento_classe` passou a obrigatório com `status = ok` — removida toda a lógica de classe ausente. Confirmado que não existe filtro de relevância. Confirmado que contradição numérica do emissor é escopo do verificador, não desta análise. Escopo da severidade reduzido a **contextual apenas** para o primeiro teste end-to-end da POC (via quantitativa/mista adiada, T04 não bloqueia mais). Identificado um bloqueio operacional para o primeiro teste real com documento novo: nenhum LLM real ainda rodou no agente de evidências (endpoint não configurado) — ver seção 9, item 6. A branch do agente de evidências já foi mergeada em `main` (PR #2) antes de este documento ser fechado.
- **v0.1 (28/11/2026):** versão inicial, contra `evidencias.md` v1.0.
