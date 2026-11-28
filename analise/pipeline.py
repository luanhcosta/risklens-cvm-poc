"""Monta a saída do agente de análise financeira a partir da saída v2.0 do agente de evidências.

Ver analise-financeira.md (contrato/racional) e, para os campos de código, `regras.py`.
"""

from __future__ import annotations

from . import heuristica, regras

SCHEMA_VERSION = "0.2"

STATUS_PROPAGAVEIS = {"evidencia_insuficiente", "texto_insuficiente", "formato_nao_suportado", "falha"}


def _vazio(status: str, motivo_status: str, data_corte: str | None, documento: dict | None) -> dict:
    documento = documento or {}
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "motivo_status": motivo_status,
        "data_corte": data_corte,
        "agente": {"modelo": heuristica.MODELO, "prompt_hash": None, "duracao_ms": None},
        "documento_ref": {
            "protocolo": documento.get("protocolo"),
            "versao": documento.get("versao"),
            "sha256": documento.get("sha256"),
        },
        "evento": None,
        "ativos_afetados": [],
        "direcao": None,
        "mecanismo": None,
        "severidade_sugerida": None,
        "severidade_base": None,
        "confianca": None,
        "incerteza": [],
        "horizonte_dias_sugerido": None,
        "metodo_sugerido": None,
        "afirmacoes": [],
        "limites": [],
        "avisos_herdados": [],
    }


def gerar_analise(evidencias_saida: dict, ativos_candidatos: list[str] | None = None,
                   analisador=heuristica.analisar) -> dict:
    """`evidencias_saida`: a saída completa (dict) do agente de evidências (contrato v2.0).
    `ativos_candidatos`: tickers vigentes do emissor (camada de dados); None/vazio é aceito
    (fica registrado em `limites`). `analisador`: função de interpretação (seção 8 do
    contrato: campos de inferência de LLM); o padrão é a heurística de teste (`heuristica.py`).
    """
    ativos_candidatos = ativos_candidatos or []
    status = evidencias_saida["status"]
    data_corte = evidencias_saida.get("data_corte")
    documento = evidencias_saida.get("documento")

    if status in STATUS_PROPAGAVEIS:
        return _vazio(status, evidencias_saida.get("motivo_status"), data_corte, documento)

    evidencias = evidencias_saida["evidencias"]
    if not any("fato_evento" in ev["papeis"] for ev in evidencias):
        return _vazio("evento_nao_reconhecido", "nenhuma evidência com papel fato_evento", data_corte, documento)

    evento_classe = evidencias_saida["evento_classe"]
    grupo, grupos_secundarios = regras.grupo_severidade(evento_classe["codigos"])
    lacunas = evidencias_saida["lacunas"]
    avisos = evidencias_saida["avisos"]

    inferido = analisador(evidencias, grupo, avisos)

    horizonte, usou_padrao = regras.horizonte_dias(evidencias, data_corte)
    if usou_padrao:
        horizonte = regras.HORIZONTE_PADRAO_DIAS[grupo]

    extras_limites = []
    if not ativos_candidatos:
        extras_limites.append("ativos_candidatos_vazio")
    if usou_padrao:
        extras_limites.append("horizonte_padrao_sem_evidencia_prazo")
    limites = regras.limites_de(lacunas, extras_limites)

    ativos_afetados = [
        {"ticker": ticker, "mecanismo": inferido["mecanismo"]}
        for ticker in ativos_candidatos
    ]

    return {
        "schema_version": SCHEMA_VERSION,
        "status": "ok",
        "motivo_status": None,
        "data_corte": data_corte,
        "agente": {"modelo": heuristica.MODELO, "prompt_hash": None, "duracao_ms": None},
        "documento_ref": {
            "protocolo": documento["protocolo"],
            "versao": documento["versao"],
            "sha256": documento["sha256"],
        },
        "evento": {
            "classe": evento_classe["codigos"],
            "classe_taxonomia": evento_classe["taxonomia"],
            "grupo_severidade": grupo,
            "grupos_secundarios": grupos_secundarios,
            "resumo": inferido["resumo"],
            "evidencias": inferido["resumo_evidencias"],
        },
        "ativos_afetados": ativos_afetados,
        "direcao": inferido["direcao"],
        "mecanismo": inferido["mecanismo"],
        "severidade_sugerida": inferido["severidade_sugerida"],
        "severidade_base": {
            "fonte": "contextual",
            "racional": inferido["severidade_racional"],
            "razao": None,
            "evidencias": inferido["severidade_evidencias"],
        },
        "confianca": inferido["confianca"],
        "incerteza": inferido["incerteza"],
        "horizonte_dias_sugerido": horizonte,
        "metodo_sugerido": "parametrico",
        "afirmacoes": inferido["afirmacoes"],
        "limites": limites,
        "avisos_herdados": avisos,
    }
