"""Validação da saída contra o contrato v2.1: JSON Schema + regras semânticas que o schema não expressa."""

from __future__ import annotations

import json
import re

from jsonschema import Draft202012Validator

from . import rules, taxonomia as tax
from .corpus import RAIZ

SCHEMA_PATH = RAIZ / "poc" / "contratos" / "evidencias.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

# campos que a NOSSA saída não deve trazer (o schema é permissivo com campos extras): os removidos de propósito,
# os do contrato v1.0 (cada evidência era uma sentença) e os cogitados para tabelas e retirados
CAMPOS_PROIBIDOS_EVIDENCIA = ("segmento_id", "trecho", "pagina", "char_inicio", "char_fim", "relevancia", "motivo",
                              "documento_sha256", "data_publicacao", "tipo_segmento", "tabela_layout")

_LACUNA_POR_PAPEL = {
    "quantificacao": "sem_quantificacao", "prazo": "sem_prazo_ou_duracao",
    "impacto_declarado": "sem_impacto_declarado", "mitigacao": "sem_mitigacao",
    "condicao_ou_incerteza": "sem_condicao_ou_incerteza",
}


def erros_schema(saida: dict) -> list[str]:
    validador = Draft202012Validator(SCHEMA)
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validador.iter_errors(saida)]


def lacunas_esperadas(saida: dict) -> set[str]:
    """Cópia independente da regra (seção 5 do contrato), para servir de oráculo a rules.derivar_lacunas."""
    evidencias = saida["evidencias"]
    esperadas = {lac for papel, lac in _LACUNA_POR_PAPEL.items()
                 if papel not in {p for ev in evidencias for p in ev["papeis"]}}
    if not any(v["tipo"] == "monetario" for ev in evidencias for v in ev["valores"]):
        esperadas.add("sem_valor_financeiro")
    return esperadas


def erros_semanticos(saida: dict) -> list[str]:
    """Regras que o JSON Schema não expressa. Lista vazia = ok."""
    erros: list[str] = []
    corte = saida["data_corte"]
    ids = [ev["id"] for ev in saida["evidencias"]]
    if ids != [f"ev{k}" for k in range(1, len(ids) + 1)]:
        erros.append(f"ids {ids} não são ev1..ev{len(ids)} em sequência")

    datas_futuras_esperadas = set()
    for ev in saida["evidencias"]:
        eid = ev["id"]
        for campo in CAMPOS_PROIBIDOS_EVIDENCIA:
            if campo in ev:
                erros.append(f"{eid}: campo fora do contrato v2.1: {campo}")
        segs = ev["segmentos"]
        textos = [s["trecho"] for s in segs]
        ultimo_fim: dict[int, int] = {}
        for k, s in enumerate(segs):
            if s["char_fim"] <= s["char_inicio"]:
                erros.append(f"{eid}.segmento{k}: char_fim <= char_inicio")
            if s["char_fim"] - s["char_inicio"] != len(s["trecho"]):
                erros.append(f"{eid}.segmento{k}: tamanho do trecho != char_fim - char_inicio")
            if s["char_inicio"] < ultimo_fim.get(s["pagina"], 0):
                erros.append(f"{eid}.segmento{k}: segmentos sobrepostos ou fora de ordem")
            ultimo_fim[s["pagina"]] = s["char_fim"]
            for d in rules.extrair_datas(s["trecho"], corte):
                if d["posterior_ao_corte"]:
                    datas_futuras_esperadas.add((eid, d["iso"]))
        for v in ev["valores"]:
            if not 0 <= v["segmento"] < len(segs):
                erros.append(f"{eid}: valor {v['texto']!r} aponta para segmento inexistente")
            elif v["texto"] not in textos[v["segmento"]]:
                erros.append(f"{eid}: valor {v['texto']!r} não está no segmento {v['segmento']}")
            if v["qualificador"] == "faixa" and v["numero_max"] < v["numero"]:
                erros.append(f"{eid}: faixa com numero_max < numero")
        for d in ev["datas"]:
            if not 0 <= d["segmento"] < len(segs):
                erros.append(f"{eid}: data {d['texto']!r} aponta para segmento inexistente")
            elif d["texto"] not in textos[d["segmento"]]:
                erros.append(f"{eid}: data {d['texto']!r} não está no segmento {d['segmento']}")
            if d["posterior_ao_corte"] != (d["iso"] > corte):
                erros.append(f"{eid}: posterior_ao_corte inconsistente para {d['iso']}")

    avisados = {(a["evidencia"], a["detalhe"].split(" ")[0]) for a in saida["avisos"]
                if a["codigo"] == "data_citada_posterior_ao_corte"}
    if avisados != datas_futuras_esperadas:
        erros.append(f"avisos de data posterior {sorted(avisados)} != datas posteriores nos trechos "
                     f"{sorted(datas_futuras_esperadas)}")
    for aviso in saida["avisos"]:
        if aviso["evidencia"] is not None and aviso["evidencia"] not in ids:
            erros.append(f"aviso aponta para evidência inexistente: {aviso['evidencia']}")

    if saida["status"] == "ok":
        if set(saida["lacunas"]) != lacunas_esperadas(saida):
            erros.append(f"lacunas {sorted(saida['lacunas'])} != derivadas {sorted(lacunas_esperadas(saida))}")
        erros += _erros_evento_classe(saida)
    elif "evento_classe" in saida:
        erros.append("evento_classe só existe com status = ok")
    if "descricao_outro" in saida or "descricao_outro" in saida.get("evento_classe", {}):
        erros.append("descricao_outro não faz parte do contrato (fica só no log do harness)")
    return erros


def _erros_evento_classe(saida: dict) -> list[str]:
    cl = saida.get("evento_classe")
    if cl is None:
        return ["status ok exige evento_classe"]
    taxonomia = tax.carregar()
    erros = []
    if cl["taxonomia"] != taxonomia.id:
        erros.append(f"evento_classe.taxonomia {cl['taxonomia']!r} != {taxonomia.id!r}")
    fora = [c for c in cl["codigos"] if c not in taxonomia.codigos]
    if fora:
        erros.append(f"códigos fora da taxonomia: {fora}")
    if tax.CODIGO_OUTRO in cl["codigos"] and len(cl["codigos"]) > 1:
        erros.append("'outro' não pode vir combinado com outros códigos")
    return erros


def erros_contra_paginas(saida: dict, textos_paginas: list[str]) -> list[str]:
    """Confere cada segmento contra o texto normalizado das páginas (texto_pagina[ini:fim] == trecho) e todo número
    e toda data da descrição contra o texto do documento."""
    erros = []
    for ev in saida["evidencias"]:
        erros += [f"{ev['id']}: {p}" for p in rules.conferir_descricao(ev["descricao"], [" ".join(textos_paginas)])]
        for k, s in enumerate(ev["segmentos"]):
            if not 1 <= s["pagina"] <= len(textos_paginas):
                erros.append(f"{ev['id']}.segmento{k}: página {s['pagina']} inexistente")
            elif textos_paginas[s["pagina"] - 1][s["char_inicio"]:s["char_fim"]] != s["trecho"]:
                erros.append(f"{ev['id']}.segmento{k}: o trecho não é igual ao texto da página nesses offsets")
        if not ev["verificada_no_original"]:
            erros.append(f"{ev['id']}: verificada_no_original = false")
    return erros
