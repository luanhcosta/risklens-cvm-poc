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
    """Um aviso por data citada posterior ao corte (a data não é removida)."""
    return [
        {"codigo": "data_citada_posterior_ao_corte", "evidencia": ev["segmento_id"],
         "detalhe": f"{d['iso']} > data_corte {data_corte}"}
        for ev in evidencias for d in ev["datas"] if d["posterior_ao_corte"]
    ]
