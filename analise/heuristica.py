"""Analisador heurístico (sem LLM): régua de teste para exercitar o pipeline sem endpoint.

Não é o agente entregue (mesmo espírito do `evidencias/dev.py`: evidencias.md classifica os
campos abaixo como "inferência de LLM desta análise" — ver analise-financeira.md, seção 8).
Implementa um julgamento contextual determinístico, por palavras-chave e pelos sinais de
código (papéis, evento.grupo_severidade, avisos), para permitir testar o contrato e o
pipeline antes de haver um endpoint de LLM configurado (mesma situação do agente de
evidências: `config/evidencias.yml` ainda está com `modelo: CONFIGURAR`).
"""

from __future__ import annotations

import re

MODELO = "heuristico-sem-llm"

_NEGACAO_IMPACTO = re.compile(
    r"n[ãa]o (foram|foi|houve) (afetad|impact)", re.IGNORECASE,
)
_PALAVRAS_NEGATIVAS = (
    "redu", "queda", "piora", "prejuízo", "perda", "impairment", "paralisa",
    "atraso", "desistência", "cancelamento", "rescisão", "inadimpl", "litígio",
    "recuperação judicial", "falência", "multa", "passivo",
)
_PALAVRAS_POSITIVAS = (
    "aumento", "crescimento", "melhora", "recorde", "ganho", "expansão", "lucro",
)
_PALAVRAS_INCERTEZA = (
    "eventua", "sujeita", "sujeito", "depender", "poderá", "podendo", "condicionad",
    "pendente", "aprovação",
)

# Limiar hardcoded (heurístico, sem comparação a indicador de porte da T04 — ver
# analise-financeira.md seção 4.4): valor absoluto considerado "grande" para fins de
# severidade qualitativa, independente de moeda.
LIMIAR_VALOR_GRANDE = 100_000_000


def _descricoes_por_papel(evidencias: list[dict], papel: str) -> list[dict]:
    return [ev for ev in evidencias if papel in ev["papeis"]]


def _direcao(evidencias: list[dict]) -> tuple[str, list[str]]:
    impacto = _descricoes_por_papel(evidencias, "impacto_declarado")
    if not impacto:
        return "indeterminado", []
    negativos, positivos, usados = [], [], []
    for ev in impacto:
        texto = ev["descricao"].lower()
        if _NEGACAO_IMPACTO.search(texto):
            continue
        tem_neg = any(p in texto for p in _PALAVRAS_NEGATIVAS)
        tem_pos = any(p in texto for p in _PALAVRAS_POSITIVAS)
        if tem_neg:
            negativos.append(ev["id"])
        if tem_pos:
            positivos.append(ev["id"])
        if tem_neg or tem_pos:
            usados.append(ev["id"])
    if negativos and positivos:
        return "misto", usados
    if negativos:
        return "negativo", usados
    if positivos:
        return "positivo", usados
    return "indeterminado", []


def _valor_maximo_absoluto(evidencias: list[dict]) -> float:
    maior = 0.0
    for ev in _descricoes_por_papel(evidencias, "quantificacao"):
        for v in ev["valores"]:
            if v["tipo"] != "monetario":
                continue
            candidatos = [abs(v["numero"])]
            if v.get("numero_max") is not None:
                candidatos.append(abs(v["numero_max"]))
            maior = max(maior, *candidatos)
    return maior


