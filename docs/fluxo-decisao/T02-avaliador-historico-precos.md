# T02 - Implementar avaliador histórico de preços

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T01, calendário de pregões e séries históricas de ativo e benchmark
- **Consome:** `FrozenDecision`
- **Produz:** `EvaluationRecord`
- **Consumidor:** T03

## Objetivo

Medir o comportamento dos preços depois do evento sem modificar ou reinterpretar a decisão congelada.

## Política temporal

O IPE fornece data, mas não hora de entrega. Para evitar vazamento temporal, a regra inicial é:

- `t0`: fechamento ajustado do último pregão anterior a `data_corte`;
- `D+N`: fechamento ajustado do N-ésimo pregão posterior a `data_corte`;
- benchmark padrão: Ibovespa (`^BVSP`), configurável;
- horizontes: `[1, 5, 20, 60]`, preservando o horizonte principal congelado pela T01.

## Implementação

- [ ] Consumir somente registros com `status = frozen`.
- [ ] Resolver pregão-base e horizontes pelo calendário da B3.
- [ ] Carregar preços ajustados do ativo e do benchmark.
- [ ] Validar cobertura, duplicidade, ordenação e valores ausentes.
- [ ] Calcular retorno do ativo, do benchmark e retorno anormal.
- [ ] Classificar o resultado direcional quando `avaliavel_direcionalmente = true`.
- [ ] Marcar `not_applicable` para direção `misto` ou `indeterminado`.
- [ ] Produzir um resultado por ativo e horizonte.
- [ ] Registrar fonte, versão e qualidade dos preços utilizados.
- [ ] Suportar estados `pending`, `partial`, `complete` e `insufficient_price_data`.
- [ ] Garantir idempotência para a mesma decisão e a mesma versão dos preços.

## Cálculos

```text
retorno_ativo = preco_ativo_final / preco_ativo_base - 1
retorno_benchmark = preco_benchmark_final / preco_benchmark_base - 1
retorno_anormal = retorno_ativo - retorno_benchmark
```

```text
direcao positiva + retorno_anormal > 0  -> correct
direcao positiva + retorno_anormal <= 0 -> incorrect
direcao negativa + retorno_anormal < 0  -> correct
direcao negativa + retorno_anormal >= 0 -> incorrect
direcao mista ou indeterminada           -> not_applicable
```

## Contrato mínimo de saída

```json
{
  "schema_version": "1.0",
  "evaluation_id": "eval_...",
  "decision_id": "dec_...",
  "status": "complete",
  "evaluated_at": "2026-11-28T16:00:00Z",
  "price_policy": {
    "base_rule": "previous_trading_day_close",
    "price_type": "adjusted_close",
    "benchmark": "^BVSP"
  },
  "assets": [
    {
      "ticker": "CSAN3",
      "base": {"date": "2025-02-07", "price": 17.42},
      "results": [
        {
          "horizon_days": 5,
          "date": "2025-02-17",
          "asset_return": -0.0312,
          "benchmark_return": 0.0022,
          "abnormal_return": -0.0334,
          "direction_result": "not_applicable"
        }
      ]
    }
  ],
  "primary_result": {
    "horizon_days": 5,
    "direction_result": "not_applicable",
    "abnormal_return": -0.0334
  },
  "data_quality": {
    "complete": true,
    "warnings": []
  }
}
```

## Critérios de aceite

- Nenhum cálculo usa preço anterior ou posterior diferente da política declarada.
- Fins de semana e feriados são resolvidos pelo calendário de pregões.
- Preços são ajustados para proventos, desdobramentos e grupamentos.
- O resultado é reproduzível a partir de `decision_id` e da versão dos preços.
- Decisões `misto` e `indeterminado` não são classificadas como erro.
- Reexecução com os mesmos dados gera o mesmo conteúdo funcional.
- O `EvaluationRecord` contém tudo que a T03 precisa para a consolidação.

