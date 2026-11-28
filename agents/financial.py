"""Agente de análise financeira: lê a saída do agente de evidências (contrato v2.0) e formula a hipótese.

Entrada: o JSON de `evidencias/` (poc/contratos/evidencias.md) e os `ativos_candidatos` da camada de dados.
A análise cita as evidências só pelo `id` (`ev1`…), lê a informação na `descricao` e não recebe o texto
integral do documento. Números, datas, citações e joins continuam com o código: o LLM só interpreta.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass

from evidencias import SCHEMA_VERSION as EVIDENCE_SCHEMA_VERSION
from evidencias import contrato as evidence_contract
from evidencias.llm import ClienteLLM, LLMErro


SCHEMA_VERSION = "0.2"

GROUPS = {
    "transferencia_controle_contrato": "societario_governanca",
    "mudanca_controle": "societario_governanca",
    "acordo_acionistas": "societario_governanca",
    "ingresso_saida_socio": "societario_governanca",
    "reorganizacao_societaria": "societario_governanca",
    "transformacao_ou_dissolucao": "societario_governanca",
    "plano_opcao_acoes": "societario_governanca",
    "alteracao_direitos_valores": "societario_governanca",
    "desdobramento_grupamento_bonificacao": "societario_governanca",
    "mudanca_composicao_patrimonio": "financeiro",
    "mudanca_criterios_contabeis": "financeiro",
    "renegociacao_dividas": "financeiro",
    "resultado_ou_proventos": "financeiro",
    "modificacao_projecoes": "financeiro",
    "recompra_ou_alienacao_acoes_proprias": "financeiro",
    "projeto_aprovacao_alteracao_atraso": "operacional",
    "paralisacao_ou_retomada_operacao": "operacional",
    "tecnologia_ou_recursos": "operacional",
    "celebracao_ou_extincao_contrato": "operacional",
    "recuperacao_judicial_falencia_litigio": "juridico_regulatorio",
    "autorizacao_negociacao_valores": "juridico_regulatorio",
    "cancelamento_registro": "juridico_regulatorio",
    "outro": "outro",
}
DIRECTIONS = {"negativo", "positivo", "misto", "indeterminado"}
CONFIDENCE = {"baixa", "media", "alta"}
SEVERITY = {"baixa", "media", "alta"}
METHODS = {"parametrico", "historico", "sugerido_ia"}
NO_MAGNITUDE_GAPS = {"sem_quantificacao", "sem_valor_financeiro"}
VALUE_FIELDS = ("texto", "tipo", "numero", "moeda", "qualificador", "numero_max", "explicito")
DATE_FIELDS = ("texto", "iso", "posterior_ao_corte")

SYSTEM_PROMPT = (
    "Você é o agente de análise financeira do RiskLens CVM. Use somente as evidências recebidas e cite-as "
    "pelo id (ev1, ev2…). Leia a informação na descricao de cada evidência. Não invente ticker, número, data "
    "ou impacto. Não recomende compra ou venda. Responda somente com um objeto JSON válido."
)


def prompt_hash(system: str, user: str) -> str:
    return hashlib.sha256(f"{system}\n{user}".encode("utf-8")).hexdigest()


def parse_json_object(text: str) -> dict:
    """Primeiro objeto JSON da resposta, tolerando cercas de Markdown e texto ao redor."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[-1]
        cleaned = cleaned.rsplit("```", 1)[0].strip()
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise LLMErro("o modelo não devolveu um objeto JSON válido")


def clean_refs(value: object, allowed: set[str]) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(str(item) for item in value if str(item) in allowed))


def evidence_for_prompt(row: dict, warnings: list[dict]) -> dict:
    """O que a análise lê de cada evidência: a descrição, os papéis e os números/datas confirmados por código.

    Os trechos literais ficam fora do prompt: são prova para o verificador e para o gestor, não leitura (seção 8).
    """
    item = {
        "id": row["id"],
        "papeis": row["papeis"],
        "descricao": row["descricao"],
        "valores": [
            {key: value[key] for key in VALUE_FIELDS if key in value}
            for value in row.get("valores", [])
        ],
        "datas": [{key: date[key] for key in DATE_FIELDS if key in date} for date in row.get("datas", [])],
    }
    own = [warning["codigo"] for warning in warnings if warning.get("evidencia") == row["id"]]
    if own:
        item["avisos"] = list(dict.fromkeys(own))
    return item


