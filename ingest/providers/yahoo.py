"""Preços de mercado via Yahoo Finance (yfinance) atrás da interface PriceSource.

O Yahoo NÃO é a B3 (fonte não oficial). Trocar por um feed licenciado = outra
implementação de `PriceSource`, sem mexer no restante do sync.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from ingest.period import clamp
from ingest.providers.base import (
    Context, Item, SourcePlan, Task, resolve_end, resolve_start,
)
from ingest.universe import fca_ticker_map, load_overrides, resolve_issuers, write_active

PROJECT_DIR = Path(__file__).resolve().parents[2]

COLUMNS = [
    "Ticker_Yahoo", "Ticker_B3", "Date", "Open", "High", "Low", "Close",
    "Adj Close", "Volume", "Dividends", "Stock Splits", "Capital Gains",
]
VALUE_COLUMNS = COLUMNS[3:]
TICKER = re.compile(r"[A-Z]{4}[0-9]{1,2}")
Rows = dict[str, dict[str, str]]  # data ISO -> linha


class PriceSource(Protocol):
    def fetch(self, symbols: list[str], start: date, end_exclusive: date) -> dict[str, Rows]: ...


class YahooPriceSource:
    """Lotes pequenos para evitar bloqueio por excesso de requisições."""

    def fetch(self, symbols: list[str], start: date, end_exclusive: date) -> dict[str, Rows]:
        try:
            import yfinance as yf
        except ImportError as error:  # pragma: no cover - depende do ambiente
            raise RuntimeError("yfinance não instalado: pip install -r requirements-data.txt") from error

        frame = yf.download(
            symbols, start=start.isoformat(), end=end_exclusive.isoformat(), interval="1d",
            group_by="ticker", auto_adjust=False, actions=True, repair=False,
            threads=True, progress=False, timeout=30,
        )
        out: dict[str, Rows] = {}
        for symbol in symbols:
            sub = _extract(frame, symbol)
            out[symbol] = _rows(sub, symbol) if sub is not None else {}
        return out


def _extract(frame, symbol: str):
    if frame is None or frame.empty:
        return None
    columns = frame.columns
    if hasattr(columns, "get_level_values"):
        level = columns.get_level_values(0)
        if symbol in level:
            return frame[symbol]
        return None
    return frame


def _rows(frame, symbol: str) -> Rows:
    frame = frame.dropna(how="all")
    rows: Rows = {}
    for stamp, record in frame.iterrows():
        day = stamp.date().isoformat() if hasattr(stamp, "date") else str(stamp)[:10]
        values = {}
        for column in VALUE_COLUMNS:
            raw = record[column] if column in record.index else None
            values[column] = "" if raw is None or (isinstance(raw, float) and math.isnan(raw)) else str(raw)
        if values["Close"] == "":
            continue
        rows[day] = {
            "Ticker_Yahoo": symbol,
            "Ticker_B3": symbol.removesuffix(".SA"),
            "Date": day,
            **values,
        }
    return rows


def safe_filename(symbol: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", symbol).strip("_") or "symbol"


def read_prices(path: Path) -> Rows:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        return {row["Date"]: row for row in csv.DictReader(handle)}


def write_prices(path: Path, rows: Rows) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(path) + ".part")
    with part.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        for day in sorted(rows):
            writer.writerow({c: rows[day].get(c, "") for c in COLUMNS})
    part.replace(path)


def cda_issuers(ctx: Context, zip_path: Path) -> dict[str, float]:
    """Ticker -> valor de mercado agregado em um CDA (BLC_4). Cache por SHA-256 do arquivo."""
    rel = str(zip_path.relative_to(ctx.raw_dir))
    row = ctx.manifest.get(rel)
    sha = (row or {}).get("sha256") or ""
    key = f"universe:{rel}:{sha}"
    if sha and (cached := ctx.manifest.meta_get(key)):
        return json.loads(cached)

    comp = re.search(r"(\d{4,6})\.zip$", zip_path.name)
    member = f"cda_fi_BLC_4_{comp.group(1)}.csv" if comp else ""
    totals: dict[str, float] = {}
    with zipfile.ZipFile(zip_path) as archive:
        if member in archive.namelist():
            with archive.open(member) as raw:
                text = io.TextIOWrapper(raw, encoding="cp1252", newline="")
                for record in csv.DictReader(text, delimiter=";"):
                    ticker = (record.get("CD_ATIVO") or "").strip().upper()
                    kind = (record.get("TP_ATIVO") or "").lower()
                    if not TICKER.fullmatch(ticker) or ("ação" not in kind and "unit" not in kind):
                        continue
                    try:
                        value = float((record.get("VL_MERC_POS_FINAL") or "0").replace(",", "."))
                    except ValueError:
                        continue
                    if math.isfinite(value) and value > 0:
                        totals[ticker] = totals.get(ticker, 0.0) + value
    if sha:
        ctx.manifest.meta_set(key, json.dumps(totals))
    return totals


def fca_tickers(zip_path: Path) -> set[str]:
    """Códigos de negociação publicados no FCA, inclusive históricos."""
    tickers: set[str] = set()
    with zipfile.ZipFile(zip_path) as archive:
        members = [
            name for name in archive.namelist()
            if "valor_mobiliario" in name.lower() and name.lower().endswith(".csv")
        ]
        for member in members:
            with archive.open(member) as raw:
                text = io.TextIOWrapper(raw, encoding="cp1252", errors="replace", newline="")
                for record in csv.DictReader(text, delimiter=";"):
                    ticker = (record.get("Codigo_Negociacao") or "").strip().upper()
                    if TICKER.fullmatch(ticker):
                        tickers.add(ticker)
    return tickers


def build_universe(ctx: Context, top_n: int | None) -> tuple[list[str], int]:
    """União dos tickers de CDAs e FCAs locais. Devolve (tickers, nº de arquivos lidos)."""
    folder = ctx.raw_dir / "cvm" / "cda"
    cda_files = sorted(folder.glob("cda_fi_*.zip")) + sorted((folder / "hist").glob("cda_fi_*.zip"))
    best: dict[str, float] = {}
    for path in cda_files:
        for ticker, value in cda_issuers(ctx, path).items():
            best[ticker] = max(best.get(ticker, 0.0), value)
    ranked = sorted(best, key=best.get, reverse=True)

    fca_files = sorted((ctx.raw_dir / "cvm" / "fca").glob("fca_cia_aberta_*.zip"))
    from_fca: set[str] = set()
    for path in fca_files:
        from_fca.update(fca_tickers(path))
    # Preserva o ranking econômico do CDA e acrescenta os papéis que só aparecem no FCA.
    universe = ranked + sorted(from_fca - set(ranked))
    return (universe[:top_n] if top_n else universe), len(cda_files) + len(fca_files)


class MarketPrices:
    name = "market_prices"

    def __init__(self, price_source: PriceSource | None = None) -> None:
        self.price_source = price_source or YahooPriceSource()

    def plan(self, ctx: Context, cfg: dict, defaults: dict, cli_start: str | None,
             cli_end: str | None, since_last: bool) -> SourcePlan:
        start = resolve_start(cfg, cli_start, defaults.get("start", "2021-01"), ctx.now)
        end = resolve_end(cfg, cli_end, defaults.get("end", "today"), ctx.now)
        eff = clamp(start, end, None, None, now=ctx.now)  # sem piso: o Yahoo devolve o que existir
        item = Item(self.name, eff)
        plan = SourcePlan(self.name, [item])
        if eff.empty:
            return plan

        tickers, n_files = build_universe(ctx, cfg.get("top_n"))
        benchmarks = list(cfg.get("benchmarks", ["^BVSP"]))
        symbols = [f"{t}.SA" for t in tickers] + benchmarks
        if not tickers:
            plan.note = f"universo vazio ({n_files} arquivos CDA/FCA locais): rode cvm_cda e cvm_fca antes"
            return plan

        min_cov = float(cfg.get("min_coverage", 0.95))
        staleness = int(cfg.get("active_max_staleness_days", 15))
        overrides = PROJECT_DIR / cfg.get("ticker_cnpj_overrides", "config/ticker_cnpj.csv")

        def finalize(inner: Context) -> None:
            self._finalize(inner, symbols, tickers, benchmarks, eff, min_cov, staleness, overrides)

        # Roda mesmo sem downloads: o conjunto de ativos depende da data de hoje.
        plan.finalize = finalize

        overlap = int(cfg.get("overlap_days", 5))
        requests_by_range: dict[tuple[date, date], list[str]] = {}
        for symbol in symbols:
            for lo, hi in self._needed(ctx, symbol, eff.start, eff.end, overlap, since_last):
                requests_by_range.setdefault((lo, hi), []).append(symbol)
        if not requests_by_range:
            return plan

        batch = int(cfg.get("batch_size", 10))
        for (lo, hi), group in sorted(requests_by_range.items()):
            for i in range(0, len(group), batch):
                chunk = group[i : i + batch]
                item.tasks.append(
                    Task(f"buscar {len(chunk)} símbolos [{lo}..{hi}]",
                         self._runner(chunk, lo, hi), "novo ou incremental")
                )
        return plan

    @staticmethod
    def _needed(ctx: Context, symbol: str, start: date, end: date, overlap: int,
                since_last: bool) -> list[tuple[date, date]]:
        cov_from = ctx.manifest.meta_get(f"yahoo:{symbol}:cov_from")
        cov_to = ctx.manifest.meta_get(f"yahoo:{symbol}:cov_to")
        if not cov_from or not cov_to:
            return [(start, end)]
        cov_from_d, cov_to_d = date.fromisoformat(cov_from), date.fromisoformat(cov_to)
        out = []
        if start < cov_from_d and not since_last:
            out.append((start, cov_from_d))
        forward = cov_to_d - timedelta(days=overlap)
        if end > cov_to_d:
            out.append((max(forward, start), end))
        return out

    def _runner(self, symbols: list[str], lo: date, hi: date):
        def run(ctx: Context) -> None:
            fetched = self.price_source.fetch(symbols, lo, hi + timedelta(days=1))
            prices_dir = ctx.raw_dir / "yahoo" / "prices"
            for symbol in symbols:
                path = prices_dir / f"{safe_filename(symbol)}.csv"
                merged = read_prices(path)
                merged.update(fetched.get(symbol, {}))
                if merged:
                    write_prices(path, merged)
                # cobertura solicitada (inclusive quando o ativo ainda não existia no início)
                old_from = ctx.manifest.meta_get(f"yahoo:{symbol}:cov_from")
                old_to = ctx.manifest.meta_get(f"yahoo:{symbol}:cov_to")
                new_from = min(lo, date.fromisoformat(old_from)) if old_from else lo
                new_to = max(hi, date.fromisoformat(old_to)) if old_to else hi
                ctx.manifest.meta_set(f"yahoo:{symbol}:cov_from", new_from.isoformat())
                ctx.manifest.meta_set(f"yahoo:{symbol}:cov_to", new_to.isoformat())

        return run

    def _finalize(self, ctx: Context, symbols: list[str], tickers: list[str], benchmarks: list[str],
                  eff, min_cov: float, staleness: int, overrides: Path) -> None:
        prices_dir = ctx.raw_dir / "yahoo" / "prices"
        cutoff = (eff.end - timedelta(days=staleness)).isoformat()
        coverage, long_rows = {}, []
        for symbol in symbols:
            rows = read_prices(prices_dir / f"{safe_filename(symbol)}.csv")
            if rows:
                days = sorted(rows)
                active = days[-1] >= cutoff
                coverage[symbol] = {"status": "active" if active else "stale", "row_count": len(rows),
                                    "first_date": days[0], "last_date": days[-1]}
                if active:
                    long_rows += list(rows.values())
            else:
                coverage[symbol] = {"status": "missing", "row_count": 0,
                                    "first_date": None, "last_date": None}
        long_rows.sort(key=lambda r: (r["Ticker_Yahoo"], r["Date"]))
        out = ctx.raw_dir / "yahoo"
        long_part = out / "prices_daily_long.csv.part"
        with long_part.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(long_rows)
        long_part.replace(out / "prices_daily_long.csv")

        universe_part = out / "universe.csv.part"
        with universe_part.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=["ticker_b3", "ticker_yahoo", "status", "row_count", "first_date", "last_date"])
            writer.writeheader()
            for symbol in symbols:
                writer.writerow({"ticker_b3": symbol.removesuffix(".SA"), "ticker_yahoo": symbol,
                                 **coverage[symbol]})
        universe_part.replace(out / "universe.csv")

        # Papéis ativos (sem benchmarks) ligados à companhia: base do filtro do IPE.
        active = [t for t in tickers if coverage[f"{t}.SA"]["status"] == "active"]
        issuers = resolve_issuers(active, fca_ticker_map(ctx.raw_dir), load_overrides(overrides))
        write_active(ctx.raw_dir, [
            {"ticker_b3": t, "ticker_yahoo": f"{t}.SA",
             "cnpj": issuers[t].cnpj if t in issuers else "",
             "company_name": issuers[t].name if t in issuers else "",
             "cnpj_source": issuers[t].source if t in issuers else "sem_cnpj",
             "first_date": coverage[f"{t}.SA"]["first_date"], "last_date": coverage[f"{t}.SA"]["last_date"]}
            for t in active])

        # Cobertura = fatia do valor da carteira mais recente dos fundos (CDA) com preço ativo.
        latest_cda = max((ctx.raw_dir / "cvm" / "cda").glob("cda_fi_[0-9][0-9][0-9][0-9][0-9][0-9].zip"),
                         default=None)
        holdings = cda_issuers(ctx, latest_cda) if latest_cda else {}
        total_value = sum(holdings.values())
        active_set = set(active)
        value_ratio = (sum(v for t, v in holdings.items() if t in active_set) / total_value
                       if total_value else None)
        uncovered = sorted(((v, t) for t, v in holdings.items() if t not in active_set), reverse=True)

        try:
            import yfinance as yf
            version = yf.__version__
        except ImportError:  # pragma: no cover
            version = None
        counts = {k: sum(c["status"] == k for c in coverage.values()) for k in ("active", "stale", "missing")}
        metadata = {
            "source": "Yahoo Finance via yfinance (não oficial; não é a B3)",
            "library_version": version,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "period_effective": [eff.start.isoformat(), eff.end.isoformat()],
            "interval": "1d", "auto_adjust": False, "actions": True, "repair": False,
            "price_convention": "Close bruto; Adj Close, Dividends e Stock Splits em colunas separadas",
            "universe_policy": (f"somente papéis ativos: último pregão em até {staleness} dias de "
                                f"{eff.end.isoformat()}; deslistados ficam fora (viés de sobrevivência)"),
            "requested_symbol_count": len(symbols),
            "active_symbols": counts["active"],
            "stale_symbols": counts["stale"],
            "missing_symbols_count": counts["missing"],
            "active_without_cnpj": sorted(t for t in active if t not in issuers),
            "coverage_basis": latest_cda.name if latest_cda else None,
            "coverage_ratio": round(value_ratio, 4) if value_ratio is not None else None,
            "uncovered_holdings_top": [{"ticker": t, "share": round(v / total_value, 5)} for v, t in uncovered[:20]],
            "stale": sorted(s for s, c in coverage.items() if c["status"] == "stale"),
            "missing": sorted(s for s, c in coverage.items() if c["status"] == "missing"),
            "benchmarks": benchmarks,
        }
        (out / "collection_metadata.json").write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if value_ratio is None:
            raise RuntimeError("Sem CDA mensal local para medir a cobertura: rode cvm_cda antes")
        if value_ratio < min_cov:
            raise RuntimeError(
                f"Cobertura Yahoo {value_ratio:.1%} do valor da carteira {latest_cda.name} abaixo do mínimo "
                f"{min_cov:.0%} (ver collection_metadata.json)")
