"""Provedores da CVM: ZIPs anuais, mensais (com HIST/ anual) e snapshots de cadastro."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from ingest.index import Entry, parse_index
from ingest.period import clamp, month_end, overlaps, shift_months
from ingest.providers.base import (
    Context, Item, SourcePlan, resolve_end, resolve_start, since_last_start,
    plan_file, Task,
)

CVM = "https://dados.cvm.gov.br/dados"


def _list_dir(ctx: Context, url: str, *, required: bool) -> dict[str, Entry]:
    status, html = ctx.http.get_text(url if url.endswith("/") else url + "/")
    if status == 404 and not required:
        return {}
    if status != 200:
        raise RuntimeError(f"Índice indisponível ({status}): {url}")
    return parse_index(html)


def _meta_tasks(ctx: Context, source: str, metas: list[tuple[str, str]]) -> list[Task]:
    """Dicionários de dados: sem série temporal, comparados por ETag."""
    tasks = []
    for url, rel in metas:
        task = plan_file(ctx, source=source, url=url, rel=rel, partition="meta", versioned=True)
        if task:
            tasks.append(task)
    return tasks


@dataclass(frozen=True)
class YearlySpec:
    name: str
    dataset: str
    base: str
    prefix: str
    meta_url: str
    mutable_years: int = 2  # ano corrente e o anterior podem ser reapresentados


YEARLY = {
    spec.name: spec
    for spec in (
        YearlySpec("cvm_ipe", "ipe", f"{CVM}/CIA_ABERTA/DOC/IPE", "ipe_cia_aberta",
                   f"{CVM}/CIA_ABERTA/DOC/IPE/META/meta_ipe_cia_aberta.txt"),
        YearlySpec("cvm_dfp", "dfp", f"{CVM}/CIA_ABERTA/DOC/DFP", "dfp_cia_aberta",
                   f"{CVM}/CIA_ABERTA/DOC/DFP/META/meta_dfp_cia_aberta_txt.zip"),
        YearlySpec("cvm_itr", "itr", f"{CVM}/CIA_ABERTA/DOC/ITR", "itr_cia_aberta",
                   f"{CVM}/CIA_ABERTA/DOC/ITR/META/meta_itr_cia_aberta_txt.zip"),
        YearlySpec("cvm_fca", "fca", f"{CVM}/CIA_ABERTA/DOC/FCA", "fca_cia_aberta",
                   f"{CVM}/CIA_ABERTA/DOC/FCA/META/fca_cia_aberta.zip"),
    )
}


class CvmYearly:
    def __init__(self, spec: YearlySpec) -> None:
        self.spec = spec
        self.name = spec.name

    def plan(self, ctx: Context, cfg: dict, defaults: dict, cli_start: str | None,
             cli_end: str | None, since_last: bool) -> SourcePlan:
        spec = self.spec
        entries = _list_dir(ctx, f"{spec.base}/DADOS", required=True)
        pattern = re.compile(rf"{spec.prefix}_(\d{{4}})\.zip")
        years = {int(m.group(1)): e for name, e in entries.items() if (m := pattern.fullmatch(name))}
        if not years:
            raise RuntimeError(f"Nenhum arquivo {spec.prefix}_AAAA.zip encontrado em {spec.base}/DADOS")

        key = f"{self.name}:covered_to"
        start = resolve_start(cfg, cli_start, defaults.get("start", "2021-01"), ctx.now)
        end = resolve_end(cfg, cli_end, defaults.get("end", "today"), ctx.now)
        if since_last:
            start = since_last_start(ctx, key, start, lambda d: date(d.year - (spec.mutable_years - 1), 1, 1))
        eff = clamp(start, end, date(min(years), 1, 1), date(max(years), 12, 31), now=ctx.now)

        item = Item(self.name, eff)
        if not eff.empty:
            first_mutable = ctx.now.year - (spec.mutable_years - 1)
            for year in sorted(y for y in years if eff.start.year <= y <= eff.end.year):
                entry = years[year]
                task = plan_file(
                    ctx, source=self.name, url=f"{spec.base}/DADOS/{entry.name}",
                    rel=f"cvm/{spec.dataset}/{entry.name}", partition=str(year),
                    listing_sig=entry.sig, size_hint=entry.size_bytes,
                    adopt_if_closed=year < first_mutable,
                )
                if task:
                    item.tasks.append(task)
        meta_name = spec.meta_url.rsplit("/", 1)[1]
        item.tasks += _meta_tasks(ctx, self.name, [(spec.meta_url, f"cvm/{spec.dataset}/meta/{meta_name}")])

        def finalize(inner: Context) -> None:
            if not eff.empty:
                inner.manifest.meta_set(key, eff.end.isoformat())

        return SourcePlan(self.name, [item], finalize=finalize)


@dataclass(frozen=True)
class MonthlySpec:
    name: str
    dataset: str
    base: str        # .../DADOS (mensal) ; HIST fica em base/HIST (anual)
    prefix: str
    meta_url: str
    mutable_months: int


MONTHLY = {
    spec.name: spec
    for spec in (
        MonthlySpec("cvm_cda", "cda", f"{CVM}/FI/DOC/CDA/DADOS", "cda_fi",
                    f"{CVM}/FI/DOC/CDA/META/meta_cda_fi_txt.zip", 3),
        MonthlySpec("cvm_inf_diario", "inf_diario", f"{CVM}/FI/DOC/INF_DIARIO/DADOS", "inf_diario_fi",
                    f"{CVM}/FI/DOC/INF_DIARIO/META/meta_inf_diario_fi.txt", 1),
    )
}


@dataclass(frozen=True)
class Partition:
    start: date
    end: date
    entry: Entry
    hist: bool


class CvmMonthly:
    """DADOS/ traz meses recentes; DADOS/HIST/ traz anos antigos. O corte vem da listagem."""

    def __init__(self, spec: MonthlySpec) -> None:
        self.spec = spec
        self.name = spec.name

    def _partitions(self, ctx: Context) -> list[Partition]:
        spec = self.spec
        monthly = re.compile(rf"{spec.prefix}_(\d{{4}})(\d{{2}})\.zip")
        yearly = re.compile(rf"{spec.prefix}_(\d{{4}})\.zip")
        parts: list[Partition] = []
        for name, entry in _list_dir(ctx, spec.base, required=True).items():
            if m := monthly.fullmatch(name):
                first = date(int(m.group(1)), int(m.group(2)), 1)
                parts.append(Partition(first, month_end(first), entry, False))
        for name, entry in _list_dir(ctx, f"{spec.base}/HIST", required=False).items():
            if m := yearly.fullmatch(name):
                year = int(m.group(1))
                parts.append(Partition(date(year, 1, 1), date(year, 12, 31), entry, True))
        if not parts:
            raise RuntimeError(f"Nenhum arquivo {spec.prefix} encontrado em {spec.base}")
        return sorted(parts, key=lambda p: p.start)

    def plan(self, ctx: Context, cfg: dict, defaults: dict, cli_start: str | None,
             cli_end: str | None, since_last: bool) -> SourcePlan:
        spec = self.spec
        parts = self._partitions(ctx)
        key = f"{self.name}:covered_to"
        start = resolve_start(cfg, cli_start, defaults.get("start", "2021-01"), ctx.now)
        end = resolve_end(cfg, cli_end, defaults.get("end", "today"), ctx.now)
        if since_last:
            start = since_last_start(ctx, key, start, lambda d: shift_months(d, -spec.mutable_months))
        eff = clamp(start, end, parts[0].start, max(p.end for p in parts), now=ctx.now)

        item = Item(self.name, eff)
        if not eff.empty:
            cutoff = shift_months(ctx.now.replace(day=1), -spec.mutable_months)
            for part in parts:
                if not overlaps(part.start, part.end, eff.start, eff.end):
                    continue
                name = part.entry.name
                folder = "hist/" if part.hist else ""
                url = f"{spec.base}/{'HIST/' if part.hist else ''}{name}"
                task = plan_file(
                    ctx, source=self.name, url=url, rel=f"cvm/{spec.dataset}/{folder}{name}",
                    partition=f"{part.start:%Y-%m}", listing_sig=part.entry.sig,
                    size_hint=part.entry.size_bytes, adopt_if_closed=part.end < cutoff,
                )
                if task:
                    item.tasks.append(task)
        meta_name = spec.meta_url.rsplit("/", 1)[1]
        item.tasks += _meta_tasks(ctx, self.name, [(spec.meta_url, f"cvm/{spec.dataset}/meta/{meta_name}")])

        def finalize(inner: Context) -> None:
            if not eff.empty:
                inner.manifest.meta_set(key, eff.end.isoformat())

        return SourcePlan(self.name, [item], finalize=finalize)


class CvmSnapshots:
    """Cadastros: sem série temporal, ignoram o período. Versão anterior vai para _versions/."""

    name = "cvm_cadastros"
    FILES = [
        (f"{CVM}/CIA_ABERTA/CAD/META/meta_cad_cia_aberta.txt", "cvm/cad_cia_aberta/meta/meta_cad_cia_aberta.txt"),
        (f"{CVM}/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv", "cvm/cad_cia_aberta/cad_cia_aberta.csv"),
        (f"{CVM}/FI/CAD/META/meta_registro_fundo_classe.zip", "cvm/cad_fundos/meta/meta_registro_fundo_classe.zip"),
        (f"{CVM}/FI/CAD/DADOS/registro_fundo_classe.zip", "cvm/cad_fundos/registro_fundo_classe.zip"),
        (f"{CVM}/FI/CAD/META/meta_cad_fi.txt", "cvm/cad_fundos/meta/meta_cad_fi.txt"),
        (f"{CVM}/FI/CAD/DADOS/cad_fi.csv", "cvm/cad_fundos/cad_fi.csv"),
        (f"{CVM}/FI/CAD/META/meta_cad_fi.zip", "cvm/cad_fundos/meta/meta_cad_fi.zip"),
        (f"{CVM}/FI/CAD/DADOS/cad_fi_hist.zip", "cvm/cad_fundos/cad_fi_hist.zip"),
    ]

    def plan(self, ctx: Context, cfg: dict, defaults: dict, cli_start: str | None,
             cli_end: str | None, since_last: bool) -> SourcePlan:
        start = resolve_start(cfg, cli_start, defaults.get("start", "2021-01"), ctx.now)
        end = resolve_end(cfg, cli_end, defaults.get("end", "today"), ctx.now)
        eff = clamp(start, end, None, None, now=ctx.now)
        item = Item(self.name, eff)
        item.tasks += _meta_tasks(ctx, self.name, self.FILES)
        return SourcePlan(self.name, [item], note="snapshot atual; o período não se aplica")
