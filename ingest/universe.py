"""Universo de ativos ATIVOS e a ligação ticker -> companhia (CNPJ).

No universo operacional só entram papéis negociados recentemente. Empresas
deslistadas, incorporadas ou com código trocado ficam fora (o Yahoo não guarda o
histórico delas). Isso evita lacunas de preço, mas introduz viés de sobrevivência
em estudos históricos; ver data/SOURCES.md.

"Ativo" é evidência de mercado (último pregão recente), não o cadastro: o FCA e o
cadastro da CVM mantêm códigos já extintos e omitem códigos vigentes.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

ACTIVE_FILE = Path("yahoo") / "active_securities.csv"
ACTIVE_COLUMNS = ["ticker_b3", "ticker_yahoo", "cnpj", "company_name", "cnpj_source",
                  "first_date", "last_date"]


def normalize_cnpj(value: str | None) -> str:
    """Só dígitos (o IPE, o FCA e o cadastro usam máscaras diferentes)."""
    return re.sub(r"\D", "", value or "")


@dataclass(frozen=True)
class Issuer:
    cnpj: str
    name: str
    source: str  # fca | fca_raiz | override


def fca_ticker_map(raw_dir: Path) -> dict[str, tuple[str, str, str]]:
    """Ticker -> (cnpj, nome, data_referencia), ficando com a referência mais recente."""
    out: dict[str, tuple[str, str, str]] = {}
    for path in sorted((raw_dir / "cvm" / "fca").glob("fca_cia_aberta_*.zip")):
        with zipfile.ZipFile(path) as archive:
            members = [n for n in archive.namelist()
                       if "valor_mobiliario" in n.lower() and n.lower().endswith(".csv")]
            for member in members:
                with archive.open(member) as raw:
                    text = io.TextIOWrapper(raw, encoding="cp1252", errors="replace", newline="")
                    for record in csv.DictReader(text, delimiter=";"):
                        ticker = (record.get("Codigo_Negociacao") or "").strip().upper()
                        cnpj = normalize_cnpj(record.get("CNPJ_Companhia"))
                        if not ticker or not cnpj:
                            continue
                        ref = (record.get("Data_Referencia") or "").strip()
                        if ticker not in out or ref >= out[ticker][2]:
                            out[ticker] = (cnpj, (record.get("Nome_Empresarial") or "").strip(), ref)
    return out


def load_overrides(path: Path) -> dict[str, Issuer]:
    """config/ticker_cnpj.csv: correspondências verificadas à mão para códigos fora do FCA."""
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = [r for r in csv.DictReader(handle) if (r.get("ticker") or "").strip()]
    return {r["ticker"].strip().upper(): Issuer(normalize_cnpj(r["cnpj"]), (r.get("company_name") or "").strip(),
                                                "override") for r in rows}


def resolve_issuers(tickers: list[str], fca: dict[str, tuple[str, str, str]],
                    overrides: dict[str, Issuer]) -> dict[str, Issuer]:
    """Ordem: override explícito > código exato no FCA > raiz (4 letras) com um único CNPJ."""
    by_root: dict[str, set[tuple[str, str]]] = {}
    for ticker, (cnpj, name, _) in fca.items():
        by_root.setdefault(ticker[:4], set()).add((cnpj, name))
    out: dict[str, Issuer] = {}
    for ticker in tickers:
        if ticker in overrides:
            out[ticker] = overrides[ticker]
        elif ticker in fca:
            out[ticker] = Issuer(fca[ticker][0], fca[ticker][1], "fca")
        elif len(candidates := by_root.get(ticker[:4], set())) == 1:
            cnpj, name = next(iter(candidates))
            out[ticker] = Issuer(cnpj, name, "fca_raiz")
    return out


def write_active(raw_dir: Path, rows: list[dict]) -> Path:
    target = raw_dir / ACTIVE_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(target) + ".part")
    with part.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ACTIVE_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row.get(c, "") for c in ACTIVE_COLUMNS})
    part.replace(target)
    return target


def active_cnpjs(raw_dir: Path) -> set[str]:
    """CNPJs (só dígitos) das companhias com ao menos um papel ativo."""
    path = raw_dir / ACTIVE_FILE
    if not path.exists():
        raise FileNotFoundError(
            f"{path} não existe: rode antes `python -m ingest sync --source market_prices`")
    with path.open("r", encoding="utf-8", newline="") as handle:
        return {normalize_cnpj(r["cnpj"]) for r in csv.DictReader(handle) if normalize_cnpj(r["cnpj"])}
