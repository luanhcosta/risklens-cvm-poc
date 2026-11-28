"""Banco Central - SGS. Janelas de até 9 anos, 404 = sem dados, merge incremental por data."""

from __future__ import annotations

import csv
import io
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from ingest.period import clamp
from ingest.providers.base import (
    Context, Item, SourcePlan, Task, resolve_end, resolve_start,
)

BASE = "https://api.bcb.gov.br/dados/serie/bcdata.sgs"
HEADER = '"data";"valor"'
# Série diária: a API recusa janelas acima de 10 anos. Usa-se 9 por margem.
DAILY_WINDOW_YEARS = 9
PROBE_FROM_YEAR = 1970

# Só usado se a sondagem de rede falhar (valores verificados em 28/11/2026).
EARLIEST_FALLBACK = {
    1: date(1984, 11, 28), 12: date(1986, 3, 6), 432: date(1999, 3, 5),
    433: date(1980, 1, 1), 1178: date(1986, 6, 4),
}
DEFAULT_SERIES = [
    {"id": 1, "name": "usd_brl_venda", "periodicity": "daily"},
    {"id": 12, "name": "cdi_diario", "periodicity": "daily"},
    {"id": 432, "name": "selic_meta", "periodicity": "daily", "layout": "yearly"},
    {"id": 433, "name": "ipca_mensal", "periodicity": "monthly"},
    {"id": 1178, "name": "selic_anualizada_252", "periodicity": "daily"},
]


class BcbError(RuntimeError):
    pass


