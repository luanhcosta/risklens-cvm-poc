"""T01: valida a saída do agente de análise financeira e congela a decisão (docs/fluxo-decisao/T01).

Entrada: a análise (contrato `analise/`, v0.2), a saída do agente de evidências (contrato `evidencias/`), o
universo de ativos e o calendário de pregões. Saída: `ValidationReport` sempre e `FrozenDecision` só quando a
análise está ok e sem erro bloqueante. Nada aqui chama LLM: tudo é recalculado por código.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from analise import contrato as contrato_analise
from analise import regras
from evidencias import contrato as contrato_evidencias

from . import DECISION_SCHEMA_VERSION, VALIDATION_SCHEMA_VERSION
from .precos import BENCHMARK_PADRAO, dias_corridos_em_pregoes, horizonte_mais_proximo
from .registro import Registro, sha256_json

VALIDATOR_VERSION = "1.0"
RAIZ = Path(__file__).resolve().parents[1]
UNIVERSO_PADRAO = RAIZ / "data" / "raw" / "yahoo" / "active_securities.csv"
STATUS_NAO_ACIONAVEIS = {"evidencia_insuficiente", "evento_nao_reconhecido", "texto_insuficiente",
                         "formato_nao_suportado", "falha"}
DIRECOES_AVALIAVEIS = {"positivo", "negativo"}


@dataclass(frozen=True)
class Politica:
    horizontes_pregoes: tuple[int, ...] = (1, 5, 20, 60)
    benchmark: str = BENCHMARK_PADRAO
    tipo_preco: str = "adjusted_close"
    regra_base: str = "previous_trading_day_close"

    def plano(self, horizonte_primario: int) -> dict:
        return {"horizontes_dias": list(self.horizontes_pregoes), "unidade_horizonte": "pregoes",
                "horizonte_primario_dias": horizonte_primario, "benchmark": self.benchmark,
                "tipo_preco": self.tipo_preco, "regra_base": self.regra_base}


@dataclass
class Ocorrencias:
    erros: list[dict] = field(default_factory=list)
    avisos: list[dict] = field(default_factory=list)

    def erro(self, codigo: str, detalhe: str) -> None:
        self.erros.append({"codigo": codigo, "detalhe": detalhe})

    def aviso(self, codigo: str, detalhe: str) -> None:
        self.avisos.append({"codigo": codigo, "detalhe": detalhe})


def carregar_universo(caminho: Path = UNIVERSO_PADRAO) -> dict[str, tuple[str, str]]:
    """ticker -> (primeira data, última data) de negociação no universo de papéis ativos."""
    with Path(caminho).open(encoding="utf-8", newline="") as arquivo:
        return {linha["ticker_b3"].strip().upper(): (linha.get("first_date") or "", linha.get("last_date") or "")
                for linha in csv.DictReader(arquivo) if linha.get("ticker_b3")}


def analise_normalizada(analise: dict) -> dict:
    """A análise sem o que varia entre execuções idênticas (duração da chamada)."""
    normalizada = dict(analise)
    if isinstance(normalizada.get("agente"), dict):
        normalizada["agente"] = {k: v for k, v in normalizada["agente"].items() if k != "duracao_ms"}
    return normalizada


def _ids_citados(analise: dict) -> list[str]:
    evento = analise.get("evento") or {}
    base = analise.get("severidade_base") or {}
    ids = list(evento.get("evidencias", [])) + list(base.get("evidencias", []))
    ids += [ref for afirmacao in analise.get("afirmacoes", []) for ref in afirmacao.get("evidencias", [])]
    return sorted(set(ids), key=lambda i: (len(i), i))


def _conferir(analise: dict, evidencias: dict, universo: dict, calendario: list[str], candidatos: list[str] | None,
              oc: Ocorrencias) -> None:
    for erro in contrato_evidencias.erros_schema(evidencias) or contrato_evidencias.erros_semanticos(evidencias):
        oc.erro("evidencias_fora_contrato", erro)
    for erro in contrato_analise.validar(analise, evidencias):
        oc.erro("analise_fora_contrato", erro)

    documento = evidencias.get("documento") or {}
    for chave in ("protocolo", "versao", "sha256"):
        if (analise.get("documento_ref") or {}).get(chave) != documento.get(chave):
            oc.erro("documento_divergente", f"documento_ref.{chave} difere do documento das evidências")
    if analise.get("data_corte") != evidencias.get("data_corte"):
        oc.erro("data_corte_divergente", f"{analise.get('data_corte')} != {evidencias.get('data_corte')}")
    if analise.get("status") != "ok":
        return

    evento, classe = analise["evento"], evidencias.get("evento_classe") or {}
    if evento["classe"] != classe.get("codigos"):
        oc.erro("classe_divergente", f"evento.classe {evento['classe']} != evento_classe.codigos {classe.get('codigos')}")
    if evento["classe_taxonomia"] != classe.get("taxonomia"):
        oc.erro("taxonomia_divergente", f"{evento['classe_taxonomia']} != {classe.get('taxonomia')}")
    grupo, secundarios = regras.grupo_severidade(evento["classe"])
    if (evento["grupo_severidade"], sorted(evento["grupos_secundarios"])) != (grupo, sorted(secundarios)):
        oc.erro("grupo_divergente", f"esperado {grupo} {secundarios}")

    existentes = {ev["id"] for ev in evidencias.get("evidencias", [])}
    for ref in _ids_citados(analise):
        if ref not in existentes:
            oc.erro("referencia_inexistente", f"{ref} não existe nas evidências")

    tickers = [ativo["ticker"] for ativo in analise["ativos_afetados"]]
    if not tickers:
        oc.erro("sem_ativos", "nenhum ativo afetado")
    for ticker in tickers:
        if candidatos is not None and ticker not in candidatos:
            oc.erro("ticker_fora_candidatos", f"{ticker} não está em ativos_candidatos {candidatos}")
        vigencia = universo.get(ticker)
        if vigencia is None:
            oc.erro("ticker_fora_universo", f"{ticker} não está no universo de ativos")
        elif not (vigencia[0] or "") <= analise["data_corte"] <= (vigencia[1] or "9999-12-31"):
            oc.erro("ticker_nao_vigente", f"{ticker} negociado de {vigencia[0]} a {vigencia[1]}, fora de {analise['data_corte']}")

    base = analise["severidade_base"] or {}
    if base.get("fonte") == "contextual" and base.get("razao") is not None:
        oc.erro("severidade_razao_incoerente", "fonte contextual não pode trazer razao")
    elif base.get("fonte") in ("quantitativa", "mista"):
        # A razão quantitativa depende dos indicadores de porte (T04 da análise), que ainda não existem: sem eles,
        # não há como recalcular razao.valor, e uma razão não recalculável não pode ser congelada.
        oc.erro("severidade_razao_nao_verificavel", f"fonte {base.get('fonte')} exige indicadores ainda indisponíveis")

    dias, padrao = regras.horizonte_dias(evidencias["evidencias"], analise["data_corte"])
    esperado = regras.HORIZONTE_PADRAO_DIAS[grupo] if padrao else dias
    if analise["horizonte_dias_sugerido"] != esperado:
        oc.erro("horizonte_divergente", f"{analise['horizonte_dias_sugerido']} != {esperado} calculado pelas regras")

    if analise.get("metodo_sugerido") != "parametrico":
        oc.aviso("metodo_fora_da_rodada", f"metodo_sugerido = {analise.get('metodo_sugerido')}; esta rodada usa parametrico")
    avisados = {aviso.get("evidencia") for aviso in analise.get("avisos_herdados", [])}
    if analise.get("confianca") == "alta" and avisados & set(_ids_citados(analise)):
        oc.aviso("confianca_alta_com_aviso", "confiança alta com aviso herdado sobre evidência citada")
    if analise.get("direcao") not in DIRECOES_AVALIAVEIS:
        oc.aviso("sem_pontuacao_direcional", f"direcao = {analise.get('direcao')}: congelada sem pontuação direcional")
    if calendario and analise["data_corte"] > calendario[-1]:
        oc.aviso("data_corte_apos_calendario", f"calendário de pregões termina em {calendario[-1]}")


def validar(analise: dict, evidencias: dict, *, universo: dict, calendario: list[str],
            candidatos: list[str] | None = None, politica: Politica = Politica(),
            agora: datetime | None = None) -> tuple[dict, dict | None]:
    """(ValidationReport, FrozenDecision ou None). Função pura: não grava nada."""
    agora = agora or datetime.now(timezone.utc)
    oc = Ocorrencias()
    _conferir(analise, evidencias, universo, calendario, candidatos, oc)

    analysis_sha256 = sha256_json(analise_normalizada(analise))
    evidence_sha256 = sha256_json(evidencias)
    base_id = {"analysis_sha256": analysis_sha256, "evidence_sha256": evidence_sha256, "candidatos": candidatos,
               "politica": politica.plano(0), "validator_version": VALIDATOR_VERSION}
    digest = sha256_json(base_id)
    status_analise = analise.get("status")
    if oc.erros:
        status = "invalid"
    elif status_analise in STATUS_NAO_ACIONAVEIS:
        status = "not_actionable"
    else:
        status = "valid"
    decision_id = f"dec_{digest[:24]}" if status == "valid" else None

    documento_ref = analise.get("documento_ref") or {}
    proveniencia = {"analysis_sha256": analysis_sha256, "evidence_sha256": evidence_sha256,
                    "prompt_hash": (analise.get("agente") or {}).get("prompt_hash"),
                    "modelo": (analise.get("agente") or {}).get("modelo"),
                    "analysis_schema_version": analise.get("schema_version"),
                    "taxonomia": (analise.get("evento") or {}).get("classe_taxonomia"),
                    "evidence_schema_version": evidencias.get("schema_version"),
                    "validator_version": VALIDATOR_VERSION}
    relatorio = {
        "schema_version": VALIDATION_SCHEMA_VERSION,
        "report_id": f"val_{digest[:24]}",
        "decision_id": decision_id,
        "status": status,
        "validated_at": agora.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "analysis_status": status_analise,
        "motivo_status": analise.get("motivo_status"),
        "documento_ref": documento_ref,
        "data_corte": analise.get("data_corte"),
        "erros": oc.erros,
        "avisos": oc.avisos,
        "provenance": proveniencia,
    }
    if status != "valid":
        return relatorio, None

    sugerido = analise["horizonte_dias_sugerido"]
    pregoes, estimado = dias_corridos_em_pregoes(calendario, analise["data_corte"], sugerido)
    primario = horizonte_mais_proximo(pregoes, list(politica.horizontes_pregoes))
    decisao = {
        "schema_version": DECISION_SCHEMA_VERSION,
        "decision_id": decision_id,
        "decision_key": {"protocolo": documento_ref.get("protocolo"), "versao": documento_ref.get("versao"),
                         "data_corte": analise["data_corte"]},
        "decision_version": 1,
        "supersedes": None,
        "status": "frozen",
        "frozen_at": relatorio["validated_at"],
        "documento_ref": documento_ref,
        "data_corte": analise["data_corte"],
        "ativos": [ativo["ticker"] for ativo in analise["ativos_afetados"]],
        "evento": {"classe": analise["evento"]["classe"], "taxonomia": analise["evento"]["classe_taxonomia"],
                   "grupo_severidade": analise["evento"]["grupo_severidade"],
                   "grupos_secundarios": analise["evento"]["grupos_secundarios"]},
        "decision": {"direcao": analise["direcao"], "severidade": analise["severidade_sugerida"],
                     "confianca": analise["confianca"], "horizonte_primario_dias": primario,
                     "horizonte_sugerido_dias_corridos": sugerido, "horizonte_sugerido_pregoes": pregoes,
                     "horizonte_sugerido_estimado": estimado,
                     "avaliavel_direcionalmente": analise["direcao"] in DIRECOES_AVALIAVEIS},
        "evidencias": _ids_citados(analise),
        "evaluation_plan": politica.plano(primario),
        "provenance": {**proveniencia, "report_id": relatorio["report_id"]},
    }
    return relatorio, decisao


def congelar(analise: dict, evidencias: dict, registro: Registro, **kwargs) -> tuple[dict, dict | None]:
    """Valida e persiste (append-only). Reprocessar a mesma entrada devolve os registros já gravados; uma
    análise diferente para o mesmo documento e data de corte vira nova versão e preserva a anterior."""
    relatorio, decisao = validar(analise, evidencias, **kwargs)
    # entradas endereçadas pelo hash: a entrega final (T03) as recupera só com o decision_id e confere a integridade
    registro.gravar("analise", relatorio["provenance"]["analysis_sha256"], analise_normalizada(analise))
    registro.gravar("evidencias", relatorio["provenance"]["evidence_sha256"], evidencias)
    relatorio, _ = registro.gravar("validacao", relatorio["report_id"], relatorio)
    if decisao is None:
        return relatorio, None
    existente = registro.ler("decisao", decisao["decision_id"])
    if existente is not None:
        return relatorio, existente
    anteriores = registro.versoes_da_decisao(decisao["decision_key"])
    if anteriores:
        decisao["decision_version"] = anteriores[-1]["decision_version"] + 1
        decisao["supersedes"] = anteriores[-1]["decision_id"]
    decisao, _ = registro.gravar("decisao", decisao["decision_id"], decisao)
    return relatorio, decisao
