"""Analisador por LLM do agente de análise financeira.

O contrato, as regras de código e a validação são os do pacote `analise/` (analise-financeira.md e
poc/contratos/analise_financeira.schema.json). Este módulo só preenche os campos que o contrato atribui à
inferência de LLM (seção 8): resumo, direção, mecanismo, severidade e seu racional, confiança, incerteza e
afirmações. Ele entra em `analise.pipeline.gerar_analise(..., analisador=...)` no lugar da heurística de teste.

Garantias, aplicadas por código sobre a resposta do modelo:
- só ids de evidências recebidas são citados; afirmação sem id válido é descartada;
- sem evidência `impacto_declarado`, a direção é `indeterminado` (seção 4.3);
- nunca `confianca = alta` com aviso herdado sobre evidência citada (seção 4.6);
- campo ausente ou inválido na resposta cai no valor da heurística (`analise/heuristica.py`).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field

from analise import contrato as contrato_analise
from analise import heuristica
from analise.pipeline import gerar_analise
from evidencias import SCHEMA_VERSION as EVIDENCE_SCHEMA_VERSION
from evidencias import contrato as contrato_evidencias
from evidencias.llm import ClienteLLM, LLMErro


DIRECTIONS = ("negativo", "positivo", "misto", "indeterminado")
SEVERITY = ("baixa", "media", "alta")
CONFIDENCE = ("baixa", "media", "alta")
VALUE_FIELDS = ("texto", "tipo", "numero", "moeda", "qualificador", "numero_max", "explicito")
DATE_FIELDS = ("texto", "iso", "posterior_ao_corte")
# Teto de cada campo na resposta: com decodificação guiada, o servidor obriga o modelo a fechar o JSON antes de
# max_tokens. Sem esses tetos, modelos pequenos repetem itens até estourar e a análise vira falha.
LIMITS = {"resumo": 600, "mecanismo": 600, "racional": 600, "incerteza": 300, "afirmacao": 400,
          "itens_incerteza": 5, "itens_afirmacoes": 6}

SYSTEM_PROMPT = (
    "Você é o agente de análise financeira do RiskLens CVM. Use somente as evidências recebidas e cite-as "
    "pelo id (ev1, ev2…). Leia a informação na descricao de cada evidência. Não invente número, data ou "
    "impacto, não calcule choque em % ou R$ e não recomende compra ou venda. Responda somente com um objeto "
    "JSON válido."
)
RULES = [
    "resumo: 1 a 2 frases que parafraseiam as evidências fato_evento, sem opinião.",
    "direcao vem de evidências impacto_declarado; sem elas, use indeterminado. Mitigação não inverte a direção.",
    "severidade_sugerida é um rótulo contextual (escopo, reversibilidade e mitigação, natureza do evento, "
    "impacto no núcleo do negócio, valores citados). Não é null só por falta de quantificacao.",
    "Valores com explicito=false são leitura de tabela: trate a unidade com cautela.",
    "Evidência com aviso texto_parcial: confie na descricao, não na ordem das células.",
    "confianca cai com condicao_ou_incerteza não resolvida, avisos herdados ou poucas evidências; nunca alta "
    "com aviso sobre evidência citada.",
    "incerteza: condições citadas pelas evidências condicao_ou_incerteza.",
    "afirmacoes: frases factuais curtas, cada uma com 1 ou mais ids de evidência.",
    "Não resolva contradições numéricas do emissor: isso é do verificador.",
]


def prompt_hash() -> str:
    """Hash das partes ESTÁTICAS do prompt (instruções, regras, limites e formato da resposta), como no agente de
    evidências: identifica a versão do prompt, não o documento. Muda se qualquer uma dessas partes mudar."""
    estatico = {"sistema": SYSTEM_PROMPT, "regras": RULES, "limites": LIMITS, "schema": response_schema(["evN"])}
    return hashlib.sha256(json.dumps(estatico, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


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


def response_schema(evidence_ids: list[str]) -> dict:
    """JSON Schema da resposta, montado por chamada (ids como enum). Aplicado pelo servidor com
    `response_format: json_schema`; o código valida tudo de novo depois."""
    refs = {"type": "array", "items": {"type": "string", "enum": evidence_ids},
            "minItems": 1, "maxItems": len(evidence_ids), "uniqueItems": True}

    def obj(properties: dict) -> dict:
        return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}

    def text(limit: int) -> dict:
        return {"type": "string", "minLength": 1, "maxLength": limit}

    return obj({
        "resumo": text(LIMITS["resumo"]),
        "resumo_evidencias": refs,
        "direcao": {"type": "string", "enum": list(DIRECTIONS)},
        "mecanismo": text(LIMITS["mecanismo"]),
        "severidade_sugerida": {"type": "string", "enum": list(SEVERITY)},
        "severidade_racional": text(LIMITS["racional"]),
        "severidade_evidencias": refs,
        "confianca": {"type": "string", "enum": list(CONFIDENCE)},
        "incerteza": {"type": "array", "items": text(LIMITS["incerteza"]), "maxItems": LIMITS["itens_incerteza"]},
        "afirmacoes": {"type": "array", "items": obj({"texto": text(LIMITS["afirmacao"]), "evidencias": refs}),
                       "minItems": 1, "maxItems": LIMITS["itens_afirmacoes"]},
    })


def evidence_for_prompt(row: dict, warnings: list[dict]) -> dict:
    """Descrição, papéis e números/datas confirmados por código. Os trechos literais ficam fora do prompt."""
    item = {
        "id": row["id"],
        "papeis": row["papeis"],
        "descricao": row["descricao"],
        "valores": [{key: value[key] for key in VALUE_FIELDS if key in value} for value in row.get("valores", [])],
        "datas": [{key: date[key] for key in DATE_FIELDS if key in date} for date in row.get("datas", [])],
    }
    own = [warning["codigo"] for warning in warnings if warning.get("evidencia") == row["id"]]
    if own:
        item["avisos"] = list(dict.fromkeys(own))
    return item


@dataclass
class LlmAnalyzer:
    """`analisador` de `analise.pipeline.gerar_analise`, com a assinatura `(evidencias, grupo, avisos) -> dict`.

    `contexto` leva o que a assinatura não traz: documento, data de corte, evento_classe, lacunas e ativos.
    Depois da chamada, `prompt_hash` fica disponível para o bloco `agente` da saída.
    """

    llm: ClienteLLM
    contexto: dict = field(default_factory=dict)
    prompt_hash: str | None = None

    @property
    def modelo(self) -> str:
        return getattr(self.llm, "modelo", "desconhecido")

    def __call__(self, evidencias: list[dict], grupo_severidade: str, avisos: list[dict]) -> dict:
        base = heuristica.analisar(evidencias, grupo_severidade, avisos)
        user = json.dumps({
            "regras": RULES,
            "documento": self.contexto.get("documento"),
            "data_corte": self.contexto.get("data_corte"),
            "evento_classe": self.contexto.get("evento_classe"),
            "grupo_severidade": grupo_severidade,
            "ativos_candidatos": self.contexto.get("ativos_candidatos", []),
            "lacunas": self.contexto.get("lacunas", []),
            "evidencias": [evidence_for_prompt(row, avisos) for row in evidencias],
        }, ensure_ascii=False)
        self.prompt_hash = prompt_hash()
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]
        ids = [row["id"] for row in evidencias]
        raw = parse_json_object(self.llm.completar(messages, response_schema(ids)))
        return merge_with_rules(raw, base, evidencias, avisos)


def merge_with_rules(raw: dict, base: dict, evidencias: list[dict], avisos: list[dict]) -> dict:
    """Aceita da resposta do LLM só o que é válido e aplica as regras do contrato; o resto vem de `base`."""
    allowed = {row["id"] for row in evidencias}

    def text(key: str) -> str | None:
        value = raw.get(key)
        return value.strip() if isinstance(value, str) and value.strip() else None

    def choice(key: str, options: tuple[str, ...]) -> str | None:
        return raw.get(key) if raw.get(key) in options else None

    claims = []
    for claim in raw.get("afirmacoes", []) if isinstance(raw.get("afirmacoes"), list) else []:
        if not isinstance(claim, dict):
            continue
        refs = clean_refs(claim.get("evidencias"), allowed)
        if isinstance(claim.get("texto"), str) and claim["texto"].strip() and refs:
            claims.append({"texto": claim["texto"].strip()[:600], "evidencias": refs})

    uncertainty = raw.get("incerteza")
    if isinstance(uncertainty, list):
        uncertainty = [item.strip()[:500] for item in uncertainty if isinstance(item, str) and item.strip()]
    else:
        uncertainty = None

    result = {
        "resumo": (text("resumo") or base["resumo"])[:800],
        "resumo_evidencias": clean_refs(raw.get("resumo_evidencias"), allowed) or base["resumo_evidencias"],
        "direcao": choice("direcao", DIRECTIONS) or base["direcao"],
        "mecanismo": (text("mecanismo") or base["mecanismo"])[:1000],
        "severidade_sugerida": choice("severidade_sugerida", SEVERITY) or base["severidade_sugerida"],
        "severidade_racional": (text("severidade_racional") or base["severidade_racional"])[:1000],
        "severidade_evidencias": clean_refs(raw.get("severidade_evidencias"), allowed) or base["severidade_evidencias"],
        "confianca": choice("confianca", CONFIDENCE) or base["confianca"],
        "incerteza": uncertainty[:10] if uncertainty else base["incerteza"],
        "afirmacoes": claims or base["afirmacoes"],
    }

    if not any("impacto_declarado" in row["papeis"] for row in evidencias):
        result["direcao"] = "indeterminado"
    cited = set(result["resumo_evidencias"]) | set(result["severidade_evidencias"])
    cited |= {ref for claim in result["afirmacoes"] for ref in claim["evidencias"]}
    if result["confianca"] == "alta" and any(aviso.get("evidencia") in cited for aviso in avisos):
        result["confianca"] = "media"
    return result


def analisar_evidencias(evidence_bundle: dict, tickers: list[str], llm: ClienteLLM) -> tuple[dict, list[str]]:
    """Etapa de análise da cadeia: saída v2.x do agente de evidências -> saída do contrato `analise/` (v0.2).

    Devolve `(saida, erros_de_contrato)`. Entrada fora do contrato de evidências e falha do LLM viram
    `status = falha` pelo próprio `gerar_analise`, para que a saída continue válida no contrato da análise.
    """
    started = time.monotonic()
    analyzer = LlmAnalyzer(llm, contexto={
        "documento": {key: (evidence_bundle.get("documento") or {}).get(key)
                      for key in ("companhia", "categoria", "assunto_declarado", "data_entrega")},
        "data_corte": evidence_bundle.get("data_corte"),
        "evento_classe": evidence_bundle.get("evento_classe"),
        "lacunas": evidence_bundle.get("lacunas", []),
        "ativos_candidatos": tickers,
    })

    def failure(reason: str) -> dict:
        return gerar_analise({**evidence_bundle, "status": "falha", "motivo_status": reason}, tickers)

    input_errors = entrada_fora_do_contrato(evidence_bundle)
    if input_errors:
        output = failure(f"evidências fora do contrato v{EVIDENCE_SCHEMA_VERSION}: " + "; ".join(input_errors[:5]))
    else:
        try:
            output = gerar_analise(evidence_bundle, tickers, analisador=analyzer)
        except LLMErro as error:
            output = failure(f"análise por LLM falhou: {error}")
    output["agente"] = {
        "modelo": analyzer.modelo,
        "prompt_hash": analyzer.prompt_hash,
        "duracao_ms": {"llm": int((time.monotonic() - started) * 1000), "verificacao": 0},
    }
    return output, contrato_analise.validar(output, evidence_bundle)


def entrada_fora_do_contrato(evidence_bundle: dict) -> list[str]:
    version = evidence_bundle.get("schema_version")
    if version != EVIDENCE_SCHEMA_VERSION:
        return [f"schema_version {version!r}; esperado {EVIDENCE_SCHEMA_VERSION!r}"]
    return contrato_evidencias.erros_schema(evidence_bundle) or contrato_evidencias.erros_semanticos(evidence_bundle)