def response_schema(evidence_ids: list[str], tickers: list[str]) -> dict:
    """JSON Schema da resposta, montado por chamada: ids e tickers só podem ser os recebidos.

    Vai ao endpoint quando a config usa `response_format: json_schema` (decodificação guiada); o código
    continua validando tudo depois, porque nem todo servidor aplica o schema.
    """
    refs = {"type": "array", "items": {"type": "string", "enum": evidence_ids}}

    def obj(properties: dict) -> dict:
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    ticker = {"type": "string", "enum": tickers} if tickers else {"type": "string"}
    return obj({
        "evento": obj({"resumo": {"type": "string"}, "evidencias": refs}),
        "ativos_afetados": {"type": "array", "items": obj({"ticker": ticker, "mecanismo": {"type": "string"}})},
        "direcao": {"type": "string", "enum": sorted(DIRECTIONS)},
        "mecanismo": {"type": "string"},
        "severidade_sugerida": {"type": "string", "enum": sorted(SEVERITY)},
        "severidade_base": obj({"racional": {"type": "string"}, "evidencias": refs}),
        "confianca": {"type": "string", "enum": sorted(CONFIDENCE)},
        "incerteza": {"type": "array", "items": {"type": "string"}},
        "horizonte_dias_sugerido": {"type": "integer"},
        "metodo_sugerido": {"type": "string", "enum": sorted(METHODS)},
        "afirmacoes": {"type": "array", "items": obj({"texto": {"type": "string"}, "evidencias": refs})},
    })


