"""Segmentação do corpo de cada página: sentenças e tabelas, só em português.

ATENÇÃO (contrato v2.0): este módulo NÃO é mais etapa de entrada do LLM. O LLM lê o documento inteiro e cria as
evidências (ver extrator.py). Aqui ficam as ferramentas de apoio que continuam úteis:
- `tabelas_detectadas`: acha tabelas (pelo layout) e diz se a ordem de leitura do texto normal é confiável;
- `segmentar`: usado só como INSTRUMENTO DE MEDIDA (cobertura das evidências, diagnostico.py);
- `idioma_do_texto`: usado para rejeitar trechos citados em inglês.

Opera sobre as linhas normalizadas (ver extract.py); o texto do `-layout` é opcional e só serve às tabelas.
Ids estáveis: `p{pagina}.s{n}` (n conta TODAS as sentenças e tabelas do corpo da página, na ordem em que
aparecem, inclusive as descartadas por idioma: o id não depende do classificador de idioma).
Offsets são no texto normalizado da página (code points, base 0, `char_fim` exclusivo) e sempre
conferidos: texto_pagina[char_inicio:char_fim] == trecho.

Cabeçalho: a linha-título ("Fato Relevante", "Comunicado ao Mercado"...) é detectada sem distinguir
maiúsculas, nas primeiras linhas da página, ignorando símbolos soltos no início; tudo até ela, mais os
subtítulos que a seguem (caixa alta ou linhas curtas sem pontuação final, como "Março | 2025"), fica de fora.
Rodapé: a linha "Cidade, data" (aceita "São Paulo/SP," e "Brasília (DF),") e tudo depois.

Idioma: por SENTENÇA (não por página), pois há páginas com parágrafos em português e inglês intercalados.
Sentença em inglês é descartada; mista (layout em duas colunas) é mantida e marcada (`idioma = "misto"`).

Fronteira de sentença: ponto/!/? (mais aspas ou parênteses de fechamento) + espaço + maiúscula (com aspas ou
parêntese de abertura opcionais), exceto abreviações, siglas e iniciais; numeração de lista (1., 2., i., ii.)
abre a sentença seguinte em vez de fechar a anterior.

Tabelas (ex.: guidance, cronograma de pagamentos) viram UM segmento comum, com o seu `segmento_id` (o contrato de
saída não tem campo próprio para tabela: `tipo`, `layout` e `ordem_confiavel` são só internos):
- com o texto do `pdftotext -layout`: regiões de linhas alinhadas em colunas são mapeadas para as linhas do
  texto normalizado (por igualdade das células). Isso acha tabelas que a heurística não vê (cronograma de datas)
  e permite saber se a ORDEM de leitura do `trecho` é confiável: compara a sequência de células do texto normal
  com a leitura linha a linha do layout. Se diferem (rótulos depois dos números, colunas embaralhadas), o
  pipeline avisa com `texto_parcial`; o `trecho` continua literal;
- sem layout (ou região não mapeada): heurística sobre as linhas normalizadas (linhas curtas e numéricas); a
  ordem de leitura fica desconhecida (nenhum aviso).

Limites conhecidos:
- números de tabela SEM moeda/unidade junto ao número ("34,0", "4.100,0") não viram `valores`, mesmo quando
  o título da tabela traz a unidade ("(R$ Milhões)"): inferir unidade pelo título arrisca errar a escala;
- o `trecho` da tabela é o texto das células em ordem de leitura do `pdftotext` e pode vir embaralhado; só
  sabemos disso (e avisamos) quando o `-layout` alinhou a tabela, e o alinhamento em si não é entregue;
- layout em duas colunas lado a lado (PT | EN) sai intercalado linha a linha: essas sentenças ficam "mistas";
- sem linha-título reconhecida, o corpo é a página inteira (pode incluir cabeçalho);
- assinatura, contatos e avisos legais ao fim não são removidos aqui (o rotulador os descarta).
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
RODAPE = re.compile(r"^[A-ZÀ-Ú][\wÀ-ú .'/()-]+,\s+\d{1,2}\s+de\s+[A-Za-zç]+\s+de\s+\d{4}\.?$")
# Abreviações que NUNCA encerram sentença (minúsculas, sem o ponto final).
ABREVIACOES_FIXAS = frozenset({
    "art", "arts", "nº", "dr", "dra", "sr", "sra", "srs", "prof", "eng", "dep", "min", "gov", "pres", "dir", "cons",
    "cap", "ed", "vol", "ref", "obs", "tel", "fls", "pág", "págs", "p", "cf", "vs", "aprox", "ex", "exmo", "exma",
    "mr", "mrs", "ms", "st", "av",
})
# Abreviações/siglas que PODEM encerrar sentença ("...nos termos da Lei das S.A. O pagamento..."): só não
# cortam quando a palavra seguinte não abre sentença ("S.A. Brasil", "Ltda. Foo").
ABREVIACOES_TERMINAVEIS = frozenset({"s.a", "s/a", "cia", "ltda", "inc", "co", "ltd", "corp"})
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
_MARCADOR_DE_LISTA = re.compile(r"^(?:\d{1,2}|[ivxIVX]{1,4})$")  # 1. 2. | i. ii. iii. iv.
_ABRE_FECHA = "([{“\"'‘"
_FECHA = ")]}”\"'’"
_FIM_DE_SENTENCA = re.compile(r"([.!?])([”\")\]’']*)\s+(?=[“\"‘(]?[A-ZÀ-ÚÇ])")
# idioma por sentença (palavras funcionais sem ambiguidade; "a", "as", "no" ficam de fora de propósito)
_PALAVRAS_PT = frozenset("de que em do da dos das para aos com por pelo pela pelos pelas seu sua seus suas ao uma "
                         "um não foi nos nas os o e ou se é são sobre entre já mais também ainda quando".split())
_PALAVRAS_EN = frozenset("the of and to in its that for with is was has have his her their by this these pursuant "
                         "hereby on at be from an are will would which it".split())
MIN_PALAVRAS_IDIOMA = 3     # abaixo disso o idioma é indeterminado (herda o da sentença anterior)
FRACAO_INGLES = 0.75        # >= : inglês; entre 1 - FRACAO_INGLES e FRACAO_INGLES: misto
# --- regiões de tabela no texto do -layout ---
MAX_CARACTERES_CELULA_LAYOUT = 45
MIN_LINHAS_TABULARES = 2
_SEPARADOR_DE_COLUNAS = re.compile(r"\s{3,}")
MIN_COBERTURA_REGIAO = 0.8  # fração das células da região que a sequência de linhas mapeada precisa conter
MIN_LINHAS_MAPEADAS = 4


@dataclass(frozen=True)
class Segmento:
    segmento_id: str
    pagina: int
    char_inicio: int
    char_fim: int
    trecho: str
    texto_pagina: str  # texto normalizado da página (base dos offsets)
    tipo: str = "sentenca"  # sentenca | tabela
    idioma: str = "pt"      # pt | misto (sentença só em inglês é descartada)
    layout: str | None = None  # só tabela, uso interno: texto do pdftotext -layout com as colunas preservadas
    ordem_confiavel: bool | None = None  # só tabela com layout: a ordem das células do trecho bate com o layout?

    def conferido(self) -> bool:
        return self.texto_pagina[self.char_inicio:self.char_fim] == self.trecho


def idioma_do_texto(texto: str) -> str | None:
    """'pt' | 'en' | 'misto', ou None se houver poucas palavras funcionais para decidir."""
    palavras = re.findall(r"[\wÀ-ú’']+", texto.lower())
    pt = sum(p in _PALAVRAS_PT for p in palavras)
    en = sum(p in _PALAVRAS_EN for p in palavras)
    total = pt + en
    if total < MIN_PALAVRAS_IDIOMA:
        return None
    fracao_en = en / total
    if fracao_en >= FRACAO_INGLES:
        return "en"
    return "pt" if fracao_en <= 1 - FRACAO_INGLES else "misto"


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
    Abreviações fixas nunca encerram; siglas (S.A., U.S.), abreviações terminaveis (Ltda.) e iniciais soltas
    (S. Paulo) só não encerram quando a palavra seguinte não abre sentença."""
    p = _limpar(palavra)
    baixa = p.lower()
    if baixa in ABREVIACOES_FIXAS:
        return True
    ambigua = (baixa in ABREVIACOES_TERMINAVEIS or bool(_SIGLA_COM_PONTOS.match(p))
               or (len(p) == 1 and p.isalpha() and p.isupper()))
    return ambigua and _limpar(seguinte).lower() not in INICIOS_DE_SENTENCA


