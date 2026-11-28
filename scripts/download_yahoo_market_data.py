#!/usr/bin/env python3
"""Baixa histórico Yahoo para todo o universo de tickers publicado no FCA.

O Yahoo é uma fonte operacional complementar. Para a base oficial de mercado,
o projeto continua exigindo os arquivos COTAHIST obtidos nos canais da B3.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import yfinance as yf


PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CDA_DIR = PROJECT_DIR / "data" / "raw" / "cvm" / "cda"
DEFAULT_FCA_DIR = PROJECT_DIR / "data" / "raw" / "cvm" / "fca"
DEFAULT_OUTPUT_DIR = PROJECT_DIR / "data" / "raw" / "yahoo"
BENCHMARKS = ["^BVSP"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Baixa OHLCV, proventos e desdobramentos para o RiskLens."
    )
    parser.add_argument(
        "--universe-source",
        choices=("fca", "cda"),
        default="fca",
        help="fca baixa todos os tickers históricos; cda ordena por exposição.",
    )
    parser.add_argument("--period", default="max", help="Período Yahoo; use 'max' para todo o histórico.")
    parser.add_argument("--start", help="Alternativa a --period, no formato AAAA-MM-DD.")
    parser.add_argument(
        "--end",
        default=None,
        help="Data final exclusiva, no formato AAAA-MM-DD.",
    )
    parser.add_argument("--limit", type=int, default=0, help="0 significa sem limite.")
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--cda-dir", type=Path, default=DEFAULT_CDA_DIR)
    parser.add_argument("--fca-dir", type=Path, default=DEFAULT_FCA_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser.parse_args()


def latest_cda_archive(cda_dir: Path) -> tuple[Path, str]:
    archives = sorted(cda_dir.glob("cda_fi_*.zip"))
    if not archives:
        raise FileNotFoundError(f"Nenhum arquivo CDA encontrado em {cda_dir}")
    archive = archives[-1]
    match = re.search(r"(\d{6})", archive.name)
    if not match:
        raise ValueError(f"Competência não identificada em {archive.name}")
    return archive, match.group(1)


def build_cda_universe(archive: Path, competence: str, limit: int) -> list[dict[str, object]]:
    member = f"cda_fi_BLC_4_{competence}.csv"
    market_value: dict[str, float] = defaultdict(float)
    positions: dict[str, int] = defaultdict(int)
    funds: dict[str, set[str]] = defaultdict(set)
    asset_types: dict[str, set[str]] = defaultdict(set)

    with zipfile.ZipFile(archive) as zf:
        if member not in zf.namelist():
            raise FileNotFoundError(f"{member} não encontrado em {archive}")
        with zf.open(member) as raw:
            text = io.TextIOWrapper(raw, encoding="cp1252", newline="")
            for row in csv.DictReader(text, delimiter=";"):
                ticker = (row.get("CD_ATIVO") or "").strip().upper()
                asset_type = (row.get("TP_ATIVO") or "").strip()
                if not re.fullmatch(r"[A-Z]{4}[0-9]{1,2}", ticker):
                    continue
                asset_type_lower = asset_type.lower()
                if "ação" not in asset_type_lower and "unit" not in asset_type_lower:
                    continue
                try:
                    value = float((row.get("VL_MERC_POS_FINAL") or "0").replace(",", "."))
                except ValueError:
                    continue
                if not math.isfinite(value) or value <= 0:
                    continue
                market_value[ticker] += value
                positions[ticker] += 1
                funds[ticker].add((row.get("CNPJ_FUNDO_CLASSE") or "").strip())
                asset_types[ticker].add(asset_type)

    ranked = sorted(market_value, key=market_value.get, reverse=True)
    if limit > 0:
        ranked = ranked[:limit]
    return [
        {
            "rank_cda": rank,
            "ticker_b3": ticker,
            "ticker_yahoo": f"{ticker}.SA",
            "cda_competence": competence,
            "aggregate_market_value_brl": market_value[ticker],
            "position_count": positions[ticker],
            "fund_count": len(funds[ticker] - {""}),
            "asset_types": " | ".join(sorted(asset_types[ticker])),
        }
        for rank, ticker in enumerate(ranked, start=1)
    ]


def build_fca_universe(fca_dir: Path, limit: int) -> list[dict[str, object]]:
    securities: dict[str, dict[str, object]] = {}
    archives = sorted(fca_dir.glob("fca_cia_aberta_*.zip"))
    if not archives:
        raise FileNotFoundError(f"Nenhum arquivo FCA encontrado em {fca_dir}")

    for archive_path in archives:
        with zipfile.ZipFile(archive_path) as zf:
            members = [
                name
                for name in zf.namelist()
                if "valor_mobiliario" in name and name.lower().endswith(".csv")
            ]
            for member in members:
                with zf.open(member) as raw:
                    text = io.TextIOWrapper(raw, encoding="cp1252", errors="replace", newline="")
                    for row in csv.DictReader(text, delimiter=";"):
                        ticker = (row.get("Codigo_Negociacao") or "").strip().upper()
                        if not re.fullmatch(r"[A-Z]{4}[0-9]{1,2}", ticker):
                            continue
                        reference_date = (row.get("Data_Referencia") or "").strip()
                        current = securities.get(ticker)
                        if current and str(current["last_fca_reference"]) > reference_date:
                            continue
                        securities[ticker] = {
                            "rank_cda": None,
                            "ticker_b3": ticker,
                            "ticker_yahoo": f"{ticker}.SA",
                            "cda_competence": None,
                            "aggregate_market_value_brl": None,
                            "position_count": None,
                            "fund_count": None,
                            "asset_types": (row.get("Valor_Mobiliario") or "").strip(),
                            "company_cnpj": (row.get("CNPJ_Companhia") or "").strip(),
                            "company_name": (row.get("Nome_Empresarial") or "").strip(),
                            "first_trading_date": (row.get("Data_Inicio_Negociacao") or "").strip(),
                            "last_trading_date": (row.get("Data_Fim_Negociacao") or "").strip(),
                            "last_fca_reference": reference_date,
                        }

    universe = [securities[ticker] for ticker in sorted(securities)]
    return universe[:limit] if limit > 0 else universe


def normalize_frame(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    frame = frame.copy()
    frame = frame.dropna(how="all")
    if frame.empty:
        return frame

    frame.index = pd.to_datetime(frame.index)
    if getattr(frame.index, "tz", None) is not None:
        frame.index = frame.index.tz_localize(None)
    frame.index = frame.index.normalize()
    frame.index.name = "Date"

    expected = [
        "Open",
        "High",
        "Low",
        "Close",
        "Adj Close",
        "Volume",
        "Dividends",
        "Stock Splits",
        "Capital Gains",
    ]
    for column in expected:
        if column not in frame.columns:
            frame[column] = pd.NA
    frame = frame[expected]
    frame.insert(0, "Ticker_Yahoo", symbol)
    frame.insert(1, "Ticker_B3", symbol.removesuffix(".SA") if symbol.endswith(".SA") else symbol)
    return frame.reset_index()


def extract_symbol_frame(downloaded: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if downloaded.empty:
        return pd.DataFrame()
    if isinstance(downloaded.columns, pd.MultiIndex):
        level_zero = downloaded.columns.get_level_values(0)
        if symbol not in level_zero:
            return pd.DataFrame()
        return downloaded[symbol]
    return downloaded


def safe_filename(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", symbol).strip("_") or "symbol"


def write_csv_atomic(frame: pd.DataFrame, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    frame.to_csv(partial, index=False, date_format="%Y-%m-%d")
    partial.replace(destination)


def main() -> int:
    args = parse_args()
    if args.batch_size < 1 or args.batch_size > 200:
        raise ValueError("--batch-size deve estar entre 1 e 200")
    if args.start:
        period = None
        end = args.end or (date.today() + timedelta(days=1)).isoformat()
    else:
        period = args.period
        end = None

    archive: Path | None = None
    competence: str | None = None
    if args.universe_source == "cda":
        archive, competence = latest_cda_archive(args.cda_dir)
        universe = build_cda_universe(archive, competence, args.limit)
    else:
        universe = build_fca_universe(args.fca_dir, args.limit)

    equity_symbols = [str(row["ticker_yahoo"]) for row in universe]
    requested_symbols = equity_symbols + BENCHMARKS
    print(f"Fonte do universo: {args.universe_source}")
    if archive:
        print(f"CDA: {archive.name}")
    print(f"Símbolos solicitados: {len(requested_symbols)}")

    prices_dir = args.output_dir / "prices"
    long_frames: list[pd.DataFrame] = []
    coverage: dict[str, dict[str, object]] = {}
    for batch_start in range(0, len(requested_symbols), args.batch_size):
        batch = requested_symbols[batch_start : batch_start + args.batch_size]
        kwargs: dict[str, object] = {
            "tickers": batch,
            "interval": "1d",
            "group_by": "ticker",
            "auto_adjust": False,
            "actions": True,
            "repair": False,
            "threads": True,
            "progress": False,
            "timeout": 30,
        }
        if period:
            kwargs["period"] = period
        else:
            kwargs["start"] = args.start
            kwargs["end"] = end
        downloaded = yf.download(**kwargs)

        for symbol in batch:
            normalized = normalize_frame(extract_symbol_frame(downloaded, symbol), symbol)
            if normalized.empty or normalized["Close"].dropna().empty:
                coverage[symbol] = {
                    "status": "missing",
                    "row_count": 0,
                    "first_date": None,
                    "last_date": None,
                }
                print(f"SEM DADOS: {symbol}", file=sys.stderr)
                continue

            destination = prices_dir / f"{safe_filename(symbol)}.csv"
            write_csv_atomic(normalized, destination)
            long_frames.append(normalized)
            valid_close = normalized.loc[normalized["Close"].notna(), "Date"]
            coverage[symbol] = {
                "status": "downloaded",
                "row_count": int(len(normalized)),
                "first_date": valid_close.min().date().isoformat(),
                "last_date": valid_close.max().date().isoformat(),
            }

    if not long_frames:
        raise RuntimeError("O Yahoo Finance não retornou dados para nenhum símbolo.")

    long_data = pd.concat(long_frames, ignore_index=True)
    long_data = long_data.sort_values(["Ticker_Yahoo", "Date"])
    write_csv_atomic(long_data, args.output_dir / "prices_daily_long.csv")

    universe_rows: list[dict[str, object]] = []
    for row in universe:
        symbol = str(row["ticker_yahoo"])
        universe_rows.append({**row, **coverage.get(symbol, {})})
    for benchmark in BENCHMARKS:
        universe_rows.append(
            {
                "rank_cda": None,
                "ticker_b3": benchmark,
                "ticker_yahoo": benchmark,
                "cda_competence": competence,
                "aggregate_market_value_brl": None,
                "position_count": None,
                "fund_count": None,
                "asset_types": "Benchmark de mercado",
                **coverage.get(benchmark, {}),
            }
        )
    universe_frame = pd.DataFrame(universe_rows)
    write_csv_atomic(universe_frame, args.output_dir / "universe.csv")

    downloaded_count = sum(item["status"] == "downloaded" for item in coverage.values())
    metadata = {
        "source": "Yahoo Finance via yfinance",
        "source_url": "https://finance.yahoo.com/",
        "library": "yfinance",
        "library_version": yf.__version__,
        "downloaded_at_utc": datetime.now(timezone.utc).isoformat(),
        "universe_source": args.universe_source,
        "period": period,
        "start_inclusive": args.start,
        "end_exclusive": end,
        "interval": "1d",
        "auto_adjust": False,
        "actions": True,
        "repair": False,
        "cda_source_archive": archive.name if archive else None,
        "cda_competence": competence,
        "requested_symbol_count": len(requested_symbols),
        "downloaded_symbol_count": downloaded_count,
        "missing_symbols": [symbol for symbol, item in coverage.items() if item["status"] == "missing"],
        "symbols": requested_symbols,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    metadata_path = args.output_dir / "collection_metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Símbolos com dados: {downloaded_count}/{len(requested_symbols)}")
    print(f"Linhas em formato longo: {len(long_data):,}")
    print(f"Saída: {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
