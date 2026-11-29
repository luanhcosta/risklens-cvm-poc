"""Diagnóstico de cobertura das evidências (log/harness; NÃO entra no contrato e NÃO é entrada do LLM).

Mede o que o LLM pode ter deixado de fora: frases do corpo com valor (R$, %) ou data (fora de citação de norma),
ou tabelas, cujos números nenhuma descrição menciona. Uma frase conta como coberta quando pelo menos metade dos seus
números aparece em alguma descrição. O cortador de frases (segment.py) é só o instrumento de medida.

Meta provisória (sem base empírica ainda; só o endpoint no ar dirá): >= 90 a 95% das frases com valor ou data
cobertas. A cobertura de caracteres é só informativa: boa parte de um Fato Relevante é aviso legal e contato.
É diagnóstico, não portão: nunca dispara nova chamada ao LLM.
"""

from __future__ import annotations

from . import rules, segment

MIN_FRACAO_NUMEROS = 0.5    # a frase conta como coberta se metade dos números dela (ou mais) está nas descrições
MIN_FRACAO_SOBREPOSTA = 0.5  # só para a cobertura de caracteres (informativa): a frase está dentro de um segmento de apoio


def _sobreposicao(a: int, b: int, intervalos: list[tuple[int, int]]) -> int:
    return sum(max(0, min(b, fim) - max(a, ini)) for ini, fim in intervalos)


def cobertura(paginas: list[list[str]], evidencias: list[dict], data_corte: str) -> dict:
    citados: dict[int, list[tuple[int, int]]] = {}
    for ev in evidencias:
        for s in ev["segmentos"]:
            citados.setdefault(s["pagina"], []).append((s["char_inicio"], s["char_fim"]))
    numeros_descritos = {t for ev in evidencias for t in rules.tokens_numericos(ev["descricao"])}
    frases = segment.segmentar(paginas)
    relevantes = nao_cobertas = cobertas = chars = chars_cobertos = 0
    detalhes = []
    for f in frases:
        tam = f.char_fim - f.char_inicio
        com_apoio = _sobreposicao(f.char_inicio, f.char_fim, citados.get(f.pagina, [])) >= MIN_FRACAO_SOBREPOSTA * tam
        chars += tam
        chars_cobertos += tam if com_apoio else 0
        valores, datas = rules.extrair_valores(f.trecho), rules.extrair_datas(f.trecho, data_corte)
        relevante = bool(valores or datas) or f.tipo == "tabela"
        if relevante:
            # números que contam: os valores e datas da frase (sem citação de norma); na tabela, todos os números
            numeros = (rules.tokens_numericos(f.trecho) if f.tipo == "tabela"
                       else rules.tokens_numericos(" ".join(x["texto"] for x in valores + datas)))
            coberta = bool(numeros) and sum(n in numeros_descritos for n in numeros) >= MIN_FRACAO_NUMEROS * len(numeros)
            relevantes += 1
            if coberta:
                cobertas += 1
            else:
                nao_cobertas += 1
                detalhes.append({"pagina": f.pagina, "char_inicio": f.char_inicio, "trecho": f.trecho[:160]})
    return {"frases": len(frases), "frases_com_valor_ou_data": relevantes, "cobertas": cobertas,
            "nao_cobertas": nao_cobertas, "taxa": (cobertas / relevantes) if relevantes else None,
            "caracteres_cobertos_pct": round(100 * chars_cobertos / chars, 1) if chars else None,
            "frases_nao_cobertas": detalhes}