def cortes_de_sentenca(corpo: str) -> list[tuple[int, int]]:
    """Fronteiras de sentença: ponto/!/? + espaço + maiúscula, exceto abreviações, siglas e iniciais.
    Numeração de lista ("...comunica que: 2. O Conselho") não encerra a sentença anterior: a sentença nova
    começa no número. Erra para o lado de NÃO cortar quando há dúvida estrutural (juntar duas sentenças é
    menos grave que partir uma no meio)."""
    cortes, inicio = [], 0
    for m in _FIM_DE_SENTENCA.finditer(corpo):
        if m.start() < inicio:
            continue  # o ponto já ficou para trás de um corte anterior
        fim_corte = m.end(2)  # o corte inclui aspas/parênteses de fechamento
        trecho = corpo[inicio:m.start() + 1]
        palavras = trecho.split()
        palavra = palavras[-1].rstrip(".!?")
        seguinte = corpo[m.end():].split(" ", 1)[0]
        if m.group(1) == "." and not m.group(2) and _MARCADOR_DE_LISTA.match(palavra):
            anterior = palavras[-2] if len(palavras) > 1 else None
            if anterior is None:
                continue  # o marcador abre a sentença: continua junto do texto seguinte
            if anterior[-1] in ".:;!?" or not any(c.isalpha() for c in anterior):  # "...: 2." | "...05/03/26 4."
                fim_anterior = m.start() - len(palavra)  # corta ANTES do marcador
                cortes.append((inicio, len(corpo[:fim_anterior].rstrip())))
                inicio = fim_anterior
                continue
        if m.group(1) == "." and not m.group(2) and _nao_e_fim_de_sentenca(palavra, seguinte):
            continue
        cortes.append((inicio, fim_corte))
        inicio = m.end()
    if inicio < len(corpo):
        cortes.append((inicio, len(corpo)))
    return cortes


