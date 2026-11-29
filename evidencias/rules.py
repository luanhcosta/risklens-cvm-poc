"""Regras de código (sem LLM): valores, datas, lacunas e avisos.

Tudo aqui é determinístico e derivado do texto do trecho. Não corrige erro do emissor
(ex.: 'US$ 270 milhões … para R$ 493 milhões'): checagem de moeda é do verificador.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
         "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]

# ordem do contrato (seção 4): é a ordem em que as lacunas são listadas
ORDEM_LACUNAS = ["sem_valor_financeiro", "sem_quantificacao", "sem_prazo_ou_duracao",
                 "sem_impacto_declarado", "sem_mitigacao", "sem_condicao_ou_incerteza"]
LACUNA_POR_PAPEL = {"quantificacao": "sem_quantificacao", "prazo": "sem_prazo_ou_duracao",
                    "impacto_declarado": "sem_impacto_declarado", "mitigacao": "sem_mitigacao",
                    "condicao_ou_incerteza": "sem_condicao_ou_incerteza"}

_ESCALA = {"mil": 10**3, "milhão": 10**6, "milhões": 10**6, "bilhão": 10**9, "bilhões": 10**9,
           "trilhão": 10**12, "trilhões": 10**12}
_NUM = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?"          # 1.234,56 | 865 | 1,5 (sem o ponto final da frase)
_ESC = "milhões|milhão|bilhões|bilhão|trilhões|trilhão|mil"  # a ordem importa: 'mil' por último
_RE_SIMBOLO = re.compile(rf"(?P<moeda>US\$|R\$)\s?(?P<num>{_NUM})(?:\s+(?P<esc>{_ESC})\b)?", re.I)
_RE_EXTENSO = re.compile(rf"(?P<num>{_NUM})\s+(?P<esc>{_ESC})\s+de\s+(?P<moeda>reais|dólares)\b", re.I)
_RE_PERCENTUAL = re.compile(r"(?P<num>\d+(?:,\d+)?)\s?%")

_QUALIFICADORES = [
    ("ate", re.compile(r"\baté\s*$", re.I)),
    ("aprox", re.compile(r"(aproximadamente|cerca de|em torno de)\s*$", re.I)),
    ("mais_de", re.compile(r"(mais de|superior a|acima de)\s*$", re.I)),
    ("menos_de", re.compile(r"(menos de|inferior a|abaixo de)\s*$", re.I)),
]
_JANELA_QUALIFICADOR = 22  # caracteres olhados antes do número

_RE_DATA = re.compile(rf"\b(\d{{1,2}})[º°o]?\s+de\s+({'|'.join(MESES)})\s+de\s+(\d{{4}})", re.I)
_RE_DATA_DE_NORMA = re.compile(r"n[ºo°]\s*[\d.]+(?:/\d+)?,\s+de\s*$")  # "Lei nº 6.404, de 15 de dezembro de 1976"


def _numero(valor: Decimal) -> int | float:
    return int(valor) if valor == valor.to_integral_value() else float(valor)


def _decimal(texto: str) -> Decimal:
    return Decimal(texto.replace(".", "").replace(",", "."))


@dataclass
class _Item:
    inicio: int
    fim: int
    tipo: str            # monetario | percentual
    moeda: str | None    # USD | BRL | None
    numero: Decimal
    escala: int | None   # multiplicador explícito (milhões...) ou None


def _itens(trecho: str) -> list[_Item]:
    itens: list[_Item] = []
    for m in _RE_SIMBOLO.finditer(trecho):
        escala = _ESCALA[m["esc"].lower()] if m["esc"] else None
        itens.append(_Item(m.start(), m.end(), "monetario", "USD" if m["moeda"].upper() == "US$" else "BRL",
                           _decimal(m["num"]), escala))
    for m in _RE_EXTENSO.finditer(trecho):
        if any(m.start() < i.fim and i.inicio < m.end() for i in itens):
            continue  # já capturado pela forma com símbolo
        itens.append(_Item(m.start(), m.end(), "monetario", "BRL" if m["moeda"].lower() == "reais" else "USD",
                           _decimal(m["num"]), _ESCALA[m["esc"].lower()]))
    for m in _RE_PERCENTUAL.finditer(trecho):
        itens.append(_Item(m.start(), m.end(), "percentual", None, _decimal(m["num"]), None))
    return sorted(itens, key=lambda i: i.inicio)


def _valor_absoluto(item: _Item, escala: int | None) -> Decimal:
    return item.numero * (escala or 1)


_PAR = r"(?:\s*\([^)]{0,80}\))?"  # extenso entre parênteses logo após o número: "34,0% (trinta e quatro por cento)"
_PREFIXO_ENTRE = re.compile(r"\bentre\s+(?:o\s+)?(?:mínimo\s+de\s+)?$", re.I)
_PREFIXO_DE = re.compile(r"\bde\s*$", re.I)
_PREFIXO_MINIMO = re.compile(r"\bmínimo\s+de\s*$", re.I)
_SEP_E = re.compile(rf"{_PAR}\s+e\s+(?:o\s+)?(?:máximo\s+de\s+)?", re.I)
_SEP_A = re.compile(rf"{_PAR}\s+(?:a|até)\s+", re.I)
_SEP_MAXIMO = re.compile(rf"{_PAR}\s+e\s+(?:o\s+)?máximo\s+de\s+", re.I)
_JANELA_PREFIXO_FAIXA = 30


def _eh_faixa(trecho: str, a: _Item, b: _Item) -> bool:
    """Faixa entre dois itens do mesmo tipo e moeda, nas formas:
    'entre X e Y' (aceita 'entre o mínimo de X e o máximo de Y'), 'de X a Y' / 'de X até Y' e
    'mínimo de X e máximo de Y'. O extenso entre parênteses depois de X é tolerado. Só regex, sem LLM."""
    if (a.tipo, a.moeda) != (b.tipo, b.moeda):
        return False
    separador = trecho[a.fim:b.inicio]
    antes = trecho[max(0, a.inicio - _JANELA_PREFIXO_FAIXA):a.inicio]
    return bool(
        (_PREFIXO_ENTRE.search(antes) and _SEP_E.fullmatch(separador))
        or (_PREFIXO_DE.search(antes) and _SEP_A.fullmatch(separador))
        or (_PREFIXO_MINIMO.search(antes) and _SEP_MAXIMO.fullmatch(separador))
    )


def extrair_valores(trecho: str) -> list[dict]:
    """Valores monetários e percentuais do trecho, em ordem de aparição."""
    itens = _itens(trecho)
    saida: list[dict] = []
    i = 0
    while i < len(itens):
        item = itens[i]
        proximo = itens[i + 1] if i + 1 < len(itens) else None
        if proximo is not None and _eh_faixa(trecho, item, proximo):
            # "entre R$ 10 e R$ 20 milhões": a escala do 2º vale para o 1º quando o 1º não tem
            escala_a = item.escala if item.escala is not None else proximo.escala
            minimo, maximo = sorted([_valor_absoluto(item, escala_a), _valor_absoluto(proximo, proximo.escala)])
            saida.append({"texto": trecho[item.inicio:proximo.fim], "tipo": item.tipo, "numero": _numero(minimo),
                          "moeda": item.moeda, "qualificador": "faixa", "numero_max": _numero(maximo)})
            i += 2
            continue
        antes = trecho[max(0, item.inicio - _JANELA_QUALIFICADOR):item.inicio]
        qualificador = next((nome for nome, rx in _QUALIFICADORES if rx.search(antes)), "exato")
        saida.append({"texto": trecho[item.inicio:item.fim], "tipo": item.tipo,
                      "numero": _numero(_valor_absoluto(item, item.escala)), "moeda": item.moeda,
                      "qualificador": qualificador})
        i += 1
    return saida


def extrair_datas(trecho: str, data_corte: str) -> list[dict]:
    """Datas por extenso ('30 de junho de 2025'). Datas de citação de norma são ignoradas."""
    saida = []
    for m in _RE_DATA.finditer(trecho):
        if _RE_DATA_DE_NORMA.search(trecho[max(0, m.start() - 30):m.start()]):
            continue
        mes = MESES.index(m.group(2).lower()) + 1
        try:
            iso = date(int(m.group(3)), mes, int(m.group(1))).isoformat()
        except ValueError:
            continue  # ex.: 31 de fevereiro
        saida.append({"texto": m.group(0), "iso": iso, "posterior_ao_corte": iso > data_corte})
    return saida


def derivar_lacunas(evidencias: list[dict], *, usar_papeis: bool = True) -> list[str]:
    """Lacunas da seção 5 do contrato. Com usar_papeis=False (baseline sem LLM, os papéis não
    são informativos) só `sem_valor_financeiro` é derivada."""
    lacunas = set()
    if not any(v["tipo"] == "monetario" for ev in evidencias for v in ev["valores"]):
        lacunas.add("sem_valor_financeiro")
    if usar_papeis:
        papeis = {p for ev in evidencias for p in ev["papeis"]}
        lacunas |= {lac for papel, lac in LACUNA_POR_PAPEL.items() if papel not in papeis}
    return [lac for lac in ORDEM_LACUNAS if lac in lacunas]


def derivar_avisos(evidencias: list[dict], data_corte: str) -> list[dict]:
    """Um aviso por data posterior ao corte citada nos TRECHOS de cada evidência (e não só as que a descrição
    menciona: a data futura não é removida nem some porque a descrição não a repetiu)."""
    avisos = []
    for ev in evidencias:
        vistas = set()
        for seg in ev["segmentos"]:
            for d in extrair_datas(seg["trecho"], data_corte):
                if d["posterior_ao_corte"] and d["iso"] not in vistas:
                    vistas.add(d["iso"])
                    avisos.append({"codigo": "data_citada_posterior_ao_corte", "evidencia": ev["id"],
                                   "detalhe": f"{d['iso']} > data_corte {data_corte}"})
    return avisos


# ---------------------------------------------------------------------------------------------------------
# Descrição da evidência (texto do LLM) x trechos literais: tudo que a descrição afirma em número ou data
# precisa existir nos trechos citados. A descrição só reformula; não cria número.
# ---------------------------------------------------------------------------------------------------------
_RE_TOKEN_NUMERO = re.compile(r"\d+(?:[.,]\d+)*")


def tokens_numericos(texto: str) -> list[str]:
    return _RE_TOKEN_NUMERO.findall(texto)


def _regex_token(token: str) -> re.Pattern:
    return re.compile(r"(?<![\d.,])" + re.escape(token) + r"(?!\d|[.,]\d)")


def contem_numero(texto: str, token: str) -> bool:
    """O número (token inteiro, não pedaço de outro) aparece literalmente no texto."""
    return bool(_regex_token(token).search(texto))


def conferir_descricao(descricao: str, textos: list[str]) -> list[str]:
    """Problemas da descrição: números ou datas que não aparecem nos trechos citados. Lista vazia = ok."""
    junto = " ".join(textos)
    problemas = [f"o número {tok!r} da descrição não aparece nos trechos citados"
                 for tok in dict.fromkeys(tokens_numericos(descricao)) if not _regex_token(tok).search(junto)]
    for d in extrair_datas(descricao, "9999-12-31"):
        if d["texto"].casefold() not in junto.casefold():
            problemas.append(f"a data {d['texto']!r} da descrição não aparece nos trechos citados")
    return problemas


def _chave_valor(v: dict) -> tuple:
    return (v["tipo"], v["moeda"], v["numero"], v.get("numero_max"))


def _achar_literal(textos: list[str], tokens: list[str]) -> tuple[int, str] | None:
    """Primeiro segmento que contém os números (em ordem) como texto literal; devolve (índice, trecho literal)."""
    for i, texto in enumerate(textos):
        pos, spans = 0, []
        for tok in tokens:
            m = _regex_token(tok).search(texto, pos)
            if not m:
                break
            spans.append(m.span())
            pos = m.end()
        else:
            return i, texto[spans[0][0]:spans[-1][1]]
    return None


def valores_da_evidencia(descricao: str, textos: list[str]) -> list[dict]:
    """`valores` da evidência = o que a DESCRIÇÃO menciona e o CÓDIGO confirma nos trechos.

    - `explicito = True`: o valor foi lido do trecho por regex, com moeda ou % colados ao número ("R$ 4.100,0");
    - `explicito = False`: número nu de tabela ("36,6") cujo tipo e unidade vêm da LEITURA da descrição; o número
      existe literalmente no trecho (`texto` é o literal), mas a unidade é leitura do LLM.
    `segmento` é o índice, em `segmentos`, do trecho que confirma.
    """
    candidatos = [(i, v) for i, t in enumerate(textos) for v in extrair_valores(t)]
    saida, vistos = [], set()
    for vd in extrair_valores(descricao):
        achado = next(((i, v) for i, v in candidatos if _chave_valor(v) == _chave_valor(vd)), None)
        if achado:
            i, v = achado
            item = {**v, "segmento": i, "explicito": True}
        else:
            lit = _achar_literal(textos, tokens_numericos(vd["texto"]))
            if not lit:
                continue  # sem confirmação literal: não entra (a descrição já foi conferida; aqui é só rede de proteção)
            i, literal = lit
            item = {k: vd[k] for k in ("tipo", "numero", "moeda", "qualificador") if k in vd}
            if "numero_max" in vd:
                item["numero_max"] = vd["numero_max"]
            item = {"texto": literal, **item, "segmento": i, "explicito": False}
        chave = (item["segmento"], item["texto"], item["explicito"])
        if chave not in vistos:
            vistos.add(chave)
            saida.append(item)
    return saida


def datas_da_evidencia(descricao: str, textos: list[str], data_corte: str) -> list[dict]:
    """`datas` da evidência = datas dos trechos (por código) cujo texto a descrição repete."""
    desc = descricao.casefold()
    saida, vistas = [], set()
    for i, texto in enumerate(textos):
        for d in extrair_datas(texto, data_corte):
            if d["texto"].casefold() in desc and d["iso"] not in vistas:
                vistas.add(d["iso"])
                saida.append({**d, "segmento": i})
    return saida
