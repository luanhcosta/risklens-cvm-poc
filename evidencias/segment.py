"""Segmentação por sentença do corpo de cada página em português.

Opera sobre as linhas normalizadas (ver extract.py); não depende de PDF.
Ids estáveis: `p{pagina}.s{n}`. Offsets são no texto normalizado da página (code points, base 0,
`char_fim` exclusivo) e sempre conferidos: texto_pagina[char_inicio:char_fim] == trecho.

Limites conhecidos (A6): tabelas viram uma "sentença" achatada; título em caixa mista
("Fato Relevante") não é reconhecido, então o cabeçalho pode vazar para a s1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TITULO = re.compile(r"^(FATO RELEVANTE|COMUNICADO AO MERCADO|MATERIAL FACT|MARKET ANNOUNCEMENT)\b")
RODAPE = re.compile(r"^[A-ZÀ-Ú][\wÀ-ú .'-]+,\s+\d{1,2}\s+de\s+[A-Za-zç]+\s+de\s+\d{4}\.?$")
# abreviações que terminam em ponto sem encerrar a sentença (comparadas em minúsculas, sem o ponto final)
ABREVIACOES = frozenset({"s.a", "s/a", "art", "arts", "nº", "cia", "ltda", "dr", "dra", "sr", "sra",
                         "inc", "co", "ltd", "corp", "av", "prof"})
_FIM_DE_SENTENCA = re.compile(r"([.!?])\s+(?=[A-ZÀ-ÚÇ])")
_STOP_PT = (" de ", " que ", " em ", " do ", " da ", " para ", " aos ")
_STOP_EN = (" the ", " of ", " and ", " to ", " in ", " its ", " that ")


@dataclass(frozen=True)
class Segmento:
    segmento_id: str
    pagina: int
    char_inicio: int
    char_fim: int
    trecho: str
    texto_pagina: str  # texto normalizado da página (base dos offsets)

    def conferido(self) -> bool:
        return self.texto_pagina[self.char_inicio:self.char_fim] == self.trecho


def idioma(linhas: list[str]) -> str:
    texto = " " + " ".join(linhas).lower() + " "
    pt = sum(texto.count(w) for w in _STOP_PT)
    en = sum(texto.count(w) for w in _STOP_EN)
    return "pt" if pt >= en else "en"


def limites_do_corpo(linhas: list[str]) -> tuple[int, int]:
    """Índices [ini, fim) das linhas do corpo: tira cabeçalho (até o título + subtítulo em caixa alta)
    e rodapé (a partir da linha 'Cidade, data'). Sem linha-título: corpo começa na primeira linha (A13)."""
    i_titulo = next((i for i, linha in enumerate(linhas) if TITULO.match(linha)), -1)
    ini = 0
    if i_titulo >= 0:
        ini = i_titulo + 1
        while ini < len(linhas) and linhas[ini].isupper():
            ini += 1
    fim = next((i for i in range(ini, len(linhas)) if RODAPE.match(linhas[i])), len(linhas))
    return ini, fim


def cortes_de_sentenca(corpo: str) -> list[tuple[int, int]]:
    cortes, inicio = [], 0
    for m in _FIM_DE_SENTENCA.finditer(corpo):
        palavra = corpo[inicio:m.start() + 1].split()[-1].rstrip(".").lower()
        if palavra in ABREVIACOES:
            continue
        cortes.append((inicio, m.start() + 1))
        inicio = m.end()
    if inicio < len(corpo):
        cortes.append((inicio, len(corpo)))
    return cortes


def segmentar(paginas: list[list[str]], idioma_alvo: str = "pt") -> list[Segmento]:
    segmentos: list[Segmento] = []
    for numero, linhas in enumerate(paginas, 1):
        if not linhas or idioma(linhas) != idioma_alvo:
            continue
        texto = " ".join(linhas)
        ini, fim = limites_do_corpo(linhas)
        if ini >= fim:
            continue
        corpo = " ".join(linhas[ini:fim])
        base = len(" ".join(linhas[:ini])) + (1 if ini > 0 else 0)
        for n, (a, b) in enumerate(cortes_de_sentenca(corpo), 1):
            seg = Segmento(f"p{numero}.s{n}", numero, base + a, base + b, corpo[a:b], texto)
            assert seg.conferido(), f"offset inconsistente em {seg.segmento_id}"
            segmentos.append(seg)
    return segmentos