def _celulas_layout(linha: str) -> list[str]:
    return [" ".join(bloco.split()) for bloco in _SEPARADOR_DE_COLUNAS.split(linha.strip()) if bloco.strip()]


def _linha_tabular_layout(linha: str) -> bool:
    """Linha de dados de tabela no -layout: 3+ blocos separados por 3+ espaços, 2+ deles com dígitos."""
    celulas = _celulas_layout(linha)
    return len(celulas) >= 3 and sum(bool(re.search(r"\d", c)) for c in celulas) >= 2


def _linha_de_prosa_layout(linha: str) -> bool:
    texto = linha.strip()
    if not texto:
        return False
    celulas = _celulas_layout(linha)
    # prosa: célula comprida, ou linha solta que termina frase (inclui a última linha curta de um parágrafo)
    return max(len(c) for c in celulas) > MAX_CARACTERES_CELULA_LAYOUT or (
        len(celulas) == 1 and texto[-1] in ".!?" and len(texto) >= 8)


def _texto_da_regiao(grupo: list[str]) -> str:
    """Região do -layout sem linhas vazias nas pontas, sem recuo comum e com no máximo 1 linha vazia seguida."""
    while grupo and not grupo[0].strip():
        grupo = grupo[1:]
    while grupo and not grupo[-1].strip():
        grupo = grupo[:-1]
    recuo = min((len(l) - len(l.lstrip()) for l in grupo if l.strip()), default=0)
    saida: list[str] = []
    for linha in grupo:
        linha = linha[recuo:].rstrip()
        if linha or (saida and saida[-1]):
            saida.append(linha)
    return "\n".join(saida)


