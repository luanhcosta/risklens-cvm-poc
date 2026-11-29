"""T02: avalia a decisão congelada com os preços posteriores (docs/fluxo-decisao/T02).

Política temporal: `t0` é o fechamento ajustado do último pregão anterior a `data_corte`; `D+N` é o fechamento
ajustado do N-ésimo pregão posterior a `data_corte` (o IPE não informa a hora de entrega). A decisão congelada
nunca é alterada; o resultado é reproduzível a partir de `decision_id` e da versão dos preços.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import EVALUATION_SCHEMA_VERSION
from .precos import BasePrecos, n_esimo_pregao_apos, pregao_anterior
from .registro import Registro, sha256_json

EVALUATOR_VERSION = "1.0"
CASAS = 6


def resultado_direcional(direcao: str, retorno_anormal: float) -> str:
    if direcao == "positivo":
        return "correct" if retorno_anormal > 0 else "incorrect"
    if direcao == "negativo":
        return "correct" if retorno_anormal < 0 else "incorrect"
    return "not_applicable"


def _retorno(final: float, base: float) -> float:
    return round(final / base - 1, CASAS)


def avaliar(decisao: dict, precos: BasePrecos, agora: datetime | None = None) -> dict:
    """EvaluationRecord da decisão. Função pura: não grava nada."""
    if decisao.get("status") != "frozen":
        raise ValueError(f"só decisões congeladas são avaliadas (status = {decisao.get('status')})")
    agora = agora or datetime.now(timezone.utc)
    plano = decisao["evaluation_plan"]
    if plano["benchmark"] != precos.benchmark:
        raise ValueError(f"benchmark do plano {plano['benchmark']} != benchmark dos preços {precos.benchmark}")
    data_corte, direcao = decisao["data_corte"], decisao["decision"]["direcao"]
    calendario, horizontes = precos.calendario, plano["horizontes_dias"]
    avisos: list[str] = list(precos.avisos)

    data_base = pregao_anterior(calendario, data_corte)
    bench_base = precos.preco(precos.benchmark, data_base) if data_base else None
    ativos, estados = [], []
    for ticker in decisao["ativos"]:
        preco_base = precos.preco(ticker, data_base) if data_base else None
        resultados = []
        if data_base is None or preco_base is None or bench_base is None:
            motivo = ("sem pregão anterior a data_corte" if data_base is None else
                      f"{ticker} sem preço em {data_base}" if preco_base is None else f"benchmark sem preço em {data_base}")
            avisos.append(motivo)
            estados += ["insufficient_price_data"] * len(horizontes)
            ativos.append({"ticker": ticker, "base": {"date": data_base, "price": preco_base},
                           "status": "insufficient_price_data", "results": []})
            continue
        for horizonte in horizontes:
            data_final = n_esimo_pregao_apos(calendario, data_corte, horizonte)
            if data_final is None:
                resultados.append({"horizon_days": horizonte, "date": None, "status": "pending"})
                estados.append("pending")
                continue
            final, bench_final = precos.preco(ticker, data_final), precos.preco(precos.benchmark, data_final)
            if final is None or bench_final is None:
                avisos.append(f"{ticker} sem preço em {data_final} (D+{horizonte})")
                resultados.append({"horizon_days": horizonte, "date": data_final, "status": "insufficient_price_data"})
                estados.append("insufficient_price_data")
                continue
            retorno_ativo, retorno_bench = _retorno(final, preco_base), _retorno(bench_final, bench_base)
            anormal = round(retorno_ativo - retorno_bench, CASAS)
            resultados.append({"horizon_days": horizonte, "date": data_final, "status": "complete",
                               "asset_price": final, "benchmark_price": bench_final,
                               "asset_return": retorno_ativo, "benchmark_return": retorno_bench,
                               "abnormal_return": anormal, "direction_result": resultado_direcional(direcao, anormal)})
            estados.append("complete")
        ativos.append({"ticker": ticker, "base": {"date": data_base, "price": preco_base,
                                                   "benchmark_price": bench_base},
                       "status": _status(estados[-len(horizontes):]), "results": resultados})

    status = _status(estados)
    primario = plano["horizonte_primario_dias"]
    primario_por_ativo = [
        {"ticker": ativo["ticker"], **{k: r.get(k) for k in ("horizon_days", "date", "status", "abnormal_return",
                                                               "direction_result")}}
        for ativo in ativos for r in ativo["results"] if r["horizon_days"] == primario
    ]
    politica = {"base_rule": plano["regra_base"], "price_type": plano["tipo_preco"], "benchmark": plano["benchmark"],
                "horizon_unit": plano.get("unidade_horizonte", "pregoes"), "calendar": f"pregões de {precos.benchmark}"}
    evaluation_id = "eval_" + sha256_json({"decision_id": decisao["decision_id"], "price_data_version": precos.versao,
                                           "policy": politica, "evaluator_version": EVALUATOR_VERSION})[:24]
    return {
        "schema_version": EVALUATION_SCHEMA_VERSION,
        "evaluation_id": evaluation_id,
        "decision_id": decisao["decision_id"],
        "status": status,
        "evaluated_at": agora.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "price_policy": politica,
        "assets": ativos,
        "primary_result": primario_por_ativo[0] if len(primario_por_ativo) == 1 else None,
        "primary_results": primario_por_ativo,
        "data_quality": {"complete": status == "complete", "warnings": list(dict.fromkeys(avisos))},
        "provenance": {"price_data_version": precos.versao, "price_source": precos.fonte,
                       "calendar_last_date": calendario[-1] if calendario else None,
                       "evaluator_version": EVALUATOR_VERSION,
                       "decision_analysis_sha256": decisao["provenance"]["analysis_sha256"]},
    }


def _status(estados: list[str]) -> str:
    """complete: tudo avaliado; partial: parte avaliada e o resto pendente; pending: nada maduro ainda;
    insufficient_price_data: algum horizonte maduro ficou sem preço."""
    if not estados:
        return "insufficient_price_data"
    if "insufficient_price_data" in estados:
        return "insufficient_price_data"
    if all(e == "complete" for e in estados):
        return "complete"
    if all(e == "pending" for e in estados):
        return "pending"
    return "partial"


def avaliar_e_gravar(decisao: dict, precos: BasePrecos, registro: Registro) -> dict:
    """Avalia e persiste (append-only); a mesma decisão com a mesma versão de preços devolve o registro gravado."""
    avaliacao = avaliar(decisao, precos)
    return registro.gravar("avaliacao", avaliacao["evaluation_id"], avaliacao)[0]
