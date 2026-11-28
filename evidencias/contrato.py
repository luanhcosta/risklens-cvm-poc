"""Validação da saída contra o contrato: JSON Schema + regras semânticas que o schema não expressa."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from .corpus import RAIZ

SCHEMA_PATH = RAIZ / "poc" / "contratos" / "evidencias.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

# campos que o contrato removeu de propósito (evitam a análise inferir coisa que não usa);
# o schema é permissivo, mas a NOSSA saída não deve trazê-los
CAMPOS_CORTADOS = ("id", "relevancia", "motivo", "documento_sha256", "data_publicacao")

_LACUNA_POR_PAPEL = {
    "quantificacao": "sem_quantificacao", "prazo": "sem_prazo_ou_duracao",
    "impacto_declarado": "sem_impacto_declarado", "mitigacao": "sem_mitigacao",
    "condicao_ou_incerteza": "sem_condicao_ou_incerteza",
}


def erros_schema(saida: dict) -> list[str]:
    validador = Draft202012Validator(SCHEMA)
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validador.iter_errors(saida)]


def lacunas_esperadas(saida: dict, *, usar_papeis: bool = True) -> set[str]:
    """Cópia independente da regra (seção 5 do contrato), para servir de oráculo a rules.derivar_lacunas."""
    evidencias = saida["evidencias"]
    esperadas = set()
    if not any(v["tipo"] == "monetario" for ev in evidencias for v in ev["valores"]):
        esperadas.add("sem_valor_financeiro")
    if usar_papeis:
        papeis = {p for ev in evidencias for p in ev["papeis"]}
        esperadas |= {lac for papel, lac in _LACUNA_POR_PAPEL.items() if papel not in papeis}
    return esperadas


def erros_semanticos(saida: dict, *, usar_papeis: bool = True) -> list[str]:
    """Regras que o JSON Schema não expressa. Lista vazia = ok.

    `usar_papeis=False` é para o baseline sem LLM, cujas lacunas só incluem sem_valor_financeiro.
    """
    erros: list[str] = []
    corte = saida["data_corte"]
    for ev in saida["evidencias"]:
        for campo in CAMPOS_CORTADOS:
            if campo in ev:
                erros.append(f"{ev.get('segmento_id')}: campo cortado do contrato: {campo}")
    ids = [ev["segmento_id"] for ev in saida["evidencias"]]
    if len(ids) != len(set(ids)):
        erros.append("segmento_id repetido")

    ultimo_fim_por_pagina: dict[int, int] = {}
    datas_posteriores = set()
    for ev in saida["evidencias"]:
        sid = ev["segmento_id"]
        if not sid.startswith(f"p{ev['pagina']}."):
            erros.append(f"{sid}: segmento_id não bate com a página {ev['pagina']}")
        if ev["char_fim"] <= ev["char_inicio"]:
            erros.append(f"{sid}: char_fim <= char_inicio")
        if ev["char_fim"] - ev["char_inicio"] != len(ev["trecho"]):
            erros.append(f"{sid}: tamanho do trecho != char_fim - char_inicio")
        if ev["char_inicio"] < ultimo_fim_por_pagina.get(ev["pagina"], 0):
            erros.append(f"{sid}: offsets sobrepostos ou fora de ordem")
        ultimo_fim_por_pagina[ev["pagina"]] = ev["char_fim"]

        if "tabela_layout" in ev:
            if ev.get("tipo_segmento") != "tabela":
                erros.append(f"{sid}: tabela_layout só é permitido em tipo_segmento = tabela")
            elif not set(ev["trecho"].split()) <= set(ev["tabela_layout"].split()):
                faltam = sorted(set(ev["trecho"].split()) - set(ev["tabela_layout"].split()))[:5]
                erros.append(f"{sid}: tabela_layout não contém todas as células do trecho (faltam {faltam})")

        for valor in ev["valores"]:
            if valor["qualificador"] == "faixa" and valor["numero_max"] < valor["numero"]:
                erros.append(f"{sid}: faixa com numero_max < numero")
            if valor["texto"] not in ev["trecho"]:
                erros.append(f"{sid}: valor '{valor['texto']}' não está no trecho")
        for data in ev["datas"]:
            if data["texto"] not in ev["trecho"]:
                erros.append(f"{sid}: data '{data['texto']}' não está no trecho")
            if data["posterior_ao_corte"] != (data["iso"] > corte):
                erros.append(f"{sid}: posterior_ao_corte inconsistente para {data['iso']}")
            if data["iso"] > corte:
                datas_posteriores.add(sid)

    avisados = {a["evidencia"] for a in saida["avisos"] if a["codigo"] == "data_citada_posterior_ao_corte"}
    if avisados != datas_posteriores:
        erros.append(f"avisos de data posterior {sorted(avisados)} != evidências com data posterior {sorted(datas_posteriores)}")
    for aviso in saida["avisos"]:
        if aviso["evidencia"] is not None and aviso["evidencia"] not in ids:
            erros.append(f"aviso aponta para evidência inexistente: {aviso['evidencia']}")

    if saida["status"] == "ok" and set(saida["lacunas"]) != lacunas_esperadas(saida, usar_papeis=usar_papeis):
        erros.append(f"lacunas {sorted(saida['lacunas'])} != derivadas "
                     f"{sorted(lacunas_esperadas(saida, usar_papeis=usar_papeis))}")
    return erros