def regioes_de_tabela(texto_layout: str) -> list[str]:
    """Regiões de tabela do texto `-layout` de uma página: sequências de linhas que não são prosa e que
    contêm 2+ linhas de dados alinhadas em colunas (título e cabeçalho da tabela entram junto)."""
    linhas = texto_layout.split("\n")
    regioes, i = [], 0
    while i < len(linhas):
        if _linha_de_prosa_layout(linhas[i]):
            i += 1
            continue
        j = i
        while j < len(linhas) and not _linha_de_prosa_layout(linhas[j]):
            j += 1
        grupo = linhas[i:j]
        if sum(_linha_tabular_layout(l) for l in grupo) >= MIN_LINHAS_TABULARES:
            regioes.append(_texto_da_regiao(grupo))
        i = j
    return regioes


def ordem_de_leitura_confiavel(linhas_da_tabela: list[str], regiao_layout: str) -> bool:
    """A sequência de células do texto normal é igual à leitura linha a linha do layout?
    (Tenda p1: sim. Tenda p2, com 'Atual*' e 'Consolidado' depois dos números, e a tabela de datas da BB: não.)"""
    normal = [" ".join(l.split()) for l in linhas_da_tabela]
    layout = [c for l in regiao_layout.split("\n") for c in _celulas_layout(l)]
    return normal == layout


def _mapear_regiao(linhas: list[str], ini: int, fim: int, regiao: str,
                   ocupadas: list[tuple[int, int]]) -> tuple[int, int] | None:
    """Acha, entre as linhas normalizadas do corpo, a sequência contígua cujas linhas são células da região
    do layout. Devolve [a, b) ou None se nenhuma sequência cobrir o bastante da região."""
    celulas = {c for l in regiao.split("\n") for c in _celulas_layout(l)}
    if len(celulas) < MIN_LINHAS_MAPEADAS:
        return None
    marcadas = [" ".join(linhas[k].split()) in celulas for k in range(ini, fim)]
    melhor, i = None, 0
    while i < len(marcadas):
        if not marcadas[i]:
            i += 1
            continue
        j = i
        while j < len(marcadas) and marcadas[j]:
            j += 1
        a, b = ini + i, ini + j
        cobertura = len({" ".join(linhas[k].split()) for k in range(a, b)} & celulas) / len(celulas)
        livre = all(b <= oa or a >= ob for oa, ob in ocupadas)
        if b - a >= MIN_LINHAS_MAPEADAS and cobertura >= MIN_COBERTURA_REGIAO and livre:
            if melhor is None or cobertura > melhor[0]:
                melhor = (cobertura, a, b)
        i = j
    return (melhor[1], melhor[2]) if melhor else None


def _trechos_da_pagina(linhas: list[str], ini: int, fim: int,
                       texto_layout: str | None = None) -> list[tuple[int, int, str, str | None]]:
    """Divide o corpo em trechos consecutivos [a, b) de prosa ('sentenca') e tabelas ('tabela', com o
    texto de layout quando houver). Tabelas mapeadas pelo layout têm prioridade sobre a heurística."""
    tabelas: list[tuple[int, int, str | None]] = []
    ocupadas: list[tuple[int, int]] = []
    if texto_layout:
        for regiao in regioes_de_tabela(texto_layout):
            achado = _mapear_regiao(linhas, ini, fim, regiao, ocupadas)
            if achado:
                tabelas.append((achado[0], achado[1], regiao))
                ocupadas.append(achado)
    for a, b in blocos_tabulares(linhas, ini, fim):
        if all(b <= oa or a >= ob for oa, ob in ocupadas):
            tabelas.append((a, b, None))
    trechos, atual = [], ini
    for a, b, layout in sorted(tabelas):
        if a > atual:
            trechos.append((atual, a, "sentenca", None))
        trechos.append((a, b, "tabela", layout))
        atual = b
    if atual < fim:
        trechos.append((atual, fim, "sentenca", None))
    return trechos


