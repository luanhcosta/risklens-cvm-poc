# T03 - Implementar entrega final consolidada

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T01 e T02
- **Consome:** análise validada, `ValidationReport`, `FrozenDecision` e `EvaluationRecord`
- **Produz:** `FinalRecord`

## Objetivo

Consolidar evidências, análise, decisão congelada e avaliação histórica em uma saída auditável para API, interface ou exportação.

## Implementação

- [ ] Relacionar todos os registros pelo `decision_id`.
- [ ] Expor separadamente a informação disponível na data do evento e o resultado observado depois.
- [ ] Preservar citações pelo `id` da evidência (`ev1`…), com a `descricao` e os `segmentos[].trecho` literais.
- [ ] Destacar o resultado do horizonte principal.
- [ ] Apresentar os demais horizontes como resultados complementares.
- [ ] Incluir limites, incertezas, avisos e qualidade dos preços.
- [ ] Incluir versões, hashes e identificadores de proveniência.
- [ ] Suportar `provisional`, `partial`, `complete` e `not_evaluable`.
- [ ] Não recalcular retornos nem reinterpretar a decisão.
- [ ] Publicar JSON versionado consumível pela API e pela interface.

## Contrato mínimo de saída

```json
{
  "schema_version": "1.0",
  "record_id": "risk_evt_...",
  "status": "complete",
  "event": {
    "documento_ref": {},
    "data_corte": "2025-02-10",
    "classe": ["outro"],
    "resumo": "...",
    "evidencias": ["ev1"]
  },
  "analysis": {
    "ativos_afetados": ["CSAN3"],
    "direcao": "indeterminado",
    "mecanismo": "...",
    "severidade": "baixa",
    "confianca": "media",
    "incerteza": [],
    "afirmacoes": []
  },
  "frozen_decision": {
    "decision_id": "dec_...",
    "frozen_at": "...",
    "horizonte_primario_dias": 5,
    "analysis_sha256": "..."
  },
  "historical_evaluation": {
    "evaluation_id": "eval_...",
    "status": "complete",
    "primary_result": {
      "horizon_days": 5,
      "abnormal_return": -0.0334,
      "direction_result": "not_applicable"
    }
  },
  "limitations": {
    "limites": [
      "sem_valor_financeiro",
      "sem_quantificacao",
      "sem_prazo_ou_duracao"
    ],
    "avisos": []
  },
  "traceability": {
    "evidence_schema": "2.0",
    "analysis_schema": "0.2",
    "decision_schema": "1.0",
    "evaluation_schema": "1.0"
  }
}
```

## Estados

| Estado | Significado |
|---|---|
| `provisional` | Decisão congelada, mas nenhum horizonte foi avaliado |
| `partial` | Parte dos horizontes já foi avaliada |
| `complete` | Todos os horizontes requeridos foram avaliados |
| `not_evaluable` | Decisão válida, mas sem avaliação direcional ou sem preços suficientes |

## Critérios de aceite

- A entrega separa claramente previsão original e resultado observado.
- Toda afirmação mantém ligação com as evidências originais.
- O resultado histórico nunca modifica a decisão congelada.
- Cada valor pode ser rastreado até documento, decisão e série de preços.
- O contrato atende backtests históricos e avaliações futuras.
- A saída não depende de uma nova chamada a LLM.

