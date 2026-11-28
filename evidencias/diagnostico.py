"""Diagnóstico de cobertura das evidências (log/harness; NÃO entra no contrato e NÃO é entrada do LLM).

Mede o que o LLM pode ter deixado de fora: frases do corpo com valor (R$, %) ou data (fora de citação de norma),
ou tabelas, que nenhuma evidência cita. O cortador de frases (segment.py) é só o instrumento de medida.

Meta provisória (sem base empírica ainda; só o endpoint no ar dirá): >= 90 a 95% das frases com valor ou data
cobertas. A cobertura de caracteres é só informativa: boa parte de um Fato Relevante é aviso legal e contato.
É diagnóstico, não portão: nunca dispara nova chamada ao LLM.
"""

from __future__ import annotations

from . import rules, segment

MIN_FRACAO_SOBREPOSTA = 0.5  # a frase conta como coberta se metade dela (ou mais) está dentro de um segmento citado


def _sobreposicao(a: int, b: int, intervalos: list[tuple[int, int]]) -> int:
    return sum(max(0, min(b, fim) - max(a, ini)) for ini, fim in intervalos)


def cobertura(paginas: list[list[str]], evidencias: list[dict], data_corte: str) -> dict:
    citados: dict[int, list[tuple[int, int]]] = {}
    for ev in evidencias:
        for s in ev["segmentos"]:
            citados.setdefault(s["pagina"], []).append((s["char_inicio"], s["char_fim"]))
    frases = segment.segmentar(paginas)
    relevantes = nao_cobertas = cobertas = chars = chars_cobertos = 0
    detalhes = []
    for f in frases:
        tam = f.char_fim - f.char_inicio
        coberta = _sobreposicao(f.char_inicio, f.char_fim, citados.get(f.pagina, [])) >= MIN_FRACAO_SOBREPOSTA * tam
        chars += tam
        chars_cobertos += tam if coberta else 0
        relevante = bool(rules.extrair_valores(f.trecho) or rules.extrair_datas(f.trecho, data_corte)) or f.tipo == "tabela"
        if relevante:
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