@dataclass
class FinancialAnalysisAgent:
    llm: ClienteLLM

    @property
    def model(self) -> str:
        return getattr(self.llm, "modelo", "desconhecido")

    def run(self, evidence_bundle: dict, candidate_assets: list[dict]) -> dict:
        started = time.monotonic()
        version = evidence_bundle.get("schema_version")
        if version != EVIDENCE_SCHEMA_VERSION:
            return self._not_ok(evidence_bundle, "falha", f"evidências no contrato {version!r}; esperado {EVIDENCE_SCHEMA_VERSION!r}")
        schema_errors = evidence_contract.erros_schema(evidence_bundle)
        if not schema_errors:
            schema_errors = evidence_contract.erros_semanticos(evidence_bundle)
        if schema_errors:
            return self._not_ok(evidence_bundle, "falha", "evidências fora do contrato v2.0: " + "; ".join(schema_errors[:5]))
        if evidence_bundle["status"] != "ok":
            return self._not_ok(evidence_bundle, "evidencia_insuficiente", evidence_bundle.get("motivo_status") or "evidências insuficientes")

        evidences = evidence_bundle["evidencias"]
        warnings = evidence_bundle.get("avisos", [])
        gaps = evidence_bundle.get("lacunas", [])
        facts = [row for row in evidences if "fato_evento" in row["papeis"]]
        if not facts:
            return self._not_ok(evidence_bundle, "evento_nao_reconhecido", "nenhuma evidência com papel fato_evento")

        user = json.dumps({
            "tarefa": {
                "direcoes": sorted(DIRECTIONS),
                "severidades": sorted(SEVERITY),
                "confiancas": sorted(CONFIDENCE),
                "metodos": sorted(METHODS),
                "regras": [
                    "Cada conclusão cita ids de evidências (ev1, ev2…).",
                    "Sem evidência com papel impacto_declarado, use direcao indeterminado.",
                    "Com sem_quantificacao ou sem_valor_financeiro em lacunas, não infira magnitude.",
                    "Valores com explicito=false são leitura de tabela: trate a unidade como incerta.",
                    "Evidência com aviso texto_parcial: confie na descricao, não na ordem das células.",
                ],
                "formato": {
                    "evento": {"resumo": "", "evidencias": []},
                    "ativos_afetados": [{"ticker": "", "mecanismo": ""}],
                    "direcao": "indeterminado",
                    "mecanismo": "",
                    "severidade_sugerida": "baixa",
                    "severidade_base": {"racional": "", "evidencias": []},
                    "confianca": "media",
                    "incerteza": [],
                    "horizonte_dias_sugerido": 5,
                    "metodo_sugerido": "historico",
                    "afirmacoes": [{"texto": "", "evidencias": []}],
                },
            },
            "documento": {key: evidence_bundle["documento"].get(key) for key in ("companhia", "categoria", "assunto_declarado", "data_entrega")},
            "data_corte": evidence_bundle["data_corte"],
            "evento_classe": evidence_bundle["evento_classe"],
            "ativos_candidatos": candidate_assets,
            "evidencias": [evidence_for_prompt(row, warnings) for row in evidences],
            "lacunas": gaps,
        }, ensure_ascii=False)
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]
        try:
            schema = response_schema([row["id"] for row in evidences], [str(row["ticker"]) for row in candidate_assets])
            raw = parse_json_object(self.llm.completar(messages, schema))
        except LLMErro as error:
            return self._not_ok(evidence_bundle, "falha", str(error))

        by_id = {row["id"]: row for row in evidences}
        evidence_ids = set(by_id)
        fact_ids = [row["id"] for row in facts]
        impact_exists = any("impacto_declarado" in row["papeis"] for row in evidences)
        candidate_tickers = {str(row["ticker"]) for row in candidate_assets}
        event_codes = evidence_bundle["evento_classe"]["codigos"]
        primary_group = GROUPS.get(event_codes[0], "outro")
        secondary_groups = list(dict.fromkeys(
            group for code in event_codes[1:]
            if (group := GROUPS.get(code, "outro")) != primary_group
        ))

        raw_event = raw.get("evento") if isinstance(raw.get("evento"), dict) else {}
        event_refs = clean_refs(raw_event.get("evidencias"), evidence_ids) or fact_ids
        event_summary = str(raw_event.get("resumo", "")).strip() or facts[0]["descricao"]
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
        if NO_MAGNITUDE_GAPS & set(gaps):
            note = "Sem quantificação nas evidências: a magnitude vem das faixas do motor, não da análise."
            severity_reason = f"{severity_reason} {note}".strip() if severity_reason else note
        elif not severity_reason:
            severity_reason = "Leitura contextual das evidências citadas."

        claims = []
        for claim in raw.get("afirmacoes", []):
            if not isinstance(claim, dict):
                continue
            refs = clean_refs(claim.get("evidencias"), evidence_ids)
            text = str(claim.get("texto", "")).strip()
            if text and refs:
                claims.append({"texto": text[:600], "evidencias": refs})
        if not claims:
            claims = [{"texto": row["descricao"][:600], "evidencias": [row["id"]]} for row in evidences[:3]]

        mechanism = str(raw.get("mecanismo", "")).strip()
        if not mechanism:
            mechanism = f"Evento associado aos ativos candidatos; impactos dependem das evidências [{event_refs[0]}]."
        uncertainty = [str(item)[:500] for item in raw.get("incerteza", []) if str(item).strip()][:10]
        if not uncertainty:
            uncertainty = [row["descricao"][:500] for row in evidences if "condicao_ou_incerteza" in row["papeis"]][:10]

        cited = set(event_refs) | set(severity_refs) | {ref for claim in claims for ref in claim["evidencias"]}
        duration = int((time.monotonic() - started) * 1000)
        return {
            "schema_version": SCHEMA_VERSION,
            "status": "ok",
            "motivo_status": None,
            "evidencia_insuficiente": False,
            "data_corte": evidence_bundle["data_corte"],
            "agente": {
                "modelo": self.model,
                "prompt_hash": prompt_hash(SYSTEM_PROMPT, user),
                "duracao_ms": {"llm": duration, "verificacao": 0},
            },
            "evidencias_ref": self._evidence_ref(evidence_bundle),
            "documento_ref": self._document_ref(evidence_bundle),
            "evento": {
                "classe": event_codes,
                "classe_fonte": "agente_evidencias",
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
            "citacoes": [
                {"evidencia": ref, "segmentos": by_id[ref]["segmentos"]}
                for ref in sorted(cited, key=lambda ref: int(ref[2:]))
            ],
            "limites": list(gaps),
            "avisos_herdados": list(warnings),
        }

    @staticmethod
    def _document_ref(bundle: dict) -> dict:
        document = bundle.get("documento", {})
        return {key: document.get(key) for key in ("protocolo", "versao", "sha256")}

    @staticmethod
    def _evidence_ref(bundle: dict) -> dict:
        agent = bundle.get("agente") or {}
        return {"schema_version": bundle.get("schema_version"), "modelo": agent.get("modelo"), "prompt_hash": agent.get("prompt_hash")}

    def _not_ok(self, bundle: dict, status: str, reason: str) -> dict:
        return {
            "schema_version": SCHEMA_VERSION, "status": status, "motivo_status": reason,
            "evidencia_insuficiente": status == "evidencia_insuficiente",
            "data_corte": bundle.get("data_corte"),
            "agente": {"modelo": self.model, "prompt_hash": None, "duracao_ms": {"llm": 0, "verificacao": 0}},
            "evidencias_ref": self._evidence_ref(bundle),
            "documento_ref": self._document_ref(bundle),
            "evento": {"classe": None, "classe_fonte": "ausente", "classe_taxonomia": None, "grupo_severidade": None, "grupos_secundarios": [], "resumo": "", "evidencias": []},
            "ativos_afetados": [], "direcao": "indeterminado", "mecanismo": "",
            "severidade_sugerida": None, "severidade_base": None, "confianca": "baixa",
            "incerteza": [], "horizonte_dias_sugerido": 5, "metodo_sugerido": "historico",
            "afirmacoes": [], "citacoes": [], "limites": list(bundle.get("lacunas", [])), "avisos_herdados": list(bundle.get("avisos", [])),
        }
