"""Primeira versão do agente de evidências."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


ROLES = {
    "fato_evento",
    "impacto_declarado",
    "quantificacao",
    "prazo",
    "mitigacao",
    "condicao_ou_incerteza",
}
MONTHS = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4,
    "maio": 5, "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
    "outubro": 10, "novembro": 11, "dezembro": 12,
}
DATE_RE = re.compile(
    r"\b(?P<day>\d{1,2})\s+de\s+(?P<month>" + "|".join(MONTHS) + r")\s+de\s+(?P<year>\d{4})\b",
    re.IGNORECASE,
)
MONEY_RE = re.compile(
    r"(?P<currency>R\$|US\$)\s*(?P<number>\d+(?:[.,]\d+)?)\s*(?P<scale>milh(?:ão|ões)|bilh(?:ão|ões)|mil)?",
    re.IGNORECASE,
)
PERCENT_RE = re.compile(r"(?P<number>\d+(?:[.,]\d+)?)\s*%")


class JsonLlm(Protocol):
    model: str

    def complete_json(self, system: str, user: str, max_tokens: int = 1200) -> dict: ...


def prompt_hash(system: str, user: str) -> str:
    return hashlib.sha256(f"{system}\n{user}".encode("utf-8")).hexdigest()


def split_sentences(text: str) -> list[dict]:
    normalized = " ".join(text.split())
    if not normalized:
        return []
    boundaries = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÀÂÃÉÊÍÓÔÕÚÇ0-9])")
    rows = []
    start = 0
    for number, match in enumerate(list(boundaries.finditer(normalized)) + [None], start=1):
        end = match.start() if match else len(normalized)
        trecho = normalized[start:end].strip()
        if trecho:
            char_start = normalized.find(trecho, start, end + 1)
            rows.append({
                "segmento_id": f"p1.s{number}",
                "trecho": trecho,
                "pagina": 1,
                "char_inicio": char_start,
                "char_fim": char_start + len(trecho),
            })
        start = match.end() if match else len(normalized)
    return rows


def extract_values(text: str) -> list[dict]:
    values = []
    for match in MONEY_RE.finditer(text):
        number = float(match.group("number").replace(".", "").replace(",", "."))
        scale = (match.group("scale") or "").lower()
        if scale.startswith("milh"):
            number *= 1_000_000
        elif scale.startswith("bilh"):
            number *= 1_000_000_000
        elif scale == "mil":
            number *= 1_000
        values.append({
            "texto": match.group(0),
            "tipo": "monetario",
            "numero": number,
            "moeda": "BRL" if match.group("currency") == "R$" else "USD",
            "qualificador": "exato",
            "numero_max": None,
        })
    for match in PERCENT_RE.finditer(text):
        values.append({
            "texto": match.group(0),
            "tipo": "percentual",
            "numero": float(match.group("number").replace(",", ".")),
            "moeda": None,
            "qualificador": "exato",
            "numero_max": None,
        })
    return values


def extract_dates(text: str, data_corte: str) -> list[dict]:
    dates = []
    for match in DATE_RE.finditer(text):
        month = MONTHS[match.group("month").lower()]
        iso = f"{int(match.group('year')):04d}-{month:02d}-{int(match.group('day')):02d}"
        dates.append({
            "texto": match.group(0),
            "iso": iso,
            "posterior_ao_corte": iso > data_corte,
        })
    return dates


def normalize_roles(text: str, roles: list[str]) -> list[str]:
    lowered = text.lower()
    normalized = list(dict.fromkeys(roles))
    has_deadline = bool(re.search(r"\b(até|prazo|durante|final de|em \d+ dias?|previst[oa])\b", lowered))
    has_uncertainty = bool(re.search(r"\b(eventua(?:l|is)|incerteza|poderá|pode vir|sujeit[oa])\b", lowered))
    has_mitigation = bool(re.search(r"\b(contingência|mitiga|contenção|controlad[oa]|finalizad[oa])\b", lowered))
    if not has_deadline and "prazo" in normalized:
        normalized.remove("prazo")
    if not has_uncertainty and "condicao_ou_incerteza" in normalized:
        normalized.remove("condicao_ou_incerteza")
    if not has_mitigation and "mitigacao" in normalized:
        normalized.remove("mitigacao")
    if has_uncertainty:
        normalized.append("condicao_ou_incerteza")
    if has_mitigation:
        normalized.append("mitigacao")
    if re.search(r"\b(não foram afetad|redução|prejuízo|impacto|interrupção|paralisação)\b", lowered):
        normalized.append("impacto_declarado")
    priority = {
        "condicao_ou_incerteza": 0,
        "quantificacao": 1,
        "prazo": 2,
        "mitigacao": 3,
        "impacto_declarado": 4,
        "fato_evento": 5,
    }
    return sorted(set(normalized), key=lambda role: priority[role])[:3]


@dataclass
class EvidenceAgent:
    llm: JsonLlm
    taxonomy_path: Path

    def run(self, request: dict) -> dict:
        started = time.monotonic()
        segments = split_sentences(request.get("texto", ""))
        document = request["documento"]
        data_corte = request["data_corte"]
        if not segments:
            return self._failure(document, data_corte, "texto_insuficiente", "texto vazio")

        taxonomy = json.loads(self.taxonomy_path.read_text(encoding="utf-8"))
        codes = [{"codigo": row["codigo"], "glosa": row["glosa"]} for row in taxonomy["classes"]]
        system = (
            "Você é o agente de evidências do RiskLens CVM. Rotule apenas trechos fornecidos. "
            "Não reescreva, não faça análise financeira e não invente informação. "
            "Responda somente com JSON válido."
        )
        user = json.dumps({
            "tarefa": {
                "papeis_permitidos": sorted(ROLES),
                "instrucao": "Para cada segmento relevante, retorne 1 a 3 papeis. Classifique o evento com 1 a 3 codigos; o primeiro é o principal.",
                "formato": {"evento_codigos": ["outro"], "rotulos": [{"segmento_id": "p1.s1", "papeis": ["fato_evento"]}]},
            },
            "taxonomia": codes,
            "segmentos": [{"segmento_id": row["segmento_id"], "trecho": row["trecho"]} for row in segments],
        }, ensure_ascii=False)
        raw = self.llm.complete_json(system, user, max_tokens=1000)

        by_id = {row["segmento_id"]: row for row in segments}
        evidences = []
        for label in raw.get("rotulos", []):
            segment_id = str(label.get("segmento_id", ""))
            if segment_id not in by_id:
                continue
            roles = [role for role in label.get("papeis", []) if role in ROLES][:3]
            roles = normalize_roles(by_id[segment_id]["trecho"], roles)
            if not roles:
                continue
            row = dict(by_id[segment_id])
            row.update({
                "papeis": roles,
                "valores": extract_values(row["trecho"]),
                "datas": extract_dates(row["trecho"], data_corte),
                "verificada_no_original": True,
            })
            evidences.append(row)

        if not any("fato_evento" in row["papeis"] for row in evidences):
            first = dict(segments[0])
            first.update({
                "papeis": ["fato_evento"],
                "valores": extract_values(first["trecho"]),
                "datas": extract_dates(first["trecho"], data_corte),
                "verificada_no_original": True,
            })
            evidences.insert(0, first)

        valid_codes = {row["codigo"] for row in taxonomy["classes"]}
        event_codes = [code for code in raw.get("evento_codigos", []) if code in valid_codes][:3] or ["outro"]
        roles_found = {role for row in evidences for role in row["papeis"]}
        values_found = [value for row in evidences for value in row["valores"]]
        gaps = []
        if not any(value["tipo"] == "monetario" for value in values_found):
            gaps.append("sem_valor_financeiro")
        if not values_found:
            gaps.append("sem_quantificacao")
        for role, gap in (
            ("prazo", "sem_prazo_ou_duracao"),
            ("impacto_declarado", "sem_impacto_declarado"),
            ("mitigacao", "sem_mitigacao"),
            ("condicao_ou_incerteza", "sem_condicao_ou_incerteza"),
        ):
            if role not in roles_found:
                gaps.append(gap)

        return {
            "schema_version": "1.0",
            "status": "ok",
            "motivo_status": None,
            "data_corte": data_corte,
            "modo": "completo",
            "agente": {
                "modelo": self.llm.model,
                "prompt_hash": prompt_hash(system, user),
                "extracao": "texto_pre_extraido",
                "ocr_aplicado": False,
                "duracao_ms": {"extracao": 0, "llm": int((time.monotonic() - started) * 1000), "verificacao": 0},
            },
            "documento": document,
            "evento_classe": {"taxonomia": f"{taxonomy['taxonomia']}/{taxonomy['versao']}", "codigos": event_codes},
            "evidencias": evidences,
            "lacunas": gaps,
            "avisos": [],
        }

    def _failure(self, document: dict, data_corte: str, status: str, reason: str) -> dict:
        return {
            "schema_version": "1.0", "status": status, "motivo_status": reason,
            "data_corte": data_corte, "modo": "completo",
            "agente": {"modelo": self.llm.model, "prompt_hash": None, "extracao": "texto_pre_extraido", "ocr_aplicado": False, "duracao_ms": None},
            "documento": document, "evidencias": [], "lacunas": [], "avisos": [],
        }
