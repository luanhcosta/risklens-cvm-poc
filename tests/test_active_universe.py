from __future__ import annotations

import csv
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from ingest.providers.yahoo import MarketPrices
from ingest.universe import Issuer, active_cnpjs, normalize_cnpj, resolve_issuers
from scripts.download_ipe_documents import connect, pending_documents
from tests.test_ingest import FakeHttp, FakePrices, make_ctx, price_row, run_all


def days(symbol, first, last):
    return {f"2026-11-{d:02d}": price_row(symbol, f"2026-11-{d:02d}") for d in range(first, last + 1)}


class ResolveIssuersTests(unittest.TestCase):
    def test_override_then_exact_then_unique_root(self):
        fca = {"ABCD3": ("111", "A", "2026-01-01"), "KLBN11": ("222", "K", "2026-01-01"),
               "XPTO3": ("333", "X1", "2025-01-01"), "XPTO4": ("444", "X2", "2026-01-01")}
        overrides = {"ABCD3": Issuer("999", "A manual", "override")}
        got = resolve_issuers(["ABCD3", "KLBN4", "XPTO5", "ZZZZ3"], fca, overrides)
        self.assertEqual(got["ABCD3"].cnpj, "999")            # override vence o FCA
        self.assertEqual(got["KLBN4"], Issuer("222", "K", "fca_raiz"))
        self.assertNotIn("XPTO5", got)                         # raiz ambígua: não adivinha
        self.assertNotIn("ZZZZ3", got)

    def test_normalize_cnpj(self):
        self.assertEqual(normalize_cnpj("33.042.730/0001-04"), "33042730000104")


class ActiveUniverseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = make_ctx(self.tmp.name, FakeHttp())
        cda = self.ctx.raw_dir / "cvm" / "cda"
        cda.mkdir(parents=True)
        with zipfile.ZipFile(cda / "cda_fi_202610.zip", "w") as z:
            z.writestr("cda_fi_BLC_4_202610.csv", (
                "CD_ATIVO;TP_ATIVO;VL_MERC_POS_FINAL\nPETR4;Ação ordinária;97\n"
                "VALE3;Ação ordinária;3\n").encode("cp1252"))
        fca = self.ctx.raw_dir / "cvm" / "fca"
        fca.mkdir(parents=True)
        with zipfile.ZipFile(fca / "fca_cia_aberta_2026.zip", "w") as z:
            z.writestr("fca_cia_aberta_valor_mobiliario_2026.csv", (
                "CNPJ_Companhia;Data_Referencia;Nome_Empresarial;Codigo_Negociacao\n"
                "33.000.167/0001-01;2026-01-01;PETROBRAS;PETR4\n"
                "33.592.510/0001-54;2026-01-01;VALE;VALE3\n").encode("cp1252"))

    def tearDown(self):
        self.ctx.manifest.close()
        self.tmp.cleanup()

    def _meta(self):
        return json.loads((self.ctx.raw_dir / "yahoo" / "collection_metadata.json").read_text())

    def test_stale_ticker_is_excluded_and_coverage_is_value_weighted(self):
        # VALE3 parou de negociar no dia 2: fica fora dos ativos, mas pesa só 3% da carteira.
        data = {"PETR4.SA": days("PETR4.SA", 1, 28), "VALE3.SA": days("VALE3.SA", 1, 2),
                "^BVSP": days("^BVSP", 1, 28)}
        provider = MarketPrices(FakePrices(data))
        cfg = {"min_coverage": 0.95, "active_max_staleness_days": 15}
        run_all(self.ctx, provider.plan(self.ctx, cfg, {}, "2026-11", "2026-11-28", False))

        meta = self._meta()
        self.assertEqual(meta["coverage_ratio"], 0.97)
        self.assertEqual(meta["stale"], ["VALE3.SA"])
        with (self.ctx.raw_dir / "yahoo" / "active_securities.csv").open() as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([(r["ticker_b3"], r["cnpj"], r["cnpj_source"]) for r in rows],
                         [("PETR4", "33000167000101", "fca")])
        self.assertEqual(active_cnpjs(self.ctx.raw_dir), {"33000167000101"})

    def test_gate_fails_when_relevant_holding_is_not_active(self):
        data = {"VALE3.SA": days("VALE3.SA", 1, 28), "^BVSP": days("^BVSP", 1, 28)}  # PETR4 sem dados
        provider = MarketPrices(FakePrices(data))
        plan = provider.plan(self.ctx, {"min_coverage": 0.95}, {}, "2026-11", "2026-11-28", False)
        for task in plan.tasks:
            task.run(self.ctx)
        with self.assertRaises(RuntimeError) as caught:
            plan.finalize(self.ctx)
        self.assertIn("3.0%", str(caught.exception))

    def test_finalize_runs_even_without_new_downloads(self):
        data = {"PETR4.SA": days("PETR4.SA", 1, 28), "VALE3.SA": days("VALE3.SA", 1, 28),
                "^BVSP": days("^BVSP", 1, 28)}
        provider = MarketPrices(FakePrices(data))
        run_all(self.ctx, provider.plan(self.ctx, {}, {}, "2026-11", "2026-11-28", False))
        (self.ctx.raw_dir / "yahoo" / "active_securities.csv").unlink()
        plan = provider.plan(self.ctx, {}, {}, "2026-11", "2026-11-28", False)
        self.assertEqual(plan.tasks, [])
        self.assertIsNotNone(plan.finalize)
        plan.finalize(self.ctx)
        self.assertTrue((self.ctx.raw_dir / "yahoo" / "active_securities.csv").exists())


class IpeFilterTests(unittest.TestCase):
    def test_active_only_and_category_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            connection = connect(Path(tmp) / "m.sqlite")
            rows = [("u1", "11.111.111/0001-11", "Fato Relevante", "2020-01-01"),
                    ("u2", "22.222.222/0001-22", "Fato Relevante", "2020-01-02"),
                    ("u3", "11.111.111/0001-11", "Valores Mobiliários negociados e detidos", "2020-01-03")]
            for url, cnpj, category, day in rows:
                connection.execute("INSERT INTO documents (url, company_cnpj, category, delivery_date) "
                                   "VALUES (?, ?, ?, ?)", (url, cnpj, category, day))
            everything = pending_documents(connection, False, None)
            self.assertEqual([d.url for d in everything], ["u1", "u2", "u3"])
            only_active = pending_documents(connection, False, None, {"11111111000111"})
            self.assertEqual([d.url for d in only_active], ["u1", "u3"])
            filtered = pending_documents(connection, False, None, {"11111111000111"},
                                         frozenset({"Valores Mobiliários negociados e detidos"}))
            self.assertEqual([d.url for d in filtered], ["u1"])
            connection.close()


if __name__ == "__main__":
    unittest.main()
