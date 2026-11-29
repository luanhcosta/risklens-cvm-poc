"""T04: avaliação anual agregada do modelo (docs/fluxo-decisao/T04).

Lê só o registro append-only (validações, decisões e avaliações): não roda agentes, não lê preços, não usa LLM,
GPU nem rede. Uma observação é `decision_id + ticker + horizonte`; o ano é o de `data_corte`. Cada combinação de
modelo, prompt, taxonomia, schemas e política/versão de preços vira um relatório separado.

Atribuição do funil: saídas que não viraram decisão (inválidas ou não acionáveis) não têm taxonomia nem preços;
elas entram no funil de todo relatório com o mesmo modelo, prompt e schema da análise.

Duas medidas por horizonte (ver T02): **evento** (desde o fechamento anterior a `data_corte`) e **operável** (desde
a abertura do primeiro pregão posterior). A comparação pareada mostra quanto do acerto já estava no preço quando
seria possível operar.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from . import MODEL_EVALUATION_SCHEMA_VERSION
from .avaliador import resultado_direcional
from .registro import Registro, json_canonico, sha256_json

REPORT_VERSION = "1.1"             # 1.1: medida operável ao lado da medida do evento
Z_95 = 1.959963984540054
CORTES = ("classe", "grupo_severidade", "confianca", "severidade", "ticker", "mes")


@dataclass(frozen=True)
class ConfigRelatorio:
    ano: int
    horizontes: tuple[int, ...] = (1, 5, 20, 60)
    benchmark: str = "^BVSP"
    min_sample_size: int = 20
    seed: int = 42
    anos_calibracao: tuple[int, ...] = ()            # vazio = ano anterior
    esperados: tuple[str, ...] = field(default=())   # protocolos esperados no período (para contar ausências)

    @property
    def calibracao(self) -> tuple[int, ...]:
        return self.anos_calibracao or (self.ano - 1,)

    def __post_init__(self):
        if self.ano in self.calibracao:
            raise ValueError("o período de calibração dos baselines não pode incluir o ano avaliado")


# ------------------------------------------------------------------------------------------ estatística
def wilson(acertos: int, n: int) -> dict:
    if n == 0:
        return {"low": None, "high": None}
    p = acertos / n
    centro = (p + Z_95 ** 2 / (2 * n)) / (1 + Z_95 ** 2 / n)
    margem = Z_95 * math.sqrt(p * (1 - p) / n + Z_95 ** 2 / (4 * n * n)) / (1 + Z_95 ** 2 / n)
    return {"low": round(max(0.0, centro - margem), 6), "high": round(min(1.0, centro + margem), 6)}


def percentil(valores: list[float], q: float) -> float | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    posicao = (len(ordenados) - 1) * q
    baixo, alto = math.floor(posicao), math.ceil(posicao)
    return round(ordenados[baixo] + (ordenados[alto] - ordenados[baixo]) * (posicao - baixo), 6)


def _media(valores: list[float]) -> float | None:
    return round(statistics.fmean(valores), 6) if valores else None


def _taxa(acertos: int, n: int) -> float | None:
    return round(acertos / n, 6) if n else None


def _sinal(retorno: float) -> str:
    return "positive" if retorno > 0 else "negative" if retorno < 0 else "zero"


def _f1(tp: int, fp: int, fn: int) -> dict:
    precisao = _taxa(tp, tp + fp)
    recall = _taxa(tp, tp + fn)
    f1 = round(2 * precisao * recall / (precisao + recall), 6) if precisao and recall else None
    return {"precision": precisao, "recall": recall, "f1": f1, "support": tp + fn}


# ------------------------------------------------------------------------------------------- observações
def _chave_documento(registro_validacao: dict) -> tuple:
    ref = registro_validacao.get("documento_ref") or {}
    return ref.get("protocolo"), ref.get("versao"), registro_validacao.get("data_corte")


def _parte_modelo(prov: dict) -> tuple:
    return prov.get("modelo"), prov.get("prompt_hash"), prov.get("analysis_schema_version")


def _observacoes(decisao: dict, avaliacao: dict | None, horizontes: tuple[int, ...]) -> list[dict]:
    resultados = {}
    if avaliacao is not None:
        for ativo in avaliacao["assets"]:
            for r in ativo["results"]:
                resultados[(ativo["ticker"], r["horizon_days"])] = r
            if not ativo["results"]:
                for h in horizontes:
                    resultados[(ativo["ticker"], h)] = {"status": ativo["status"]}
    obs = []
    for ticker in decisao["ativos"]:
        for h in horizontes:
            r = resultados.get((ticker, h), {"status": "not_evaluated"})
            obs.append({
                "decision_id": decisao["decision_id"], "evaluation_id": avaliacao and avaliacao["evaluation_id"],
                "ticker": ticker, "horizon_days": h, "status": r["status"],
                "direcao": decisao["decision"]["direcao"], "abnormal_return": r.get("abnormal_return"),
                "direction_result": r.get("direction_result"),
                # avaliações anteriores à medida operável (avaliador 1.0) não a têm
                "op_status": (r.get("operable") or {}).get("status", "not_available" if r["status"] == "complete"
                                                                       else r["status"]),
                "op_abnormal_return": (r.get("operable") or {}).get("abnormal_return"),
                "op_direction_result": (r.get("operable") or {}).get("direction_result"),
                "classe": decisao["evento"]["classe"][0], "grupo_severidade": decisao["evento"]["grupo_severidade"],
                "confianca": decisao["decision"]["confianca"], "severidade": decisao["decision"]["severidade"],
                "mes": decisao["data_corte"][:7],
            })
    return obs


def operaveis(obs: list[dict]) -> list[dict]:
    """As mesmas observações vistas pela medida operável (status, retorno anormal e resultado operáveis)."""
    return [{**o, "status": o["op_status"], "abnormal_return": o["op_abnormal_return"],
             "direction_result": o["op_direction_result"]} for o in obs]


def _pontuada(o: dict, prefixo: str = "") -> bool:
    return o[f"{prefixo}status"] == "complete" and o[f"{prefixo}direction_result"] in ("correct", "incorrect")


def _comparacao_pareada(obs: list[dict], h: int) -> dict:
    """Só as observações pontuadas nas duas medidas: a diferença de acerto não mistura amostras diferentes."""
    pares = [o for o in obs if o["horizon_days"] == h and _pontuada(o) and _pontuada(o, "op_")]
    evento = sum(o["direction_result"] == "correct" for o in pares)
    operavel = sum(o["op_direction_result"] == "correct" for o in pares)
    taxa_e, taxa_o = _taxa(evento, len(pares)), _taxa(operavel, len(pares))
    return {"n": len(pares), "event_hit_rate": taxa_e, "operable_hit_rate": taxa_o,
            "difference": round(taxa_e - taxa_o, 6) if pares else None,
            "event_correct_operable_incorrect": sum(o["direction_result"] == "correct"
                                                    and o["op_direction_result"] == "incorrect" for o in pares),
            "event_incorrect_operable_correct": sum(o["direction_result"] == "incorrect"
                                                    and o["op_direction_result"] == "correct" for o in pares)}


def _metricas_completas(obs: list[dict], h: int) -> dict:
    """Métricas da medida do evento (nível de cima, como antes) com o bloco `operable` e a comparação pareada."""
    m = _metricas_horizonte(obs, h)
    operavel = _metricas_horizonte(operaveis(obs), h)
    operavel["unavailable"] = sum(o["horizon_days"] == h and o["op_status"] == "not_available" for o in obs)
    m["operable"] = {k: v for k, v in operavel.items() if k not in ("horizon_days", "observations")}
    m["event_vs_operable"] = _comparacao_pareada(obs, h)
    return m


def _metricas_horizonte(obs: list[dict], h: int) -> dict:
    do_h = [o for o in obs if o["horizon_days"] == h]
    completas = [o for o in do_h if o["status"] == "complete"]
    pontuadas = [o for o in completas if o["direction_result"] in ("correct", "incorrect")]
    acertos = sum(o["direction_result"] == "correct" for o in pontuadas)
    matriz = Counter(f"predicted_{o['direcao']}_actual_{_sinal(o['abnormal_return'])}" for o in pontuadas)
    chaves = [f"predicted_{p}_actual_{a}" for p in ("positivo", "negativo") for a in ("positive", "negative", "zero")]
    tp_p = sum(o["direcao"] == "positivo" and o["abnormal_return"] > 0 for o in pontuadas)
    fp_p = sum(o["direcao"] == "positivo" and o["abnormal_return"] <= 0 for o in pontuadas)
    fn_p = sum(o["direcao"] == "negativo" and o["abnormal_return"] > 0 for o in pontuadas)
    tp_n = sum(o["direcao"] == "negativo" and o["abnormal_return"] < 0 for o in pontuadas)
    fp_n = sum(o["direcao"] == "negativo" and o["abnormal_return"] >= 0 for o in pontuadas)
    fn_n = sum(o["direcao"] == "positivo" and o["abnormal_return"] < 0 for o in pontuadas)
    anormais = [o["abnormal_return"] for o in completas]
    assinados = [o["abnormal_return"] if o["direcao"] == "positivo" else -o["abnormal_return"] for o in pontuadas]
    return {
        "horizon_days": h,
        "observations": len(do_h),
        "complete": len(completas),
        "sample_size": len(pontuadas),
        "correct": acertos,
        "incorrect": len(pontuadas) - acertos,
        "not_applicable": sum(o["direction_result"] == "not_applicable" for o in completas),
        "pending": sum(o["status"] in ("pending", "not_evaluated") for o in do_h),
        "insufficient_price_data": sum(o["status"] == "insufficient_price_data" for o in do_h),
        "hit_rate": _taxa(acertos, len(pontuadas)),
        "hit_rate_ci95": wilson(acertos, len(pontuadas)),
        "confusion_matrix": {k: matriz.get(k, 0) for k in chaves},
        "by_class": {"positivo": _f1(tp_p, fp_p, fn_p), "negativo": _f1(tp_n, fp_n, fn_n)},
        "abnormal_return": {"n": len(anormais), "mean": _media(anormais),
                            "median": round(statistics.median(anormais), 6) if anormais else None,
                            "min": min(anormais, default=None), "max": max(anormais, default=None),
                            "p25": percentil(anormais, 0.25), "p75": percentil(anormais, 0.75)},
        "signed_abnormal_return": {"n": len(assinados), "mean": _media(assinados),
                                   "median": round(statistics.median(assinados), 6) if assinados else None},
    }


def _cortes(obs: list[dict], config: ConfigRelatorio) -> list[dict]:
    saida = []
    for corte in CORTES:
        grupos = defaultdict(list)
        for o in obs:
            grupos[o[corte]].append(o)
        for valor in sorted(grupos, key=lambda v: str(v)):
            for h in config.horizontes:
                m = _metricas_horizonte(grupos[valor], h)
                op = _metricas_horizonte(operaveis(grupos[valor]), h)
                saida.append({"slice": corte, "value": valor, "horizon_days": h, "sample_size": m["sample_size"],
                              "correct": m["correct"], "incorrect": m["incorrect"], "hit_rate": m["hit_rate"],
                              "hit_rate_ci95": m["hit_rate_ci95"],
                              "signed_abnormal_return_mean": m["signed_abnormal_return"]["mean"],
                              "operable_sample_size": op["sample_size"], "operable_hit_rate": op["hit_rate"],
                              "operable_signed_abnormal_return_mean": op["signed_abnormal_return"]["mean"],
                              "sample_too_small": m["sample_size"] < config.min_sample_size})
    return saida


# --------------------------------------------------------------------------------------------- baselines
def _observacoes_calibracao(registro: Registro, config: ConfigRelatorio) -> list[dict]:
    """Retornos anormais observados nos anos de calibração (qualquer modelo: o baseline só olha o preço),
    um por documento, ticker e horizonte. Nunca inclui o ano avaliado."""
    anos = {str(a) for a in config.calibracao}
    decisoes = {d["decision_id"]: d for d in registro.listar("decisao") if d["data_corte"][:4] in anos}
    vistos, obs = set(), []
    for avaliacao in sorted(registro.listar("avaliacao"), key=lambda a: a["evaluation_id"]):
        decisao = decisoes.get(avaliacao["decision_id"])
        if decisao is None or avaliacao["price_policy"]["benchmark"] != config.benchmark:
            continue
        for ativo in avaliacao["assets"]:
            for r in ativo["results"]:
                chave = (decisao["decision_key"]["protocolo"], decisao["data_corte"], ativo["ticker"], r["horizon_days"])
                if r["status"] == "complete" and chave not in vistos:
                    vistos.add(chave)
                    operavel = r.get("operable") or {}
                    obs.append({"horizon_days": r["horizon_days"], "abnormal_return": r["abnormal_return"],
                                "op_status": operavel.get("status", "not_available"),
                                "op_abnormal_return": operavel.get("abnormal_return")})
    return obs


def _pontuar(previsoes: list[tuple[str, float]]) -> dict:
    resultados = [resultado_direcional(p, r) for p, r in previsoes]
    acertos = resultados.count("correct")
    return {"sample_size": len(resultados), "correct": acertos, "incorrect": len(resultados) - acertos,
            "hit_rate": _taxa(acertos, len(resultados)), "hit_rate_ci95": wilson(acertos, len(resultados))}


def _baselines_das_duas_medidas(obs: list[dict], calibracao: list[dict], config: ConfigRelatorio) -> list[dict]:
    """Baselines pontuados e calibrados em cada medida (a direção majoritária da medida operável vem dos retornos
    operáveis da calibração)."""
    cal_operavel = [{"horizon_days": c["horizon_days"], "abnormal_return": c["op_abnormal_return"]}
                    for c in calibracao if c["op_status"] == "complete"]
    return ([{**b, "measure": "event"} for b in _baselines(obs, calibracao, config)]
            + [{**b, "measure": "operable"} for b in _baselines(operaveis(obs), cal_operavel, config)])


def _baselines(obs: list[dict], calibracao: list[dict], config: ConfigRelatorio) -> list[dict]:
    saida = []
    for h in config.horizontes:
        completas = [o for o in obs if o["horizon_days"] == h and o["status"] == "complete"]
        do_modelo = [o for o in completas if o["direction_result"] in ("correct", "incorrect")]
        sinais = Counter(_sinal(c["abnormal_return"]) for c in calibracao if c["horizon_days"] == h)
        n_cal = sinais["positive"] + sinais["negative"]
        majoritaria = None if n_cal == 0 else "positivo" if sinais["positive"] >= sinais["negative"] else "negativo"
        taxa_pos = sinais["positive"] / n_cal if n_cal else None

        def sorteio(o: dict) -> str:
            gerador = random.Random(f"{config.seed}|{o['decision_id']}|{o['ticker']}|{h}")
            return "positivo" if gerador.random() < taxa_pos else "negativo"

        regras = {"always_positive": lambda o: "positivo"}
        if majoritaria:
            regras["majority_direction"] = lambda o: majoritaria
            regras["stratified_random"] = sorteio
        for nome in ("majority_direction", "always_positive", "stratified_random"):
            if nome not in regras:
                saida.append({"baseline": nome, "horizon_days": h, "status": "unavailable",
                              "reason": f"sem observações de calibração em {list(config.calibracao)}"})
                continue
            prever = regras[nome]
            saida.append({
                "baseline": nome, "horizon_days": h, "status": "ok",
                "calibration": {"years": list(config.calibracao), "observations": n_cal, "majority": majoritaria,
                                "positive_rate": round(taxa_pos, 6) if taxa_pos is not None else None},
                "on_all_complete": _pontuar([(prever(o), o["abnormal_return"]) for o in completas]),
                "on_model_scored": _pontuar([(prever(o), o["abnormal_return"]) for o in do_modelo]),
            })
    return saida


# ------------------------------------------------------------------------------------------------ relatório
def _politica_de_precos(politica: dict) -> dict:
    """A política que define os preços usados (regra da base, tipo de preço, benchmark, calendário). Regras de
    medidas acrescentadas por versões novas do avaliador não separam relatórios: a avaliação mais nova substitui a
    anterior da mesma decisão com os mesmos preços."""
    return {k: v for k, v in politica.items() if k != "operable_entry_rule"}


def _mais_nova(a: dict, b: dict) -> bool:
    versao = lambda x: tuple(int(p) for p in x["provenance"].get("evaluator_version", "1.0").split("."))
    return (versao(a), a["evaluated_at"]) > (versao(b), b["evaluated_at"])


def _selecionar(registro: Registro, config: ConfigRelatorio) -> dict:
    """Agrupa as saídas do ano pela parte de modelo da chave; dentro dela, uma saída por documento (a mais
    recente) e, para cada decisão, uma avaliação por versão de preços (a mais recente)."""
    ano = str(config.ano)
    por_documento: dict[tuple, dict] = {}
    for v in registro.listar("validacao"):
        if (v.get("data_corte") or "")[:4] != ano:
            continue
        chave = (_parte_modelo(v["provenance"]), _chave_documento(v))
        if chave not in por_documento or v["validated_at"] > por_documento[chave]["validated_at"]:
            por_documento[chave] = v
    avaliacoes = defaultdict(dict)
    for a in registro.listar("avaliacao"):
        versao = (json_canonico(_politica_de_precos(a["price_policy"])), a["provenance"]["price_data_version"])
        atual = avaliacoes[a["decision_id"]].get(versao)
        if atual is None or _mais_nova(a, atual):
            avaliacoes[a["decision_id"]][versao] = a
    grupos = defaultdict(lambda: {"saidas": [], "decisoes": []})
    for (parte, _), v in sorted(por_documento.items(), key=lambda item: item[1]["report_id"]):
        grupos[parte]["saidas"].append(v)
        if v["status"] == "valid":
            decisao = registro.ler("decisao", v["decision_id"])
            if decisao is not None:
                grupos[parte]["decisoes"].append((decisao, avaliacoes.get(decisao["decision_id"], {})))
    return grupos


def gerar(registro: Registro, config: ConfigRelatorio, agora: datetime | None = None) -> list[dict]:
    """Um ModelEvaluationReport por chave de versão. Função pura sobre o registro."""
    inicio = time.monotonic()
    agora = agora or datetime.now(timezone.utc)
    calibracao = _observacoes_calibracao(registro, config)
    relatorios = []
    for parte, grupo in sorted(_selecionar(registro, config).items(), key=lambda item: json_canonico(item[0])):
        precos = {versao for _, avs in grupo["decisoes"] for versao in avs} or {(None, None)}
        taxonomias = {(d["evento"]["taxonomia"], d["schema_version"]) for d, _ in grupo["decisoes"]} or {(None, None)}
        for taxonomia, schema_decisao in sorted(taxonomias, key=str):
            for politica, versao_precos in sorted(precos, key=str):
                relatorios.append(_relatorio(parte, taxonomia, schema_decisao, politica, versao_precos, grupo,
                                             calibracao, config, agora, inicio))
    return relatorios


def _relatorio(parte, taxonomia, schema_decisao, politica, versao_precos, grupo, calibracao, config, agora, inicio):
    modelo, prompt_hash, schema_analise = parte
    decisoes = [(d, avs.get((politica, versao_precos))) for d, avs in grupo["decisoes"]
                if (d["evento"]["taxonomia"], d["schema_version"]) == (taxonomia, schema_decisao)]
    obs, vistos, duplicadas = [], set(), 0
    for decisao, avaliacao in decisoes:
        for o in _observacoes(decisao, avaliacao, config.horizontes):
            chave = (o["decision_id"], o["ticker"], o["horizon_days"])
            if chave in vistos:
                duplicadas += 1
                continue
            vistos.add(chave)
            obs.append(o)

    saidas = grupo["saidas"]
    estados = Counter(v["status"] for v in saidas)
    direcionais = sum(d["decision"]["avaliavel_direcionalmente"] for d, _ in decisoes)
    estados_aval = Counter(a["status"] if a else "not_evaluated" for _, a in decisoes)
    maduras = [o for o in obs if o["status"] in ("complete", "insufficient_price_data")]
    completas = [o for o in obs if o["status"] == "complete"]
    pontuadas = [o for o in completas if o["direction_result"] in ("correct", "incorrect")]
    protocolos = {(v.get("documento_ref") or {}).get("protocolo") for v in saidas}
    ausentes = sorted(set(config.esperados) - protocolos)
    funil = {
        "expected_outputs": len(config.esperados) or None,
        "missing_outputs": len(ausentes) if config.esperados else None,
        "inference_outputs": len(saidas),
        "valid_analyses": estados["valid"],
        "invalid_analyses": estados["invalid"],
        "not_actionable": estados["not_actionable"],
        "frozen_decisions": len(decisoes),
        "directional_decisions": direcionais,
        "abstentions": len(decisoes) - direcionais,
        "evaluations": {k: estados_aval.get(k, 0) for k in ("complete", "partial", "pending",
                                                              "insufficient_price_data", "not_evaluated")},
        "observations": len(obs),
        "mature_observations": len(maduras),
        "complete_price_observations": len(completas),
        "scored_observations": len(pontuadas),
        "operable_scored_observations": sum(_pontuada(o, "op_") for o in obs),
        "operable_unavailable_observations": sum(o["op_status"] == "not_available" for o in obs),
    }
    reconciliacao = {
        "outputs_fecham": estados["valid"] + estados["invalid"] + estados["not_actionable"] == len(saidas),
        "esperados_fecham": (len(saidas) + len(ausentes) >= len(config.esperados)) if config.esperados else None,
        "observacoes_fecham": len(obs) == sum(len(d["ativos"]) for d, _ in decisoes) * len(config.horizontes),
    }
    cobertura = {
        "freezing": _taxa(len(decisoes), len(saidas)),
        "directional": _taxa(direcionais, len(decisoes)),
        "prices": _taxa(len(completas), len(maduras)),
        "final": _taxa(len(pontuadas), len(maduras)),
        "final_operable": _taxa(sum(_pontuada(o, "op_") for o in obs), len(maduras)),
    }
    decisoes_usadas = sorted((d for d, _ in decisoes), key=lambda d: d["decision_id"])
    avaliacoes_usadas = sorted((a for _, a in decisoes if a), key=lambda a: a["evaluation_id"])
    proveniencia = {
        "validation_reports_sha256": sha256_json(sorted(v["report_id"] for v in saidas)),
        "frozen_decisions_sha256": sha256_json([{k: v for k, v in d.items() if k != "frozen_at"} for d in decisoes_usadas]),
        "evaluation_records_sha256": sha256_json([{k: v for k, v in a.items() if k != "evaluated_at"}
                                                  for a in avaliacoes_usadas]),
        "price_data_sha256": versao_precos,
        "calibration_observations": len(calibracao),
    }
    versao_modelo = {"modelo": modelo, "prompt_hash": prompt_hash, "taxonomia": taxonomia,
                     "analysis_schema_version": schema_analise, "decision_schema_version": schema_decisao,
                     "price_policy": json.loads(politica) if politica else None,
                     "price_data_version": versao_precos, "benchmark": config.benchmark}
    config_dict = {**asdict(config), "anos_calibracao": list(config.calibracao)}
    report_id = "model_eval_" + sha256_json({"model_version": versao_modelo, "config": config_dict,
                                              "provenance": proveniencia, "report_version": REPORT_VERSION})[:24]
    pendentes = funil["evaluations"]["pending"] + funil["evaluations"]["partial"] + funil["evaluations"]["not_evaluated"]
    return {
        "schema_version": MODEL_EVALUATION_SCHEMA_VERSION,
        "report_id": report_id,
        "status": "complete" if pendentes == 0 else "partial",
        "generated_at": agora.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "period": {"start": f"{config.ano}-01-01", "end": f"{config.ano}-12-31", "timezone": "America/Sao_Paulo",
                   "basis": "FrozenDecision.data_corte"},
        "model_version": versao_modelo,
        "evaluation_policy": {"horizons_days": list(config.horizontes), "horizon_unit": "pregoes",
                              "benchmark": config.benchmark, "price_type": "adjusted_close",
                              "min_sample_size": config.min_sample_size, "seed": config.seed,
                              "calibration_years": list(config.calibracao)},
        "funnel": funil,
        "coverage": cobertura,
        "reconciliation": reconciliacao,
        "horizons": [_metricas_completas(obs, h) for h in config.horizontes],
        "slices": _cortes(obs, config),
        "baselines": _baselines_das_duas_medidas(obs, calibracao, config),
        "data_quality": {"duplicate_observations": duplicadas, "missing_outputs": len(ausentes),
                         "missing_protocols": ausentes,
                         "insufficient_price_data": sum(o["status"] == "insufficient_price_data" for o in obs),
                         "warnings": _avisos(funil, cobertura, config)},
        "observations_index": [{k: o[k] for k in ("decision_id", "evaluation_id", "ticker", "horizon_days", "status",
                                                    "direction_result", "op_status", "op_direction_result")}
                               for o in obs],
        "provenance": proveniencia,
        "interpretation": "Mede a coincidência entre a direção prevista e o sinal do retorno anormal; não demonstra "
                          "que o evento causou o movimento de preço. A medida do evento parte do fechamento anterior "
                          "à publicação; a operável, da abertura do pregão seguinte, o primeiro momento em que seria "
                          "possível operar. A diferença entre as duas é o quanto do acerto já estava no preço.",
        "runtime": {"duration_ms": int((time.monotonic() - inicio) * 1000), "gpu_used": False, "network_used": False},
    }


def _avisos(funil: dict, cobertura: dict, config: ConfigRelatorio) -> list[str]:
    avisos = []
    if funil["scored_observations"] < config.min_sample_size:
        avisos.append(f"apenas {funil['scored_observations']} observações pontuadas (< {config.min_sample_size}): "
                      "taxas de acerto não são conclusivas")
    if funil["frozen_decisions"] and cobertura["directional"] == 0:
        avisos.append("nenhuma decisão direcional: o modelo se absteve em todas as decisões congeladas")
    return avisos


def csv_resumo(relatorio: dict) -> str:
    saida = io.StringIO()
    w = csv.writer(saida)
    w.writerow(["report_id", "modelo", "horizon_days", "sample_size", "correct", "incorrect", "not_applicable",
                "hit_rate", "ci95_low", "ci95_high", "abnormal_mean", "signed_abnormal_mean", "coverage_final",
                "operable_sample_size", "operable_correct", "operable_incorrect", "operable_hit_rate",
                "operable_ci95_low", "operable_ci95_high", "operable_signed_abnormal_mean",
                "paired_n", "paired_event_hit_rate", "paired_operable_hit_rate", "paired_difference"])
    for h in relatorio["horizons"]:
        op, par = h["operable"], h["event_vs_operable"]
        w.writerow([relatorio["report_id"], relatorio["model_version"]["modelo"], h["horizon_days"], h["sample_size"],
                    h["correct"], h["incorrect"], h["not_applicable"], h["hit_rate"], h["hit_rate_ci95"]["low"],
                    h["hit_rate_ci95"]["high"], h["abnormal_return"]["mean"], h["signed_abnormal_return"]["mean"],
                    relatorio["coverage"]["final"], op["sample_size"], op["correct"], op["incorrect"], op["hit_rate"],
                    op["hit_rate_ci95"]["low"], op["hit_rate_ci95"]["high"], op["signed_abnormal_return"]["mean"],
                    par["n"], par["event_hit_rate"], par["operable_hit_rate"], par["difference"]])
    return saida.getvalue()


def gerar_e_gravar(registro: Registro, config: ConfigRelatorio) -> list[dict]:
    """Gera e persiste (append-only) o JSON e a tabela CSV de cada relatório."""
    gravados = []
    for relatorio in gerar(registro, config):
        relatorio, novo = registro.gravar("relatorio", relatorio["report_id"], relatorio)
        caminho_csv = registro.caminho("relatorio", relatorio["report_id"]).with_suffix(".csv")
        if novo or not caminho_csv.exists():
            caminho_csv.write_text(csv_resumo(relatorio), encoding="utf-8")
        gravados.append(relatorio)
    return gravados
