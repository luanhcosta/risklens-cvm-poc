"""Preços ajustados e calendário de pregões, carregados uma única vez.

Fonte: `data/raw/yahoo/prices_daily_long.csv` (Yahoo via yfinance; não é a série oficial da B3). O calendário de
pregões é o conjunto de datas com cotação do benchmark (`^BVSP`): fins de semana e feriados da B3 não aparecem.
"""

from __future__ import annotations

import csv
import hashlib
import math
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
PRECOS_PADRAO = RAIZ / "data" / "raw" / "yahoo" / "prices_daily_long.csv"
BENCHMARK_PADRAO = "^BVSP"
PREGOES_POR_DIA_CORRIDO = 252 / 365


@dataclass
class BasePrecos:
    series: dict[str, dict[str, float]]          # ticker -> {data ISO: Adj Close}
    calendario: list[str]                        # pregões (datas do benchmark), em ordem
    versao: str                                  # sha256 do arquivo de preços
    fonte: str
    benchmark: str
    avisos: list[str] = field(default_factory=list)
    aberturas: dict[str, dict[str, float]] = field(default_factory=dict)        # Open ajustado (escala do Adj Close)
    volumes: dict[str, dict[str, float]] = field(default_factory=dict)          # volume financeiro bruto (Volume × Close)

    def preco(self, ticker: str, data: str) -> float | None:
        return self.series.get(ticker, {}).get(data)

    def abertura(self, ticker: str, data: str) -> float | None:
        return self.aberturas.get(ticker, {}).get(data)

    def tem_ticker(self, ticker: str) -> bool:
        return ticker in self.series


def sha256_arquivo(caminho: Path) -> str:
    digest = hashlib.sha256()
    with caminho.open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def carregar(caminho: Path = PRECOS_PADRAO, tickers: set[str] | None = None,
             benchmark: str = BENCHMARK_PADRAO, detalhado: bool = False) -> BasePrecos:
    """Lê o CSV longo uma vez, guardando só `tickers` (None = todos) e o benchmark.

    Linhas duplicadas (mesmo ticker e data) mantêm a primeira; preço ausente, não numérico ou não positivo é
    descartado. Cada ocorrência vira um aviso agregado em `avisos`. Com `detalhado`, guarda também a abertura
    ajustada (Open × Adj Close / Close, para ficar na escala do Adj Close) e o volume financeiro (Volume × Close).
    """
    caminho = Path(caminho)
    alvo = None if tickers is None else set(tickers) | {benchmark}
    series: dict[str, dict[str, float]] = {}
    aberturas: dict[str, dict[str, float]] = {}
    volumes: dict[str, dict[str, float]] = {}
    duplicadas = invalidos = 0
    with caminho.open(encoding="utf-8", newline="") as arquivo:
        leitor = csv.reader(arquivo)
        cabecalho = next(leitor)
        i_ticker, i_data, i_preco = cabecalho.index("Ticker_B3"), cabecalho.index("Date"), cabecalho.index("Adj Close")
        i_abertura, i_fechamento = cabecalho.index("Open"), cabecalho.index("Close")
        i_volume = cabecalho.index("Volume")
        for linha in leitor:
            ticker = linha[i_ticker]
            if alvo is not None and ticker not in alvo:
                continue
            try:
                preco = float(linha[i_preco])
            except (ValueError, IndexError):
                invalidos += 1
                continue
            if not math.isfinite(preco) or preco <= 0:
                invalidos += 1
                continue
            serie = series.setdefault(ticker, {})
            if linha[i_data] in serie:
                duplicadas += 1
                continue
            serie[linha[i_data]] = preco
            if detalhado:
                try:
                    abertura, fechamento = float(linha[i_abertura]), float(linha[i_fechamento])
                    if math.isfinite(abertura) and abertura > 0 and math.isfinite(fechamento) and fechamento > 0:
                        aberturas.setdefault(ticker, {})[linha[i_data]] = abertura * preco / fechamento
                    volume = float(linha[i_volume])
                    if math.isfinite(volume) and volume >= 0 and math.isfinite(fechamento):
                        volumes.setdefault(ticker, {})[linha[i_data]] = volume * fechamento
                except (ValueError, IndexError):
                    pass
    if benchmark not in series:
        raise ValueError(f"benchmark {benchmark} ausente em {caminho}")
    avisos = []
    if duplicadas:
        avisos.append(f"{duplicadas} linhas duplicadas (ticker, data) ignoradas")
    if invalidos:
        avisos.append(f"{invalidos} linhas com preço ausente ou inválido ignoradas")
    return BasePrecos(series=series, calendario=sorted(series[benchmark]), versao=sha256_arquivo(caminho),
                      fonte=str(caminho), benchmark=benchmark, avisos=avisos, aberturas=aberturas, volumes=volumes)


# ---------------------------------------------------------------------------------------------- calendário
def pregao_anterior(calendario: list[str], data: str) -> str | None:
    """Último pregão estritamente anterior a `data`."""
    i = bisect_left(calendario, data)
    return calendario[i - 1] if i > 0 else None


def n_esimo_pregao_apos(calendario: list[str], data: str, n: int) -> str | None:
    """N-ésimo pregão estritamente posterior a `data`; None se o calendário ainda não chegou lá."""
    i = bisect_right(calendario, data) + n - 1
    return calendario[i] if 0 <= i < len(calendario) else None


def dias_corridos_em_pregoes(calendario: list[str], data: str, dias: int) -> tuple[int, bool]:
    """(pregões em (data, data + dias], estimado). Se o calendário termina antes de data + dias, a parte que
    falta é estimada por 252/365 pregões por dia corrido e `estimado` vem True."""
    fim = (date.fromisoformat(data) + timedelta(days=dias)).isoformat()
    inicio = bisect_right(calendario, data)
    if calendario and fim <= calendario[-1]:
        return bisect_right(calendario, fim) - inicio, False
    conhecidos = max(0, len(calendario) - inicio)
    ultimo = calendario[-1] if calendario and calendario[-1] > data else data
    faltam = (date.fromisoformat(fim) - date.fromisoformat(ultimo)).days
    return conhecidos + round(faltam * PREGOES_POR_DIA_CORRIDO), True


def horizonte_mais_proximo(pregoes: int, horizontes: list[int]) -> int:
    """Horizonte de avaliação mais próximo de `pregoes`; empate fica com o maior (não avalia antes do prazo)."""
    return min(horizontes, key=lambda h: (abs(h - pregoes), -h))
