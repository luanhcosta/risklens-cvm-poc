"""Testes offline (unittest). Rodar: python3 -m unittest discover -s tests -t ."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

from ingest.index import parse_index, parse_size
from ingest.manifest import Manifest
from ingest.period import PeriodError, clamp, parse_bound, shift_months
from ingest.providers import bcb
from ingest.providers.base import Context
from ingest.providers.cvm import CvmMonthly, CvmYearly, MONTHLY, YEARLY
from ingest.providers.yahoo import MarketPrices, read_prices

NOW = date(2026, 11, 28)


def index_html(rows: list[tuple[str, str, str]]) -> str:
    body = "".join(f'<a href="{n}">{n}</a>      {m}  {s}\n' for n, m, s in rows)
    return f"<html><body><pre><a href=\"../\">../</a>\n{body}</pre></body></html>"


class FakeResponse:
    def __init__(self, status=200, headers=None):
        self.status_code = status
        self.headers = headers or {}


class FakeHttp:
    """Servidor em memória: páginas de índice, arquivos e respostas do BCB."""

    def __init__(self):
        self.pages: dict[str, str] = {}
        self.files: dict[str, bytes] = {}
        self.etags: dict[str, str] = {}
        self.bcb: dict[int, dict[date, str]] = {}
        self.downloads: list[str] = []
        self.calls: list[str] = []

    def get_text(self, url):
        self.calls.append(url)
        if "bcdata.sgs." in url:
            return self._bcb(url)
        return (200, self.pages[url]) if url in self.pages else (404, "")

    def head(self, url):
        if url not in self.files:
            return FakeResponse(404)
        return FakeResponse(200, {"ETag": self.etags.get(url, '"e1"')})

    def download(self, url, part: Path):
        self.downloads.append(url)
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(self.files[url])
        return {"etag": self.etags.get(url, '"e1"'), "last_modified": None,
                "size": len(self.files[url]), "sha256": "x"}

    def _bcb(self, url):
        sid = int(url.split("bcdata.sgs.")[1].split("/")[0])
        q = dict(p.split("=") for p in url.split("?")[1].split("&"))
        d1 = bcb._parse(q["dataInicial"])
        d2 = bcb._parse(q["dataFinal"])
        if (d2.year - d1.year) >= 10:
            return 406, '{"error":"janela de no máximo 10 anos"}'
        rows = [(d, v) for d, v in sorted(self.bcb.get(sid, {}).items()) if d1 <= d <= d2]
        if not rows:
            return 404, '{"erro":{"statusCode":404,"detail":"Value(s) not found"}}'
        lines = "\n".join(f'"{bcb._fmt(d)}";"{v}"' for d, v in rows)
        return 200, f'"data";"valor"\n{lines}\n'


def zip_bytes() -> bytes:
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.csv", "x;y\n1;2\n")
    return buf.getvalue()


def make_ctx(tmp: str, http: FakeHttp) -> Context:
    return Context(Path(tmp) / "raw", http, Manifest(Path(tmp) / "manifest.db"), NOW)


def run_all(ctx, plan):
    for task in plan.tasks:
        task.run(ctx)
    if plan.finalize:
        plan.finalize(ctx)


class PeriodTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_bound("2000", is_end=False, now=NOW), date(2000, 1, 1))
        self.assertEqual(parse_bound("2000", is_end=True, now=NOW), date(2000, 12, 31))
        self.assertEqual(parse_bound("2024-02", is_end=True, now=NOW), date(2024, 2, 29))
        self.assertEqual(parse_bound("today", is_end=True, now=NOW), NOW)
        for bad in ("abc", "2000-13", "20", "1800"):
            with self.assertRaises(PeriodError):
                parse_bound(bad, is_end=False, now=NOW)

    def test_clamp_before_earliest_is_note_not_error(self):
        eff = clamp(date(2000, 1, 1), NOW, date(2010, 1, 1), None, now=NOW)
        self.assertEqual(eff.start, date(2010, 1, 1))
        self.assertTrue(any("ajustado" in n for n in eff.notes))

    def test_clamp_empty_when_period_is_before_source(self):
        eff = clamp(date(2000, 1, 1), date(2005, 12, 31), date(2010, 1, 1), None, now=NOW)
        self.assertTrue(eff.empty)

    def test_clamp_future_end_and_latest(self):
        eff = clamp(date(2020, 1, 1), date(2030, 12, 31), None, date(2026, 10, 31), now=NOW)
        self.assertEqual(eff.end, date(2026, 10, 31))

    def test_start_after_end_is_error(self):
        with self.assertRaises(PeriodError):
            clamp(date(2030, 1, 1), NOW, None, None, now=NOW)

    def test_shift_months(self):
        self.assertEqual(shift_months(date(2026, 1, 1), -3), date(2025, 10, 1))


class IndexTests(unittest.TestCase):
    def test_parse_index_ignores_dirs_and_reads_sig(self):
        html = index_html([("HIST/", "10-Mar-2024 19:17", "-"), ("a_2026.zip", "22-Nov-2026 10:00", "1.9M")])
        entries = parse_index(html)
        self.assertEqual(list(entries), ["a_2026.zip"])
        self.assertEqual(entries["a_2026.zip"].sig, "22-Nov-2026 10:00|1.9M")
        self.assertEqual(parse_size("140M"), 140 * 1024**2)
        self.assertEqual(parse_size("-"), 0)


class CvmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.http = FakeHttp()
        self.ctx = make_ctx(self.tmp.name, self.http)

    def tearDown(self):
        self.ctx.manifest.close()
        self.tmp.cleanup()

    def _yearly(self, years, mod="22-Nov-2026 10:00"):
        spec = YEARLY["cvm_dfp"]
        rows = [(f"dfp_cia_aberta_{y}.zip", mod, "1M") for y in years]
        self.http.pages[f"{spec.base}/DADOS/"] = index_html(rows)
        for y in years:
            self.http.files[f"{spec.base}/DADOS/dfp_cia_aberta_{y}.zip"] = zip_bytes()
        self.http.files[spec.meta_url] = zip_bytes()
        return CvmYearly(spec)

    def test_start_2000_does_not_break_source_that_starts_2010(self):
        provider = self._yearly(range(2010, 2027))
        plan = provider.plan(self.ctx, {}, {}, "2000", None, False)
        eff = plan.items[0].effective
        self.assertEqual(eff.start, date(2010, 1, 1))
        # 17 anos (2010..2026) + dicionário; nenhuma URL de ano inexistente
        self.assertEqual(len(plan.tasks), 18)
        self.assertFalse(any("2009" in t.label for t in plan.tasks))

    def test_idempotent_and_redownloads_only_changed(self):
        provider = self._yearly(range(2024, 2027))
        run_all(self.ctx, provider.plan(self.ctx, {}, {}, "2024", None, False))
        first = len(self.http.downloads)
        self.assertEqual(first, 4)  # 3 anos + dicionário

        again = provider.plan(self.ctx, {}, {}, "2024", None, False)
        self.assertEqual(again.tasks, [])  # segunda rodada: zero downloads

        # a CVM reapresenta 2026: só ele muda
        spec = YEARLY["cvm_dfp"]
        rows = [("dfp_cia_aberta_2024.zip", "22-Nov-2026 10:00", "1M"),
                ("dfp_cia_aberta_2025.zip", "22-Nov-2026 10:00", "1M"),
                ("dfp_cia_aberta_2026.zip", "28-Nov-2026 04:00", "2M")]
        self.http.pages[f"{spec.base}/DADOS/"] = index_html(rows)
        changed = provider.plan(self.ctx, {}, {}, "2024", None, False)
        self.assertEqual([t.label for t in changed.tasks], ["baixar cvm/dfp/dfp_cia_aberta_2026.zip"])

    def test_cda_hist_and_monthly_split_comes_from_listing(self):
        spec = MONTHLY["cvm_cda"]
        self.http.pages[f"{spec.base}/"] = index_html(
            [("cda_fi_202301.zip", "01-Feb-2023 10:00", "5M"), ("cda_fi_202302.zip", "01-Mar-2023 10:00", "5M")])
        self.http.pages[f"{spec.base}/HIST/"] = index_html(
            [(f"cda_fi_{y}.zip", "10-Mar-2024 19:17", "9M") for y in (2005, 2021, 2022)])
        for name in ("cda_fi_202301.zip", "cda_fi_202302.zip"):
            self.http.files[f"{spec.base}/{name}"] = zip_bytes()
        for y in (2005, 2021, 2022):
            self.http.files[f"{spec.base}/HIST/cda_fi_{y}.zip"] = zip_bytes()
        self.http.files[spec.meta_url] = zip_bytes()
        provider = CvmMonthly(spec)

        plan = provider.plan(self.ctx, {}, {}, "2000", None, False)
        self.assertEqual(plan.items[0].effective.start, date(2005, 1, 1))
        run_all(self.ctx, plan)
        raw = self.ctx.raw_dir / "cvm" / "cda"
        self.assertTrue((raw / "hist" / "cda_fi_2005.zip").exists())  # HIST em subpasta
        self.assertTrue((raw / "cda_fi_202301.zip").exists())
        self.assertFalse((raw / "hist" / "cda_fi_202301.zip").exists())

        # período que só toca o mensal não baixa HIST
        narrow = provider.plan(self.ctx, {}, {}, "2023-02", "2023-02", False)
        self.assertEqual([t for t in narrow.tasks if "hist" in t.label], [])

    def test_corrupt_zip_is_rejected_and_not_recorded(self):
        provider = self._yearly([2026])
        self.http.files[f"{YEARLY['cvm_dfp'].base}/DADOS/dfp_cia_aberta_2026.zip"] = b"nao-e-zip"
        plan = provider.plan(self.ctx, {}, {}, "2026", None, False)
        with self.assertRaises(Exception):
            plan.tasks[0].run(self.ctx)
        self.assertIsNone(self.ctx.manifest.get("cvm/dfp/dfp_cia_aberta_2026.zip"))
        self.assertFalse((self.ctx.raw_dir / "cvm/dfp/dfp_cia_aberta_2026.zip").exists())


class BcbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.http = FakeHttp()
        # mensal desde 1980; diária desde 1999-03-05
        self.http.bcb[433] = {date(y, m, 1): "0,5" for y in range(1980, 2027) for m in range(1, 13)
                              if date(y, m, 1) <= NOW}
        self.http.bcb[432] = {date(1999, 3, 5) + __import__("datetime").timedelta(days=i): "45,00"
                              for i in range(0, 10000)}
        self.ctx = make_ctx(self.tmp.name, self.http)
        self.cfg = {"series": [
            {"id": 432, "name": "selic_meta", "periodicity": "daily", "layout": "yearly"},
            {"id": 433, "name": "ipca_mensal", "periodicity": "monthly"},
        ]}

    def tearDown(self):
        self.ctx.manifest.close()
        self.tmp.cleanup()

    def test_windows_never_exceed_limit(self):
        for lo, hi in bcb.windows(date(1980, 1, 1), NOW, bcb.DAILY_WINDOW_YEARS):
            self.assertLess(hi.year - lo.year, 10)

    def test_empty_window_404_is_not_an_error(self):
        self.assertEqual(bcb.fetch_rows(self.http, 432, date(1990, 1, 1), date(1991, 12, 31)), [])

    def test_real_error_is_raised(self):
        with self.assertRaises(bcb.BcbError):
            bcb.fetch_rows(self.http, 432, date(1990, 1, 1), date(2005, 12, 31))  # >10 anos

    def test_discovers_first_date_and_clamps_start_2000_ok_start_1990(self):
        self.assertEqual(bcb.discover_earliest(self.ctx, 432), date(1999, 3, 5))
        plan = bcb.BcbSgs().plan(self.ctx, self.cfg, {}, "1990", "2001", False)
        eff = {i.label: i.effective for i in plan.items}["bcb_sgs.432_selic_meta"]
        self.assertEqual(eff.start, date(1999, 3, 5))

    def test_sync_idempotent_and_incremental_merge(self):
        provider = bcb.BcbSgs()
        run_all(self.ctx, provider.plan(self.ctx, self.cfg, {}, "2020", "2021", False))
        folder = self.ctx.raw_dir / "bcb" / "sgs"
        self.assertTrue((folder / "432_selic_meta_2020.csv").exists())
        self.assertTrue((folder / "432_selic_meta_2021.csv").exists())
        self.assertEqual(provider.plan(self.ctx, self.cfg, {}, "2020", "2021", False).tasks, [])

        # amplia o fim: busca só o trecho novo e não perde o que já havia
        calls_before = len(self.http.calls)
        run_all(self.ctx, provider.plan(self.ctx, self.cfg, {}, "2020", "2022", False))
        self.assertGreater(len(self.http.calls), calls_before)
        self.assertTrue((folder / "432_selic_meta_2022.csv").exists())
        rows = bcb.read_csv(folder / "433_ipca_mensal.csv")
        self.assertIn("01/01/2020", rows)
        self.assertIn("01/01/2022", rows)

        # backfill para trás
        run_all(self.ctx, provider.plan(self.ctx, self.cfg, {}, "2018", "2022", False))
        self.assertIn("01/01/2018", bcb.read_csv(folder / "433_ipca_mensal.csv"))

    def test_end_date_is_today_not_hardcoded(self):
        plan = bcb.BcbSgs().plan(self.ctx, self.cfg, {"start": "2025", "end": "today"}, None, None, False)
        self.assertTrue(all(i.effective.end == NOW for i in plan.items))


class FakePrices:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def fetch(self, symbols, start, end_exclusive):
        self.calls.append((tuple(symbols), start, end_exclusive))
        return {s: {d: r for d, r in self.data.get(s, {}).items() if start.isoformat() <= d < end_exclusive.isoformat()}
                for s in symbols}


def price_row(symbol, day, close="10"):
    return {"Ticker_Yahoo": symbol, "Ticker_B3": symbol.removesuffix(".SA"), "Date": day, "Open": close,
            "High": close, "Low": close, "Close": close, "Adj Close": close, "Volume": "1",
            "Dividends": "0", "Stock Splits": "0", "Capital Gains": ""}


class YahooTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = make_ctx(self.tmp.name, FakeHttp())
        cda = self.ctx.raw_dir / "cvm" / "cda"
        cda.mkdir(parents=True)
        csv_text = ("CD_ATIVO;TP_ATIVO;VL_MERC_POS_FINAL\nPETR4;Ação ordinária;100,5\n"
                    "VALE3;Ação ordinária;50\nXXXX11;Cotas de fundo;9\n")
        with zipfile.ZipFile(cda / "cda_fi_202610.zip", "w") as z:
            z.writestr("cda_fi_BLC_4_202610.csv", csv_text.encode("cp1252"))

    def tearDown(self):
        self.ctx.manifest.close()
        self.tmp.cleanup()

    def test_incremental_upsert_and_coverage_gate(self):
        data = {
            "PETR4.SA": {f"2026-11-{d:02d}": price_row("PETR4.SA", f"2026-11-{d:02d}") for d in range(1, 21)},
            "VALE3.SA": {f"2026-11-{d:02d}": price_row("VALE3.SA", f"2026-11-{d:02d}") for d in range(1, 21)},
            "^BVSP": {f"2026-11-{d:02d}": price_row("^BVSP", f"2026-11-{d:02d}") for d in range(1, 21)},
        }
        src = FakePrices(data)
        provider = MarketPrices(src)
        cfg = {"min_coverage": 0.95, "overlap_days": 5}

        run_all(self.ctx, provider.plan(self.ctx, cfg, {}, "2026-11", "2026-11-15", False))
        path = self.ctx.raw_dir / "yahoo" / "prices" / "PETR4.SA.csv"
        self.assertEqual(len(read_prices(path)), 15)

        # nova rodada com fim maior: pede só a cauda (com sobreposição), não o período todo
        src.calls.clear()
        run_all(self.ctx, provider.plan(self.ctx, cfg, {}, "2026-11", "2026-11-20", False))
        self.assertEqual(len(read_prices(path)), 20)
        starts = {call[1] for call in src.calls}
        self.assertEqual(starts, {date(2026, 11, 10)})  # 15 - 5 dias de sobreposição

        # mesma janela de novo = zero tarefas
        self.assertEqual(provider.plan(self.ctx, cfg, {}, "2026-11", "2026-11-20", False).tasks, [])

    def test_ticker_without_data_before_ipo_is_fine_but_missing_ticker_fails_gate(self):
        data = {"PETR4.SA": {"2026-11-03": price_row("PETR4.SA", "2026-11-03")},
                "^BVSP": {"2026-11-03": price_row("^BVSP", "2026-11-03")}}  # VALE3 sem nada
        provider = MarketPrices(FakePrices(data))
        plan = provider.plan(self.ctx, {"min_coverage": 0.95}, {}, "2026-11", "2026-11-10", False)
        for task in plan.tasks:
            task.run(self.ctx)
        with self.assertRaises(RuntimeError) as caught:
            plan.finalize(self.ctx)
        self.assertIn("VALE3.SA", (self.ctx.raw_dir / "yahoo" / "collection_metadata.json").read_text())
        self.assertIn("Cobertura", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
