# T04 - Gerar avaliação anual agregada do modelo

- **Status:** CONCLUÍDA (implementação inicial em [`decisao/relatorio.py`](../../decisao/relatorio.py))
- **Prioridade:** P0
- **Dependências:** T01, T02 e conjunto completo de outputs de inferência do período
- **Consome:** `ValidationReport`, `FrozenDecision` e `EvaluationRecord`
- **Produz:** `ModelEvaluationReport`
- **Consumidor:** API, interface, comparação de modelos e planejamento de fine-tuning

## Objetivo

Consolidar as avaliações históricas de um período em métricas reproduzíveis de cobertura, acerto direcional e retorno anormal, sem executar novamente os agentes e sem alterar decisões congeladas.

O relatório mede se a direção prevista coincidiu com o comportamento posterior do preço em relação ao benchmark. Ele não afirma que o evento foi a única causa do movimento observado.

## Unidade de avaliação

- uma observação é a combinação `decision_id + ticker + horizon_days`;
- o período anual é definido por `FrozenDecision.data_corte`, não por `evaluated_at`;
- o mesmo `decision_id` não pode contribuir duas vezes para o mesmo ticker e horizonte;
- somente `EvaluationRecord.status = complete` entra nas métricas finais;
- registros `partial`, `pending` e `insufficient_price_data` entram nos contadores de cobertura, mas não no denominador da taxa de acerto;
- decisões `misto` e `indeterminado` são abstenções válidas e não são classificadas como erro ou acerto;
- horizontes ainda não maduros na data de execução são registrados como `pending`.

## Chave da versão avaliada

Resultados com proveniência diferente não podem ser misturados. Cada relatório representa exatamente uma combinação de:

```text
modelo
prompt_hash
taxonomia
analysis_schema_version
decision_schema_version
price_policy
price_data_version
benchmark
```

Se o período contiver mais de uma combinação, a task deve produzir um relatório separado para cada chave.

## Métricas obrigatórias

### Funil e cobertura

- documentos com output de inferência;
- análises válidas e inválidas;
- decisões congeladas;
- decisões direcionais (`positivo` ou `negativo`);
- abstenções (`misto` ou `indeterminado`);
- decisões com preços completos, parciais ou insuficientes;
- cobertura de congelamento;
- cobertura direcional;
- cobertura de preços;
- cobertura final avaliada.

```text
cobertura_congelamento = frozen / outputs_inferencia
cobertura_direcional = decisoes_direcionais / frozen
cobertura_precos = observacoes_completas / observacoes_maduras
cobertura_final = observacoes_pontuadas / observacoes_maduras
```

### Desempenho por horizonte

Para cada horizonte configurado em T01:

- quantidade de observações pontuadas;
- `correct`, `incorrect` e `not_applicable`;
- taxa de acerto e intervalo de confiança de 95%;
- matriz de confusão entre direção prevista e sinal do retorno anormal;
- precisão, recall e F1 para `positivo` e `negativo`;
- retorno anormal médio, mediano, mínimo, máximo, P25 e P75;
- retorno anormal ajustado ao sinal da decisão, médio e mediano.

```text
taxa_acerto = correct / (correct + incorrect)

retorno_ajustado_sinal =
    retorno_anormal,  quando direcao = positivo
   -retorno_anormal,  quando direcao = negativo
```

O intervalo da taxa de acerto deve usar método determinístico, como Wilson 95%, sem depender de nova inferência.

### Cortes analíticos

As métricas anteriores devem poder ser agrupadas por:

- classe e grupo do evento;
- confiança;
- severidade;
- ticker;
- mês do evento;
- modelo e `prompt_hash`.

Grupos com menos que o mínimo configurado de observações devem ser marcados como `sample_too_small`. O padrão inicial é `min_sample_size = 20`.

### Baselines

O relatório deve comparar o modelo com:

- sempre prever a direção majoritária do conjunto de treino ou calibração informado;
- sempre prever `positivo`;
- sorteio estratificado reproduzível com semente fixa.