def _severidade(grupo: str, direcao: str, evidencias: list[dict]) -> tuple[str, str, list[str]]:
    mitigacao = _descricoes_por_papel(evidencias, "mitigacao")
    quantificacao = _descricoes_por_papel(evidencias, "quantificacao")
    valor_grande = _valor_maximo_absoluto(evidencias) >= LIMIAR_VALOR_GRANDE

    pontos = 0
    sinais: list[str] = []
    if grupo in ("juridico_regulatorio", "societario_governanca"):
        pontos += 1
        sinais.append(f"natureza do evento ({grupo}) carrega risco mesmo sem número")
    if direcao == "negativo":
        pontos += 1
        sinais.append("impacto declarado é negativo")
    elif direcao == "positivo":
        pontos -= 1
        sinais.append("impacto declarado é positivo")
    if mitigacao:
        pontos -= 1
        sinais.append(f"há mitigação declarada ({', '.join(ev['id'] for ev in mitigacao)})")
    if valor_grande:
        pontos += 1
        sinais.append("valor citado é grande (limiar heurístico, sem comparação a indicador de porte)")

    rotulo = "baixa" if pontos <= 0 else ("media" if pontos == 1 else "alta")
    evidencias_usadas = [ev["id"] for ev in (mitigacao + quantificacao)]
    racional = "; ".join(sinais) if sinais else "nenhum sinal contextual forte além do fato_evento declarado"
    return rotulo, racional, evidencias_usadas


def _confianca(evidencias: list[dict], avisos: list[dict]) -> str:
    nivel = 2  # 2=alta, 1=media, 0=baixa
    incerteza = _descricoes_por_papel(evidencias, "condicao_ou_incerteza")
    if any(any(p in ev["descricao"].lower() for p in _PALAVRAS_INCERTEZA) for ev in incerteza):
        nivel -= 1
    if avisos:
        nivel -= 1
    nivel = max(0, nivel)
    return {0: "baixa", 1: "media", 2: "alta"}[nivel]


def _resumo_e_evidencias(evidencias: list[dict]) -> tuple[str, list[str]]:
    fatos = _descricoes_por_papel(evidencias, "fato_evento")
    if not fatos:
        return "", []
    return fatos[0]["descricao"], [ev["id"] for ev in fatos]


def _mecanismo(direcao: str, evidencias: list[dict]) -> str:
    fatos = _descricoes_por_papel(evidencias, "fato_evento")
    impacto = _descricoes_por_papel(evidencias, "impacto_declarado")
    fato_id = fatos[0]["id"] if fatos else None
    if direcao == "indeterminado" or not impacto:
        return (f"Evento declarado em {fato_id}; a companhia não declara efeito negativo ou "
                f"positivo sobre operação, ativos ou resultado, então a direção permanece indeterminada."
                if fato_id else "Nenhuma evidência fato_evento disponível para descrever o mecanismo.")
    ids_impacto = ", ".join(ev["id"] for ev in impacto)
    return f"Evento declarado em {fato_id}; efeito {direcao} sobre a companhia conforme {ids_impacto}."


def _afirmacoes(evidencias: list[dict]) -> list[dict]:
    relevantes = [ev for ev in evidencias if {"fato_evento", "impacto_declarado"} & set(ev["papeis"])]
    return [{"texto": ev["descricao"], "evidencias": [ev["id"]]} for ev in relevantes]


def analisar(evidencias: list[dict], grupo_severidade: str, avisos: list[dict]) -> dict:
    """Produz os campos que o contrato classifica como inferência de LLM (analise-financeira.md, seção 8).

    Entrada: `evidencias[]` já com os `papeis`/`descricao`/`valores`/`datas` do agente de
    evidências; `grupo_severidade` já calculado por código (regras.py); `avisos` herdados.
    """
    resumo, resumo_evidencias = _resumo_e_evidencias(evidencias)
    direcao, _ = _direcao(evidencias)
    severidade, racional, severidade_evidencias = _severidade(grupo_severidade, direcao, evidencias)
    confianca = _confianca(evidencias, avisos)
    incerteza = [ev["descricao"] for ev in _descricoes_por_papel(evidencias, "condicao_ou_incerteza")]
    return {
        "resumo": resumo,
        "resumo_evidencias": resumo_evidencias,
        "direcao": direcao,
        "mecanismo": _mecanismo(direcao, evidencias),
        "severidade_sugerida": severidade,
        "severidade_racional": racional,
        "severidade_evidencias": sorted(set(severidade_evidencias + resumo_evidencias)),
        "confianca": confianca,
        "incerteza": incerteza,
        "afirmacoes": _afirmacoes(evidencias),
    }
