"""Primeira versão do agente de análise financeira."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from agents.evidence import JsonLlm, prompt_hash


GROUPS = {
    "transferencia_controle_contrato": "societario_governanca",
    "mudanca_controle": "societario_governanca",
    "acordo_acionistas": "societario_governanca",
    "ingresso_saida_socio": "societario_governanca",
    "reorganizacao_societaria": "societario_governanca",
    "transformacao_ou_dissolucao": "societario_governanca",
    "mudanca_composicao_patrimonio": "financeiro",
    "mudanca_criterios_contabeis": "financeiro",
    "renegociacao_dividas": "financeiro",
    "resultado_ou_proventos": "financeiro",
    "modificacao_projecoes": "financeiro",
    "projeto_aprovacao_alteracao_atraso": "operacional",
    "paralisacao_ou_retomada_operacao": "operacional",
    "tecnologia_ou_recursos": "operacional",
    "celebracao_ou_extincao_contrato": "operacional",
    "recuperacao_judicial_falencia_litigio": "juridico_regulatorio",
    "outro": "outro",
}
DIRECTIONS = {"negativo", "positivo", "misto", "indeterminado"}
CONFIDENCE = {"baixa", "media", "alta"}
SEVERITY = {"baixa", "media", "alta"}
METHODS = {"parametrico", "historico", "sugerido_ia"}


def clean_refs(value: object, allowed: set[str]) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(str(item) for item in value if str(item) in allowed))


@dataclass
class FinancialAnalysisAgent:
    llm: JsonLlm
    taxonomy_path: Path

    def run(self, evidence_bundle: dict, candidate_assets: list[dict]) -> dict:
        started = time.monotonic()
        if evidence_bundle.get("status") != "ok":
            return self._not_ok(evidence_bundle, "evidencia_insuficiente", evidence_bundle.get("motivo_status") or "evidências insuficientes")
        facts = [row for row in evidence_bundle.get("evidencias", []) if "fato_evento" in row.get("papeis", [])]
        if not facts:
            return self._not_ok(evidence_bundle, "evento_nao_reconhecido", "nenhuma evidência com papel fato_evento")

        system = (
            "Você é o agente de análise financeira do RiskLens CVM. Use somente as evidências recebidas. "
            "Não invente ticker, número, data ou impacto. Não recomende compra ou venda. "
            "Responda somente com JSON válido."
        )
        user = json.dumps({
            "tarefa": {
                "direcoes": sorted(DIRECTIONS),
                "severidades": sorted(SEVERITY),
                "confiancas": sorted(CONFIDENCE),
                "metodos": sorted(METHODS),
                "regra": "Cada conclusão deve citar segmento_id. Sem impacto_declarado, use direcao indeterminado.",
                "formato": {
                    "evento": {"resumo": "", "evidencias": []},
                    "ativos_afetados": [{"ticker": "", "mecanismo": ""}],
                    "direcao": "indeterminado",
                    "mecanismo": "",
                    "severidade_sugerida": "baixa",
                    "severidade_base": {"fonte": "contextual", "racional": "", "razao": None, "evidencias": []},
                    "confianca": "media",
                    "incerteza": [],
                    "horizonte_dias_sugerido": 5,
                    "metodo_sugerido": "historico",
                    "afirmacoes": [{"texto": "", "evidencias": []}],
                },
            },
            "ativos_candidatos": candidate_assets,
            "evidencias": evidence_bundle["evidencias"],
            "lacunas": evidence_bundle.get("lacunas", []),
            "avisos": evidence_bundle.get("avisos", []),
        }, ensure_ascii=False)
        raw = self.llm.complete_json(system, user, max_tokens=1200)

        evidence_ids = {row["segmento_id"] for row in evidence_bundle["evidencias"]}
        fact_ids = [row["segmento_id"] for row in facts]
        impact_exists = any("impacto_declarado" in row.get("papeis", []) for row in evidence_bundle["evidencias"])
        candidate_tickers = {str(row["ticker"]) for row in candidate_assets}
        event_codes = evidence_bundle.get("evento_classe", {}).get("codigos") or ["outro"]
        primary_group = GROUPS.get(event_codes[0], "outro")
        secondary_groups = list(dict.fromkeys(
            group for code in event_codes[1:]
            if (group := GROUPS.get(code, "outro")) != primary_group
        ))

        raw_event = raw.get("evento") if isinstance(raw.get("evento"), dict) else {}
        event_refs = clean_refs(raw_event.get("evidencias"), evidence_ids) or fact_ids
        event_summary = str(raw_event.get("resumo", "")).strip() or facts[0]["trecho"]
        assets = []
        for item in raw.get("ativos_afetados", []):
            if not isinstance(item, dict) or str(item.get("ticker")) not in candidate_tickers:
                continue
            assets.append({"ticker": str(item["ticker"]), "mecanismo": str(item.get("mecanismo", ""))[:500]})
        if not assets:
            assets = [{"ticker": row["ticker"], "mecanismo": "evento associado ao emissor do ativo candidato"} for row in candidate_assets]

        direction = raw.get("direcao") if raw.get("direcao") in DIRECTIONS else "indeterminado"
        if not impact_exists:
            direction = "indeterminado"
        severity = raw.get("severidade_sugerida") if raw.get("severidade_sugerida") in SEVERITY else None
        confidence = raw.get("confianca") if raw.get("confianca") in CONFIDENCE else "baixa"
        method = raw.get("metodo_sugerido") if raw.get("metodo_sugerido") in METHODS else "historico"
        try:
            horizon = max(1, min(3650, int(raw.get("horizonte_dias_sugerido", 5))))
        except (TypeError, ValueError):
            horizon = 5

        raw_base = raw.get("severidade_base") if isinstance(raw.get("severidade_base"), dict) else {}
        severity_refs = clean_refs(raw_base.get("evidencias"), evidence_ids) or event_refs
        severity_reason = str(raw_base.get("racional", "")).strip()
        if not severity_reason:
            severity_reason = "Sem quantificação suficiente para calibrar a severidade." if "sem_quantificacao" in evidence_bundle.get("lacunas", []) else "Leitura contextual das evidências citadas."
        claims = []
        for claim in raw.get("afirmacoes", []):
            if not isinstance(claim, dict):
                continue
            refs = clean_refs(claim.get("evidencias"), evidence_ids)
            text = str(claim.get("texto", "")).strip()
            if text and refs:
                claims.append({"texto": text[:600], "evidencias": refs})
        if not claims:
            claims = [
                {"texto": row["trecho"][:600], "evidencias": [row["segmento_id"]]}
                for row in evidence_bundle["evidencias"][:3]
            ]

        mechanism = str(raw.get("mecanismo", "")).strip()
        if not mechanism:
            mechanism = f"Evento associado aos ativos candidatos; impactos dependem das evidências [{event_refs[0]}]."
        uncertainty = [str(item)[:500] for item in raw.get("incerteza", []) if str(item).strip()][:10]
        if not uncertainty:
            uncertainty = [
                row["trecho"][:500]
                for row in evidence_bundle["evidencias"]
                if "condicao_ou_incerteza" in row.get("papeis", [])
            ][:10]

        duration = int((time.monotonic() - started) * 1000)
        document = evidence_bundle["documento"]
        return {
            "schema_version": "0.1",
            "status": "ok",
            "motivo_status": None,
            "data_corte": evidence_bundle["data_corte"],
            "agente": {"modelo": self.llm.model, "prompt_hash": prompt_hash(system, user), "duracao_ms": {"llm": duration, "verificacao": 0}},
            "documento_ref": {"protocolo": document["protocolo"], "versao": document["versao"], "sha256": document["sha256"]},
            "evento": {
                "classe": event_codes,
                "classe_fonte": "evidencias_llm",
                "classe_taxonomia": evidence_bundle["evento_classe"]["taxonomia"],
                "grupo_severidade": primary_group,
                "grupos_secundarios": secondary_groups,
                "resumo": event_summary[:800],
                "evidencias": event_refs,
            },
            "ativos_afetados": assets,
            "direcao": direction,
            "mecanismo": mechanism[:1000],
            "severidade_sugerida": severity,
            "severidade_base": {
                "fonte": "contextual",
                "racional": severity_reason[:1000],
                "razao": None,
                "evidencias": severity_refs,
            },
            "confianca": confidence,
            "incerteza": uncertainty,
            "horizonte_dias_sugerido": horizon,
            "metodo_sugerido": method,
            "afirmacoes": claims,
            "limites": list(evidence_bundle.get("lacunas", [])),
            "avisos_herdados": list(evidence_bundle.get("avisos", [])),
        }

    def _not_ok(self, bundle: dict, status: str, reason: str) -> dict:
        document = bundle.get("documento", {})
        return {
            "schema_version": "0.1", "status": status, "motivo_status": reason,
            "data_corte": bundle.get("data_corte"),
            "agente": {"modelo": self.llm.model, "prompt_hash": None, "duracao_ms": {"llm": 0, "verificacao": 0}},
            "documento_ref": {key: document.get(key) for key in ("protocolo", "versao", "sha256")},
            "evento": {"classe": None, "classe_fonte": "ausente", "classe_taxonomia": None, "grupo_severidade": None, "grupos_secundarios": [], "resumo": "", "evidencias": []},
            "ativos_afetados": [], "direcao": "indeterminado", "mecanismo": "",
            "severidade_sugerida": None, "severidade_base": None, "confianca": "baixa",
            "incerteza": [], "horizonte_dias_sugerido": 5, "metodo_sugerido": "historico",
            "afirmacoes": [], "limites": list(bundle.get("lacunas", [])), "avisos_herdados": list(bundle.get("avisos", [])),
        }