Nenhum baseline pode usar o próprio período de teste para escolher parâmetros ou direção majoritária.

## Implementação

- [x] Definir configuração versionada com ano, horizontes, benchmark, amostra mínima e política de preços.
- [x] Carregar todos os outputs esperados para o período e identificar ausências.
- [x] Validar a unicidade de `decision_id + ticker + horizon_days`.
- [x] Separar registros por chave de versão antes de calcular métricas.
- [x] Construir o funil completo, incluindo inválidos, abstenções e preços insuficientes.
- [x] Calcular métricas globais e por horizonte.
- [x] Calcular intervalos de confiança e matriz de confusão.
- [x] Calcular métricas por classe, confiança, severidade, ticker e mês.
- [x] Calcular baselines sem usar o período de teste para calibração.
- [x] Carregar ou indexar os preços uma única vez; é proibido reler o CSV completo por evento.
- [x] Registrar hashes dos conjuntos de decisões, avaliações e preços utilizados.
- [x] Gerar JSON versionado e uma tabela CSV resumida.
- [x] Persistir o relatório como append-only e de forma idempotente.
- [x] Garantir que a execução não use LLM, GPU ou rede.

## Decisões de implementação

- **Entradas:** só o registro append-only (validações, decisões e avaliações). A T04 não lê preços: os retornos já estão nos `EvaluationRecord`.
- **Uma saída por documento:** se o mesmo documento foi analisado mais de uma vez com o mesmo modelo e prompt, entra só a validação mais recente; para cada decisão, entra a avaliação mais recente de cada versão de preços.
- **Funil das saídas sem decisão:** saídas inválidas ou não acionáveis não têm taxonomia nem preços; entram no funil de todos os relatórios com o mesmo modelo, prompt e schema da análise.
- **Retorno anormal por horizonte:** as estatísticas usam todas as observações completas, inclusive abstenções; o retorno ajustado ao sinal usa só as pontuadas.
- **Matriz de confusão:** o sinal observado tem três valores (`positive`, `negative`, `zero`); retorno anormal zero conta como erro para as duas direções.
- **Baselines:** calibrados com as observações completas dos anos de calibração (padrão: ano anterior), uma por documento, ticker e horizonte, de qualquer modelo. A configuração recusa calibração que inclua o ano avaliado. Sem calibração, `majority_direction` e `stratified_random` ficam `unavailable`. Cada baseline é pontuado em todas as observações completas e no subconjunto pontuado pelo modelo. O sorteio usa semente fixa por observação.
- **Cortes por modelo e `prompt_hash`:** já são a chave de cada relatório, por isso não aparecem em `slices`.
- **`prompt_hash`:** o agente de análise passou a calcular o hash só sobre as partes estáticas do prompt; antes ele incluía as evidências e cada documento formava uma versão diferente.
- **Idempotência:** `report_id` vem da chave de versão, da configuração e dos hashes das entradas; `generated_at` e `runtime` não fazem parte do conteúdo funcional.
- **Medida operável (relatório 1.1):** cada horizonte traz, além das métricas da medida do evento, o bloco `operable` (mesmas métricas, com a base na abertura do pregão seguinte a `data_corte`) e `event_vs_operable`, a comparação **pareada**: só as observações pontuadas nas duas medidas, com as duas taxas de acerto, a diferença e quantas acertaram no evento e erraram no operável (e vice-versa). Os cortes trazem a taxa operável; a cobertura traz `final_operable`. Os baselines são calculados nas duas medidas (`measure`), e os da medida operável são calibrados com os retornos operáveis dos anos de calibração. Observações de avaliações feitas antes da medida operável contam em `operable.unavailable`.
- **Desempenho:** o teste com 1.863 decisões sintéticas e quatro horizontes roda em cerca de 1 s.

## Contrato mínimo de saída