def segmentar(paginas: list[list[str]], idioma_alvo: str = "pt",
              paginas_layout: list[str] | None = None) -> list[Segmento]:
    """`paginas_layout[i]` é o texto `pdftotext -layout` da página i+1 (opcional)."""
    segmentos: list[Segmento] = []
    for numero, linhas in enumerate(paginas, 1):
        if not linhas:
            continue
        texto = " ".join(linhas)
        inicios, pos = [], 0  # posição de cada linha no texto normalizado da página
        for linha in linhas:
            inicios.append(pos)
            pos += len(linha) + 1
        ini, fim = limites_do_corpo(linhas)
        layout_pagina = paginas_layout[numero - 1] if paginas_layout and numero <= len(paginas_layout) else None
        n = 0
        # idioma inicial (para sentenças/tabelas sem palavras suficientes): o da página, se for claro
        da_pagina = idioma_do_texto(texto)
        ultimo_idioma = da_pagina if da_pagina in ("pt", "en") else idioma_alvo
        for a, b, tipo, layout in _trechos_da_pagina(linhas, ini, fim, layout_pagina):
            corpo = " ".join(linhas[a:b])
            base = inicios[a]
            cortes = [(0, len(corpo))] if tipo == "tabela" else cortes_de_sentenca(corpo)
            for ca, cb in cortes:
                n += 1
                lingua = idioma_do_texto(corpo[ca:cb]) or ultimo_idioma  # indeterminado: herda da anterior
                ultimo_idioma = lingua if lingua != "misto" else ultimo_idioma
                if lingua not in (idioma_alvo, "misto"):
                    continue  # o id (n) já foi consumido: ele não depende do classificador de idioma
                ordem = ordem_de_leitura_confiavel(linhas[a:b], layout) if (tipo == "tabela" and layout) else None
                seg = Segmento(f"p{numero}.s{n}", numero, base + ca, base + cb, corpo[ca:cb], texto, tipo,
                               "misto" if lingua == "misto" else idioma_alvo, layout, ordem)
                assert seg.conferido(), f"offset inconsistente em {seg.segmento_id}"
                segmentos.append(seg)
    return segmentos


def tabelas_detectadas(paginas: list[list[str]], paginas_layout: list[str] | None = None) -> list[dict]:
    """Tabelas do corpo de cada página, com os offsets no texto normalizado, o texto alinhado do `-layout` (se
    houver) e se a ordem de leitura do texto normal é confiável (`None` = desconhecida, sem layout)."""
    saida = []
    for numero, linhas in enumerate(paginas, 1):
        if not linhas:
            continue
        inicios, pos = [], 0
        for linha in linhas:
            inicios.append(pos)
            pos += len(linha) + 1
        ini, fim = limites_do_corpo(linhas)
        layout_pagina = paginas_layout[numero - 1] if paginas_layout and numero <= len(paginas_layout) else None
        for a, b, tipo, layout in _trechos_da_pagina(linhas, ini, fim, layout_pagina):
            if tipo != "tabela":
                continue
            saida.append({"pagina": numero, "char_inicio": inicios[a], "char_fim": inicios[b - 1] + len(linhas[b - 1]),
                          "layout": layout,
                          "ordem_confiavel": ordem_de_leitura_confiavel(linhas[a:b], layout) if layout else None})
    return saida
