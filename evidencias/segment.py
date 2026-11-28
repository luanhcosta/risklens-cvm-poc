"""Segmentação do corpo de cada página em português: sentenças e tabelas.

Opera sobre as linhas normalizadas (ver extract.py); não depende de PDF.
Ids estáveis: `p{pagina}.s{n}` (n conta sentenças e tabelas na ordem em que aparecem na página).
Offsets são no texto normalizado da página (code points, base 0, `char_fim` exclusivo) e sempre
conferidos: texto_pagina[char_inicio:char_fim] == trecho.

Cabeçalho: a linha-título ("Fato Relevante", "Comunicado ao Mercado"...) é detectada sem distinguir
maiúsculas, nas primeiras linhas da página, ignorando símbolos soltos no início; tudo até ela, mais os
subtítulos que a seguem (caixa alta ou linhas curtas sem pontuação final, como "Março | 2025"), fica de fora.

Tabelas (ex.: guidance): um bloco de linhas curtas com muitos números vira UM segmento (`tipo = "tabela"`),
em vez de ser colado à sentença vizinha.

Limites conhecidos:
- números de tabela SEM moeda/unidade junto ao número ("34,0", "4.100,0") não viram `valores`, mesmo quando
  o título da tabela traz a unidade ("(R$ Milhões)"): inferir unidade pelo título arrisca errar a escala;
- a detecção de tabela é heurística (linhas curtas e numéricas) e não reconstrói linhas/colunas: o `trecho`
  da tabela é o texto das células em ordem de leitura do `pdftotext`;
- sem linha-título reconhecida, o corpo é a página inteira (pode incluir cabeçalho).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TITULOS = ("fato relevante", "comunicado ao mercado", "material fact", "market announcement")
JANELA_TITULO = 15          # o título fica no topo da página: só olhar as primeiras linhas
MAX_SUBTITULOS_CURTOS = 3   # linhas curtas após o título tratadas como subtítulo/data
FRACAO_SUBTITULO = 0.6      # "curta" = menor que esta fração da linha mais longa da página
# --- tabelas ---
MAX_CARACTERES_CELULA = 25  # linha de tabela é curta
MIN_LINHAS_TABELA = 6
MIN_FRACAO_NUMERICA = 0.3
MAX_CARACTERES_TITULO_TABELA = 70
_CELULA_NUMERICA = re.compile(r"^[(\-+–—]?\s*(R\$|US\$)?\s?[\d.]*\d(,\d+)?\s?(%|p\.p\.|milhões|bilhões|mil)?\)?$|^[-–—]$")
RODAPE = re.compile(r"^[A-ZÀ-Ú][\wÀ-ú .'-]+,\s+\d{1,2}\s+de\s+[A-Za-zç]+\s+de\s+\d{4}\.?$")
# Abreviações que terminam em ponto sem encerrar a sentença (minúsculas, sem o ponto final).
# Além da lista, `_nao_e_fim_de_sentenca` usa regras estruturais (siglas com pontos, iniciais, numeração de lista).
ABREVIACOES = frozenset({
    "s.a", "s/a", "art", "arts", "nº", "cia", "ltda", "dr", "dra", "sr", "sra", "srs", "inc", "co", "ltd", "corp",
    "av", "prof", "eng", "dep", "min", "gov", "pres", "dir", "cons", "cap", "ed", "vol", "ref", "obs", "tel", "fls",
    "pág", "págs", "p", "cf", "vs", "aprox", "ex", "exmo", "exma",
})
# palavras que costumam abrir uma sentença: depois de uma LETRA SOZINHA + ponto, indicam fim de sentença
# ("ações classe B. As ações...") e não inicial de nome ("S. Paulo").
INICIOS_DE_SENTENCA = frozenset({
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "em", "no", "na", "nos", "nas", "para", "por", "com", "de",
    "do", "da", "dos", "das", "ao", "aos", "à", "às", "se", "não", "este", "esta", "esse", "essa", "isso", "isto",
    "nesse", "nessa", "neste", "nesta", "desse", "dessa", "deste", "desta", "tal", "tais", "caso", "conforme",
    "desde", "até", "após", "também", "ainda", "assim", "sobre", "segundo", "quando", "como", "mas", "porém",
    "entretanto", "contudo", "todavia", "ressalta-se", "informamos", "adicionalmente",
})
_SIGLA_COM_PONTOS = re.compile(r"^(?:[^\W\d_]{1,2}\.)+[^\W\d_]{0,2}$")  # S.A | U.S | p.p (mas não "sec.gov")
_MARCADOR_DE_LISTA = re.compile(r"^\d{1,2}$")
_ABRE_FECHA = "([{“\"'‘"
_FECHA = ")]}”\"'’"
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
    tipo: str = "sentenca"  # sentenca | tabela

    def conferido(self) -> bool:
        return self.texto_pagina[self.char_inicio:self.char_fim] == self.trecho


def idioma(linhas: list[str]) -> str:
    texto = " " + " ".join(linhas).lower() + " "
    pt = sum(texto.count(w) for w in _STOP_PT)
    en = sum(texto.count(w) for w in _STOP_EN)
    return "pt" if pt >= en else "en"


def eh_titulo(linha: str) -> bool:
    """Linha-título do documento, sem distinguir maiúsculas e ignorando símbolos soltos no início.
    O que sobra na linha não pode começar em minúscula ("Fato Relevante divulgado em..." é texto, não título)."""
    base = re.sub(r"^[^\w]+", "", linha)
    baixa = base.casefold()
    for titulo in TITULOS:
        if baixa.startswith(titulo):
            resto = base[len(titulo):].strip()
            if not resto or not resto[0].islower():
                return True
    return False


def limites_do_corpo(linhas: list[str]) -> tuple[int, int]:
    """Índices [ini, fim) das linhas do corpo: tira cabeçalho (até o título + subtítulos) e rodapé
    (a partir da linha 'Cidade, data'). Sem linha-título: corpo começa na primeira linha (A13)."""
    i_titulo = next((i for i, linha in enumerate(linhas[:JANELA_TITULO]) if eh_titulo(linha)), -1)
    ini = 0
    if i_titulo >= 0:
        ini = i_titulo + 1
        largura = max(len(linha) for linha in linhas)
        curtas = 0
        while ini < len(linhas):
            linha = linhas[ini]
            if linha.isupper():
                ini += 1
            elif (curtas < MAX_SUBTITULOS_CURTOS and len(linha) < FRACAO_SUBTITULO * largura
                  and linha[-1] not in ".!?;:,"):
                ini += 1
                curtas += 1
            else:
                break
    fim = next((i for i in range(ini, len(linhas)) if RODAPE.match(linhas[i])), len(linhas))
    return ini, fim


def _celula_numerica(linha: str) -> bool:
    return bool(_CELULA_NUMERICA.match(linha))


def blocos_tabulares(linhas: list[str], ini: int, fim: int) -> list[tuple[int, int]]:
    """Blocos [a, b) de tabela dentro do corpo: sequência de linhas curtas (células) com muitos números,
    mais a linha de título da tabela logo acima ("Limites de ... (%)"), se houver."""
    blocos: list[tuple[int, int]] = []
    i = ini
    while i < fim:
        if len(linhas[i]) > MAX_CARACTERES_CELULA:
            i += 1
            continue
        j = i
        while j < fim and len(linhas[j]) <= MAX_CARACTERES_CELULA:
            j += 1
        a = i
        # a última linha curta de um parágrafo ("máximo de 10,0%.") não é célula
        while a < j and not _celula_numerica(linhas[a]) and linhas[a][-1] in ".!?;":
            a += 1
        n = j - a
        numericas = sum(_celula_numerica(linhas[k]) for k in range(a, j))
        if n >= MIN_LINHAS_TABELA and numericas >= max(3, MIN_FRACAO_NUMERICA * n):
            if (a > ini and (not blocos or blocos[-1][1] <= a - 1)
                    and len(linhas[a - 1]) <= MAX_CARACTERES_TITULO_TABELA
                    and linhas[a - 1][-1] not in ".!?;,:"
                    and not _celula_numerica(linhas[a - 1])):
                a -= 1  # título da tabela
            blocos.append((a, j))
        i = j
    return blocos


def _limpar(palavra: str) -> str:
    return palavra.lstrip(_ABRE_FECHA).rstrip(_FECHA)


def _nao_e_fim_de_sentenca(palavra: str, seguinte: str) -> bool:
    """`palavra` é o último token antes do ponto (sem ele); `seguinte` é a palavra depois do ponto.
    Regras estruturais: sigla com pontos (S.A., U.S.), inicial sozinha (S. Paulo), abreviação da lista."""
    p = _limpar(palavra)
    if p.lower() in ABREVIACOES or _SIGLA_COM_PONTOS.match(p):
        return True
    if len(p) == 1 and p.isalpha() and p.isupper():
        return _limpar(seguinte).lower() not in INICIOS_DE_SENTENCA
    return False


def cortes_de_sentenca(corpo: str) -> list[tuple[int, int]]:
    """Fronteiras de sentença: ponto/!/? + espaço + maiúscula, exceto abreviações, siglas e iniciais.
    Numeração de lista ("...comunica que: 2. O Conselho") não encerra a sentença anterior: a sentença nova
    começa no número. Erra para o lado de NÃO cortar quando há dúvida estrutural (juntar duas sentenças é
    menos grave que partir uma no meio)."""
    cortes, inicio = [], 0
    for m in _FIM_DE_SENTENCA.finditer(corpo):
        if m.start() < inicio:
            continue  # o ponto já ficou para trás de um corte anterior
        trecho = corpo[inicio:m.start() + 1]
        palavras = trecho.split()
        palavra = palavras[-1].rstrip(".!?")
        seguinte = corpo[m.end():].split(" ", 1)[0]
        if m.group(1) == "." and _MARCADOR_DE_LISTA.match(palavra):
            anterior = palavras[-2] if len(palavras) > 1 else None
            if anterior is None:
                continue  # o marcador abre a sentença: continua junto do texto seguinte
            if anterior[-1] in ".:;!?" or not any(c.isalpha() for c in anterior):  # "...: 2." | "...05/03/26 4."
                fim_anterior = m.start() - len(palavra)  # corta ANTES do marcador
                cortes.append((inicio, len(corpo[:fim_anterior].rstrip())))
                inicio = fim_anterior
                continue
        if m.group(1) == "." and _nao_e_fim_de_sentenca(palavra, seguinte):
            continue
        cortes.append((inicio, m.start() + 1))
        inicio = m.end()
    if inicio < len(corpo):
        cortes.append((inicio, len(corpo)))
    return cortes


def _trechos_da_pagina(linhas: list[str], ini: int, fim: int) -> list[tuple[int, int, str]]:
    """Divide o corpo em trechos consecutivos [a, b) de prosa ('sentenca') e tabelas ('tabela')."""
    trechos, atual = [], ini
    for a, b in blocos_tabulares(linhas, ini, fim):
        if a > atual:
            trechos.append((atual, a, "sentenca"))
        trechos.append((a, b, "tabela"))
        atual = b
    if atual < fim:
        trechos.append((atual, fim, "sentenca"))
    return trechos


def segmentar(paginas: list[list[str]], idioma_alvo: str = "pt") -> list[Segmento]:
    segmentos: list[Segmento] = []
    for numero, linhas in enumerate(paginas, 1):
        if not linhas or idioma(linhas) != idioma_alvo:
            continue
        texto = " ".join(linhas)
        inicios, pos = [], 0  # posição de cada linha no texto normalizado da página
        for linha in linhas:
            inicios.append(pos)
            pos += len(linha) + 1
        ini, fim = limites_do_corpo(linhas)
        n = 0
        for a, b, tipo in _trechos_da_pagina(linhas, ini, fim):
            corpo = " ".join(linhas[a:b])
            base = inicios[a]
            cortes = [(0, len(corpo))] if tipo == "tabela" else cortes_de_sentenca(corpo)
            for ca, cb in cortes:
                n += 1
                seg = Segmento(f"p{numero}.s{n}", numero, base + ca, base + cb, corpo[ca:cb], texto, tipo)
                assert seg.conferido(), f"offset inconsistente em {seg.segmento_id}"
                segmentos.append(seg)
    return segmentos
