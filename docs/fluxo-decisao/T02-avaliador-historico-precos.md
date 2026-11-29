# T02 - Implementar avaliador histórico de preços

- **Status:** CONCLUÍDA (implementação inicial em [`decisao/avaliador.py`](../../decisao/avaliador.py))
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

- [x] Consumir somente registros com `status = frozen`.
- [x] Resolver pregão-base e horizontes pelo calendário de pregões.
- [x] Carregar preços ajustados do ativo e do benchmark (uma única leitura do CSV, só dos tickers necessários).
- [x] Validar cobertura, duplicidade, ordenação e valores ausentes.
- [x] Calcular retorno do ativo, do benchmark e retorno anormal.
- [x] Classificar o resultado direcional quando `avaliavel_direcionalmente = true`.
- [x] Marcar `not_applicable` para direção `misto` ou `indeterminado`.
- [x] Produzir um resultado por ativo e horizonte.
- [x] Registrar fonte, versão (sha256 do arquivo) e qualidade dos preços utilizados.
- [x] Suportar estados `pending`, `partial`, `complete` e `insufficient_price_data`.
- [x] Garantir idempotência para a mesma decisão e a mesma versão dos preços.

## Decisões de implementação

- **Calendário:** não há calendário oficial da B3 no repositório; os pregões são as datas com cotação do benchmark (`^BVSP`) em `data/raw/yahoo/prices_daily_long.csv`.
- **Preços:** `Adj Close` do Yahoo (via yfinance), que não é a série oficial da B3.
- **Ausências:** ativo sem preço na base ou em `D+N` marca aquele horizonte como `insufficient_price_data`; o registro inteiro fica `insufficient_price_data` se qualquer horizonte maduro ficar sem preço.
- **Horizonte principal:** `primary_results` traz o horizonte principal de cada ativo; `primary_result` só é preenchido quando a decisão tem um único ativo.
- **Registro:** `outputs/fluxo-decisao/avaliacoes/<evaluation_id>.json`, append-only. Nova versão dos preços gera novo `evaluation_id`.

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