def _fmt(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def _parse(value: str) -> date:
    return datetime.strptime(value, "%d/%m/%Y").date()


def fetch_rows(http, series_id: int, start: date, end: date) -> list[tuple[str, str]]:
    """Linhas (data, valor) de uma janela. Janela sem dados devolve lista vazia."""
    url = f"{BASE}.{series_id}/dados?formato=csv&dataInicial={_fmt(start)}&dataFinal={_fmt(end)}"
    status, body = http.get_text(url)
    text = body.lstrip("﻿").strip()
    if status == 404 and "not found" in text.lower():
        return []  # a API devolve 404 "Value(s) not found" quando não há dados na janela
    if status != 200 or text.startswith("{"):
        raise BcbError(f"SGS {series_id} {_fmt(start)}-{_fmt(end)}: HTTP {status} {text[:160]}")
    lines = text.splitlines()
    if not lines or lines[0].replace("\r", "") != HEADER:
        raise BcbError(f"SGS {series_id}: cabeçalho inesperado: {lines[:1]}")
    reader = csv.reader(io.StringIO("\n".join(lines[1:])), delimiter=";")
    return [(row[0], row[1]) for row in reader if len(row) >= 2]


def windows(start: date, end: date, years: int) -> list[tuple[date, date]]:
    out, cursor = [], start
    while cursor <= end:
        stop = min(end, date(cursor.year + years - 1, 12, 31))
        out.append((cursor, stop))
        cursor = stop + timedelta(days=1)
    return out


def calendar_years(start: date, end: date) -> list[tuple[date, date]]:
    return windows(start, end, 1)


def discover_earliest(ctx: Context, series_id: int) -> date:
    """Primeira data da série: cache no manifest > sondagem em janelas > constante."""
    key = f"bcb:{series_id}:earliest"
    cached = ctx.manifest.meta_get(key)
    if cached:
        return date.fromisoformat(cached)
    try:
        for first, last in windows(date(PROBE_FROM_YEAR, 1, 1), ctx.now, DAILY_WINDOW_YEARS):
            rows = fetch_rows(ctx.http, series_id, first, last)
            if rows:
                found = min(_parse(r[0]) for r in rows)
                ctx.manifest.meta_set(key, found.isoformat())
                return found
    except Exception:  # sem rede/limite: usa a constante verificada
        pass
    return EARLIEST_FALLBACK.get(series_id, date(PROBE_FROM_YEAR, 1, 1))


def read_csv(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return {row["data"]: row["valor"] for row in csv.DictReader(handle, delimiter=";")}


def write_csv(path: Path, rows: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(path) + ".part")
    ordered = sorted(rows.items(), key=lambda kv: _parse(kv[0]))
    with part.open("w", encoding="utf-8", newline="") as handle:
        handle.write(HEADER + "\n")
        for day, value in ordered:
            handle.write(f'"{day}";"{value}"\n')
    os.replace(part, path)


class BcbSgs:
    name = "bcb_sgs"

    def plan(self, ctx: Context, cfg: dict, defaults: dict, cli_start: str | None,
             cli_end: str | None, since_last: bool) -> SourcePlan:
        start = resolve_start(cfg, cli_start, defaults.get("start", "2021-01"), ctx.now)
        end = resolve_end(cfg, cli_end, defaults.get("end", "today"), ctx.now)
        plan = SourcePlan(self.name)
        for series in cfg.get("series", DEFAULT_SERIES):
            plan.items.append(self._plan_series(ctx, series, start, end, since_last))
        return plan

    def _plan_series(self, ctx: Context, series: dict, start: date, end: date, since_last: bool) -> Item:
        sid = int(series["id"])
        label = f"bcb_sgs.{sid}_{series['name']}"
        key_from, key_to = f"bcb:{sid}:cov_from", f"bcb:{sid}:cov_to"
        cov_from, cov_to = ctx.manifest.meta_get(key_from), ctx.manifest.meta_get(key_to)
        cov_from = date.fromisoformat(cov_from) if cov_from else None
        cov_to = date.fromisoformat(cov_to) if cov_to else None
        if since_last and cov_to:
            start = cov_to

        eff = clamp(start, end, discover_earliest(ctx, sid), None, now=ctx.now)
        item = Item(label, eff)
        if eff.empty:
            return item

        # Trechos que ainda não foram cobertos: antes do que já coberto e depois dele.
        needed: list[tuple[date, date]] = []
        if cov_from is None or cov_to is None:
            needed.append((eff.start, eff.end))
        else:
            if eff.start < cov_from:
                needed.append((eff.start, cov_from - timedelta(days=1)))
            if eff.end > cov_to:
                needed.append((cov_to, eff.end))  # reabre o último dia coberto
        if not needed:
            return item

        yearly = series.get("layout") == "yearly"
        monthly = series.get("periodicity") == "monthly"
        step = 100 if monthly else DAILY_WINDOW_YEARS

        def run(inner: Context) -> None:
            fetched: dict[str, str] = {}
            for lo, hi in needed:
                chunks = calendar_years(lo, hi) if yearly else windows(lo, hi, step)
                for c_lo, c_hi in chunks:
                    for day, value in fetch_rows(inner.http, sid, c_lo, c_hi):
                        fetched[day] = value
            self._merge(inner, series, sid, fetched, yearly)
            inner.manifest.meta_set(key_from, min(eff.start, cov_from or eff.start).isoformat())
            inner.manifest.meta_set(key_to, max(eff.end, cov_to or eff.end).isoformat())

        span = ", ".join(f"{lo:%Y-%m-%d}..{hi:%Y-%m-%d}" for lo, hi in needed)
        item.tasks.append(Task(f"buscar {label} [{span}]", run, "trecho novo"))
        return item

    def _merge(self, ctx: Context, series: dict, sid: int, fetched: dict[str, str], yearly: bool) -> None:
        folder = ctx.raw_dir / "bcb" / "sgs"
        stem = f"{sid}_{series['name']}"
        if not yearly:
            path = folder / f"{stem}.csv"
            merged = read_csv(path)
            merged.update(fetched)
            if merged:
                write_csv(path, merged)
                self._record(ctx, path)
            return
        by_year: dict[int, dict[str, str]] = {}
        for day, value in fetched.items():
            by_year.setdefault(_parse(day).year, {})[day] = value
        for year, rows in by_year.items():
            path = folder / f"{stem}_{year}.csv"
            merged = read_csv(path)
            merged.update(rows)
            write_csv(path, merged)
            self._record(ctx, path)

    def _record(self, ctx: Context, path: Path) -> None:
        from ingest.providers.base import sha256_file

        ctx.manifest.record(
            str(path.relative_to(ctx.raw_dir)), source=self.name, url=BASE,
            size=path.stat().st_size, sha256=sha256_file(path), status="ok",
        )
