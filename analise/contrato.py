"""Validação da saída contra o contrato v0.2: JSON Schema + regras semânticas que o schema não expressa."""

from __future__ import annotations

import json
from pathlib import Path

from jsonschema import Draft202012Validator

from . import regras

RAIZ = Path(__file__).resolve().parent.parent
SCHEMA_PATH = RAIZ / "poc" / "contratos" / "analise_financeira.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def erros_schema(saida: dict) -> list[str]:
    validador = Draft202012Validator(SCHEMA)
    return [f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in validador.iter_errors(saida)]


def erros_semanticos(saida: dict, evidencias_saida: dict) -> list[str]:
    """Regras que o JSON Schema não expressa. `evidencias_saida` é a entrada original do
    agente de evidências, para conferir que toda citação aponta para um id que existe nela."""
    erros: list[str] = []
    if saida["status"] != "ok":
        if saida["motivo_status"] is None:
            erros.append("status != ok exige motivo_status")
        if saida["evento"] is not None:
            erros.append("status != ok não deveria trazer 'evento'")
        return erros

    ids_conhecidos = {ev["id"] for ev in evidencias_saida["evidencias"]}

    erros += regras.ids_validos(saida["afirmacoes"], ids_conhecidos)

    for eid in saida["evento"]["evidencias"]:
        if eid not in ids_conhecidos:
            erros.append(f"evento.evidencias cita id inexistente: {eid}")
    for eid in saida["severidade_base"]["evidencias"]:
        if eid not in ids_conhecidos:
            erros.append(f"severidade_base.evidencias cita id inexistente: {eid}")

    classe = saida["evento"]["classe"]
    grupo_esperado, secundarios_esperados = regras.grupo_severidade(classe)
    if saida["evento"]["grupo_severidade"] != grupo_esperado:
        erros.append(f"grupo_severidade {saida['evento']['grupo_severidade']!r} != esperado {grupo_esperado!r}")
    if sorted(saida["evento"]["grupos_secundarios"]) != sorted(secundarios_esperados):
        erros.append("grupos_secundarios não bate com o lookup de regras.grupo_severidade")

    lacunas = set(evidencias_saida["lacunas"])
    if not lacunas.issubset(set(saida["limites"])):
        erros.append(f"limites {sorted(saida['limites'])} não cobre as lacunas recebidas {sorted(lacunas)}")

    if saida["avisos_herdados"] != evidencias_saida["avisos"]:
        erros.append("avisos_herdados deve ser pass-through idêntico de evidencias.avisos")

    return erros


def validar(saida: dict, evidencias_saida: dict) -> list[str]:
    return erros_schema(saida) + erros_semanticos(saida, evidencias_saida)
