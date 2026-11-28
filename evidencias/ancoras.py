"""Localiza um trecho do texto da página a partir de duas âncoras (começo e fim) dadas pelo LLM.

O LLM não digita o trecho: ele indica as primeiras e as últimas palavras e o CÓDIGO devolve o trecho exato do
texto da página. Assim a citação é literal por construção. A âncora precisa ser ÚNICA na página; se não for
(frase repetida, cabeçalho bilíngue), o trecho é rejeitado, nunca "chutado".

Tolerância: aspas curvas, travessões e espaço não separável são comparados como seus equivalentes simples
(substituição 1 para 1, então os offsets continuam valendo no texto original).
"""

from __future__ import annotations

_EQUIVALENTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "«": '"', "»": '"',
                               "–": "-", "—": "-", " ": " "})

NAO_ENCONTRADA = "nao_encontrada"
AMBIGUA = "ambigua"
INVALIDA = "invalida"


class AncoraErro(ValueError):
    def __init__(self, codigo: str, detalhe: str):
        super().__init__(f"{codigo}: {detalhe}")
        self.codigo = codigo
        self.detalhe = detalhe


def _solto(texto: str) -> str:
    return texto.translate(_EQUIVALENTES)


def _ocorrencias(texto: str, trecho: str) -> list[int]:
    achados, pos = [], texto.find(trecho)
    while pos != -1:
        achados.append(pos)
        pos = texto.find(trecho, pos + 1)
    return achados


def localizar(texto_pagina: str, inicio: str, fim: str) -> tuple[int, int]:
    """Devolve (char_inicio, char_fim) do trecho que começa em `inicio` e termina em `fim` (offsets no texto
    da página, base 0, fim exclusivo). Levanta AncoraErro se a âncora não existe ou não é única."""
    ini = " ".join(inicio.split())
    fi = " ".join(fim.split())
    if not ini or not fi:
        raise AncoraErro(INVALIDA, "âncora vazia")
    texto = _solto(texto_pagina)
    a, b = _solto(ini), _solto(fi)
    comeco = _ocorrencias(texto, a)
    if not comeco:
        raise AncoraErro(NAO_ENCONTRADA, f"o começo {ini[:60]!r} não aparece na página")
    candidatos = set()
    for s in comeco:
        e = texto.find(b, s)
        while e != -1 and e + len(b) < s + len(a):  # o fim não pode terminar antes de o começo terminar
            e = texto.find(b, e + 1)
        if e != -1:
            candidatos.add((s, e + len(b)))
    if not candidatos:
        raise AncoraErro(NAO_ENCONTRADA, f"o fim {fi[:60]!r} não aparece depois do começo")
    if len(candidatos) > 1:
        raise AncoraErro(AMBIGUA, f"as âncoras {ini[:40]!r} … {fi[:40]!r} casam com {len(candidatos)} trechos; "
                                  "use mais palavras")
    return next(iter(candidatos))