```json
{
  "schema_version": "1.0",
  "report_id": "model_eval_...",
  "status": "complete",
  "period": {
    "start": "2025-01-01",
    "end": "2025-12-31",
    "timezone": "America/Sao_Paulo"
  },
  "model_version": {
    "modelo": "qwen3.5-0.8b",
    "prompt_hash": "...",
    "taxonomia": "cvm44_art2/1.0",
    "analysis_schema_version": "0.2"
  },
  "evaluation_policy": {
    "horizons_days": [1, 5, 20, 60],
    "benchmark": "^BVSP",
    "price_type": "adjusted_close",
    "min_sample_size": 20
  },
  "funnel": {
    "inference_outputs": 1863,
    "valid_analyses": 0,
    "frozen_decisions": 0,
    "directional_decisions": 0,
    "abstentions": 0,
    "complete_price_evaluations": 0,
    "scored_observations": 0
  },
  "coverage": {
    "freezing": 0.0,
    "directional": 0.0,
    "prices": 0.0,
    "final": 0.0
  },
  "horizons": [
    {
      "horizon_days": 5,
      "sample_size": 0,
      "correct": 0,
      "incorrect": 0,
      "not_applicable": 0,
      "hit_rate": null,
      "hit_rate_ci95": {"low": null, "high": null},
      "confusion_matrix": {
        "predicted_positive_actual_positive": 0,
        "predicted_positive_actual_negative": 0,
        "predicted_negative_actual_positive": 0,
        "predicted_negative_actual_negative": 0
      },
      "abnormal_return": {
        "mean": null,
        "median": null,
        "p25": null,
        "p75": null
      },
      "signed_abnormal_return": {
        "mean": null,
        "median": null
      }
    }
  ],
  "slices": [],
  "baselines": [],
  "data_quality": {
    "duplicate_observations": 0,
    "missing_outputs": 0,
    "insufficient_price_data": 0,
    "warnings": []
  },
  "provenance": {
    "frozen_decisions_sha256": "...",
    "evaluation_records_sha256": "...",
    "price_data_sha256": "..."
  },
  "runtime": {
    "duration_ms": 0,
    "gpu_used": false,
    "network_used": false
  }
}
```

Valores zerados no exemplo são placeholders e não resultados esperados.

## Requisitos de desempenho

Para o cenário inicial de aproximadamente 1.863 Fatos Relevantes e quatro horizontes:

- concluir em até 5 minutos na PGX;
- usar menos de 1 GB de memória adicional;
- não utilizar GPU;
- não realizar chamadas de rede;
- carregar o histórico de preços uma única vez;
- produzir o mesmo conteúdo funcional quando executada novamente com as mesmas entradas.

O benchmark atual da PGX leu 1.895.877 linhas de preços em aproximadamente 2,3 segundos e indexou o período relevante em aproximadamente 2,4 segundos. Esses números são referência de capacidade, não garantia isolada do tempo total.

## Critérios de aceite

- A taxa de acerto nunca é apresentada sem cobertura e tamanho da amostra.
- Abstenções e falhas de preço não são contabilizadas como acertos ou erros.
- Nenhuma métrica mistura versões de modelo, prompt, taxonomia ou política de preços.
- Nenhum baseline é calibrado com o período de teste.
- Todo agregado pode ser reconciliado com seus `decision_id` e `evaluation_id` de origem.
- A soma dos estados do funil fecha com o total de outputs esperados.
- Reexecutar com as mesmas entradas gera o mesmo `report_id` e o mesmo conteúdo funcional.
- Alterar qualquer decisão, avaliação, preço ou política gera nova proveniência e novo `report_id`.
- O relatório diferencia reação histórica observada de causalidade do evento.
- A task passa em testes unitários com casos corretos, incorretos, abstenções, preços ausentes, duplicidades e horizontes não maduros.

## Fora de escopo

- nova inferência dos agentes;
- fine-tuning;
- seleção de hiperparâmetros usando o período de teste;
- explicação causal do movimento de preço;
- recomendação de compra ou venda.
