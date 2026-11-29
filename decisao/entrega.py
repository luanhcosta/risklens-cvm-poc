"""T03: consolida evidências, análise, decisão congelada e avaliação histórica num registro auditável
(docs/fluxo-decisao/T03).

Só compõe o que já existe no registro: não recalcula retornos, não reinterpreta a decisão e não chama LLM. Separa
o que era conhecido na data de corte (`event`, `analysis`, `frozen_decision`) do que foi observado depois
(`historical_evaluation`).
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import FINAL_SCHEMA_VERSION
from .registro import Registro, sha256_json

DELIVERY_VERSION = "1.0"


class EntregaIncompleta(ValueError):
    """Falta um registro de origem ou um hash não confere."""


def avaliacao_mais_recente(registro: Registro, decision_id: str) -> dict | None:
    avaliacoes = [a for a in registro.listar("avaliacao") if a["decision_id"] == decision_id]
    return max(avaliacoes, key=lambda a: (a["evaluated_at"], a["evaluation_id"]), default=None)


def estado_final(decisao: dict, avaliacao: dict | None) -> str:
    """provisional: nenhum horizonte avaliado; partial: parte avaliada; complete: todos avaliados;
    not_evaluable: sem pontuação direcional (misto/indeterminado) ou sem preços suficientes."""
    if avaliacao is not None and avaliacao["status"] == "insufficient_price_data":
        return "not_evaluable"
    if not decisao["decision"]["avaliavel_direcionalmente"]:
        return "not_evaluable"
    if avaliacao is None or avaliacao["status"] == "pending":
        return "provisional"
    return "partial" if avaliacao["status"] == "partial" else "complete"


def _carregar_entrada(registro: Registro, tipo: str, sha: str) -> dict:
    entrada = registro.ler(tipo, sha)
    if entrada is None:
        raise EntregaIncompleta(f"{tipo} {sha} ausente no registro")
    if sha256_json(entrada) != sha:
        raise EntregaIncompleta(f"{tipo} {sha} não confere com o hash gravado")
    return entrada


def compor(registro: Registro, decision_id: str, evaluation_id: str | None = None,
           agora: datetime | None = None) -> dict:
    """FinalRecord da decisão. Usa a avaliação indicada ou a mais recente. Função pura sobre o registro."""
    agora = agora or datetime.now(timezone.utc)
    decisao = registro.ler("decisao", decision_id)
    if decisao is None:
        raise EntregaIncompleta(f"decisão {decision_id} não encontrada (só decisões congeladas têm entrega)")
    validacao = registro.ler("validacao", decisao["provenance"]["report_id"])
    if validacao is None:
        raise EntregaIncompleta(f"relatório de validação {decisao['provenance']['report_id']} ausente")
    analise = _carregar_entrada(registro, "analise", decisao["provenance"]["analysis_sha256"])
    evidencias = _carregar_entrada(registro, "evidencias", decisao["provenance"]["evidence_sha256"])
    if evaluation_id:
        avaliacao = registro.ler("avaliacao", evaluation_id)
        if avaliacao is None or avaliacao["decision_id"] != decision_id:
            raise EntregaIncompleta(f"avaliação {evaluation_id} não pertence a {decision_id}")
    else:
        avaliacao = avaliacao_mais_recente(registro, decision_id)

    por_id = {ev["id"]: ev for ev in evidencias["evidencias"]}
    citadas = [{"id": ref, "papeis": por_id[ref]["papeis"], "descricao": por_id[ref]["descricao"],
                "segmentos": por_id[ref]["segmentos"]} for ref in decisao["evidencias"]]
    status = estado_final(decisao, avaliacao)
    primario = decisao["decision"]["horizonte_primario_dias"]

    historico = None
    if avaliacao is not None:
        historico = {
            "evaluation_id": avaliacao["evaluation_id"],
            "status": avaliacao["status"],
            "evaluated_at": avaliacao["evaluated_at"],
            "price_policy": avaliacao["price_policy"],
            "primary_results": avaliacao["primary_results"],
            "complementary_results": [
                {"ticker": ativo["ticker"], "base": ativo["base"],
                 "results": [r for r in ativo["results"] if r["horizon_days"] != primario]}
                for ativo in avaliacao["assets"]
            ],
            "data_quality": avaliacao["data_quality"],
        }

    record_id = "risk_evt_" + sha256_json({"decision_id": decision_id,
                                           "evaluation_id": avaliacao["evaluation_id"] if avaliacao else None,
                                           "delivery_version": DELIVERY_VERSION})[:24]
    return {
        "schema_version": FINAL_SCHEMA_VERSION,
        "record_id": record_id,
        "status": status,
        "delivered_at": agora.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "known_at_event": {
            "data_corte": decisao["data_corte"],
            "event": {
                "documento_ref": decisao["documento_ref"],
                "documento": {k: evidencias["documento"].get(k) for k in ("companhia", "categoria",
                                                                          "assunto_declarado", "data_entrega")},
                "classe": decisao["evento"]["classe"],
                "taxonomia": decisao["evento"]["taxonomia"],
                "grupo_severidade": decisao["evento"]["grupo_severidade"],
                "resumo": analise["evento"]["resumo"],
                "evidencias": citadas,
            },
            "analysis": {
                "ativos_afetados": analise["ativos_afetados"],
                "direcao": analise["direcao"],
                "mecanismo": analise["mecanismo"],
                "severidade": analise["severidade_sugerida"],
                "severidade_racional": (analise.get("severidade_base") or {}).get("racional"),
                "confianca": analise["confianca"],
                "incerteza": analise["incerteza"],
                "afirmacoes": analise["afirmacoes"],
            },
            "frozen_decision": {
                "decision_id": decision_id,
                "decision_version": decisao["decision_version"],
                "supersedes": decisao["supersedes"],
                "frozen_at": decisao["frozen_at"],
                "horizonte_primario_dias": primario,
                "unidade_horizonte": decisao["evaluation_plan"].get("unidade_horizonte", "pregoes"),
                "avaliavel_direcionalmente": decisao["decision"]["avaliavel_direcionalmente"],
                "analysis_sha256": decisao["provenance"]["analysis_sha256"],
            },
        },
        "observed_after_event": {"historical_evaluation": historico},
        "limitations": {
            "limites": analise["limites"],
            "avisos_herdados": analise["avisos_herdados"],
            "avisos_validacao": validacao["avisos"],
            "avisos_precos": avaliacao["data_quality"]["warnings"] if avaliacao else [],
            "nota": "Retorno anormal observado não demonstra que o evento causou o movimento de preço.",
        },
        "traceability": {
            "evidence_schema": evidencias["schema_version"],
            "analysis_schema": analise["schema_version"],
            "decision_schema": decisao["schema_version"],
            "evaluation_schema": avaliacao["schema_version"] if avaliacao else None,
            "report_id": validacao["report_id"],
            "decision_id": decision_id,
            "evaluation_id": avaliacao["evaluation_id"] if avaliacao else None,
            "analysis_sha256": decisao["provenance"]["analysis_sha256"],
            "evidence_sha256": decisao["provenance"]["evidence_sha256"],
            "price_data_version": avaliacao["provenance"]["price_data_version"] if avaliacao else None,
            "modelo": decisao["provenance"]["modelo"],
            "prompt_hash": decisao["provenance"]["prompt_hash"],
            "delivery_version": DELIVERY_VERSION,
        },
    }


def entregar(registro: Registro, decision_id: str, evaluation_id: str | None = None) -> dict:
    """Compõe e persiste (append-only). Mesma decisão e mesma avaliação devolvem o registro já gravado."""
    final = compor(registro, decision_id, evaluation_id)
    return registro.gravar("entrega", final["record_id"], final)[0]
