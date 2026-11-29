"""T02: avalia a decisão congelada com os preços posteriores (docs/fluxo-decisao/T02).

Duas medidas por horizonte, sempre com o mesmo ponto de chegada (`D+N`: fechamento ajustado do N-ésimo pregão
posterior a `data_corte`):

- **evento** (`abnormal_return`, `direction_result`): parte do fechamento ajustado do último pregão anterior a
  `data_corte` (`t0`). Mede se o modelo entendeu o efeito da notícia, incluindo a reação do próprio dia.
- **operável** (`operable`): parte da abertura ajustada do primeiro pregão posterior a `data_corte` (`D+1`), o
  primeiro momento em que dá para operar sabendo da notícia, já que o IPE não informa a hora de entrega. Mede se
  ainda havia o que ganhar depois que a notícia ficou pública. Em D+1, é o retorno do próprio pregão.

A decisão congelada nunca é alterada; o resultado é reproduzível a partir de `decision_id` e da versão dos preços.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import EVALUATION_SCHEMA_VERSION
from .precos import BasePrecos, n_esimo_pregao_apos, pregao_anterior
from .registro import Registro, sha256_json

EVALUATOR_VERSION = "1.1"          # 1.1: medida operável (entrada na abertura de D+1)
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
    dia_operavel = n_esimo_pregao_apos(calendario, data_corte, 1)
    if not precos.aberturas:
        avisos.append("aberturas não carregadas: medida operável indisponível")
    bench_abertura = precos.abertura(precos.benchmark, dia_operavel) if dia_operavel else None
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
        abertura = precos.abertura(ticker, dia_operavel) if dia_operavel else None
        if dia_operavel and precos.aberturas and (abertura is None or bench_abertura is None):
            avisos.append(f"{ticker} sem abertura em {dia_operavel}: medida operável indisponível")
        for horizonte in horizontes:
            data_final = n_esimo_pregao_apos(calendario, data_corte, horizonte)
            if data_final is None:
                resultados.append({"horizon_days": horizonte, "date": None, "status": "pending",
                                   "operable": {"status": "pending"}})
                estados.append("pending")
                continue
            final, bench_final = precos.preco(ticker, data_final), precos.preco(precos.benchmark, data_final)
            if final is None or bench_final is None:
                avisos.append(f"{ticker} sem preço em {data_final} (D+{horizonte})")
                resultados.append({"horizon_days": horizonte, "date": data_final, "status": "insufficient_price_data",
                                   "operable": {"status": "insufficient_price_data"}})
                estados.append("insufficient_price_data")
                continue
            retorno_ativo, retorno_bench = _retorno(final, preco_base), _retorno(bench_final, bench_base)
            anormal = round(retorno_ativo - retorno_bench, CASAS)
            resultados.append({"horizon_days": horizonte, "date": data_final, "status": "complete",
                               "asset_price": final, "benchmark_price": bench_final,
                               "asset_return": retorno_ativo, "benchmark_return": retorno_bench,
                               "abnormal_return": anormal, "direction_result": resultado_direcional(direcao, anormal),
                               "operable": _operavel(direcao, dia_operavel, abertura, bench_abertura, final, bench_final)})
            estados.append("complete")
        ativos.append({"ticker": ticker, "base": {"date": data_base, "price": preco_base,
                                                   "benchmark_price": bench_base},
                       "operable_entry": {"date": dia_operavel, "price": abertura, "benchmark_price": bench_abertura},
                       "status": _status(estados[-len(horizontes):]), "results": resultados})

    status = _status(estados)
    primario = plano["horizonte_primario_dias"]
    primario_por_ativo = [
        {"ticker": ativo["ticker"], **{k: r.get(k) for k in ("horizon_days", "date", "status", "abnormal_return",
                                                               "direction_result")},
         "operable_abnormal_return": r.get("operable", {}).get("abnormal_return"),
         "operable_direction_result": r.get("operable", {}).get("direction_result")}
        for ativo in ativos for r in ativo["results"] if r["horizon_days"] == primario
    ]
    politica = {"base_rule": plano["regra_base"], "operable_entry_rule": "next_trading_day_open",
                "price_type": plano["tipo_preco"], "benchmark": plano["benchmark"],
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


def _operavel(direcao: str, dia: str | None, abertura: float | None, bench_abertura: float | None,
              final: float, bench_final: float) -> dict:
    """Retorno da abertura de D+1 até o fechamento de D+N, do ativo e do benchmark."""
    if dia is None or abertura is None or bench_abertura is None:
        return {"status": "insufficient_price_data", "entry_date": dia}
    retorno_ativo, retorno_bench = _retorno(final, abertura), _retorno(bench_final, bench_abertura)
    anormal = round(retorno_ativo - retorno_bench, CASAS)
    return {"status": "complete", "entry_date": dia, "asset_return": retorno_ativo, "benchmark_return": retorno_bench,
            "abnormal_return": anormal, "direction_result": resultado_direcional(direcao, anormal)}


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
