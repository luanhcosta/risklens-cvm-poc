"""Testes do fluxo de decisão: T01 (validação e congelamento) e T02 (avaliação histórica). Sem LLM nem rede."""

from __future__ import annotations

import copy
import csv
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from analise.pipeline import gerar_analise
from decisao import precos as px
from decisao.avaliador import avaliar, avaliar_e_gravar, resultado_direcional
from decisao.registro import Registro, RegistroImutavel
from decisao.validador import congelar, validar

ROOT = Path(__file__).resolve().parents[1]
EXEMPLOS = ROOT / "poc" / "contratos" / "exemplos"
FERIADOS = {"2025-03-03", "2025-03-04"}           # carnaval: sem pregão
UNIVERSO = {"CSAN3": ("2005-11-18", "2026-11-27"), "MRVE3": ("2007-07-23", "2026-11-27")}
AGORA = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def evidencias(nome: str = "cosan") -> dict:
    return json.loads((EXEMPLOS / f"evidencias_{nome}.json").read_text(encoding="utf-8"))


def analise(nome: str = "cosan", ticker: str = "CSAN3") -> dict:
    return gerar_analise(evidencias(nome), [ticker])


def pregoes(inicio: str, fim: str) -> list[str]:
    dia, ultimo, datas = date.fromisoformat(inicio), date.fromisoformat(fim), []
    while dia <= ultimo:
        if dia.weekday() < 5 and dia.isoformat() not in FERIADOS:
            datas.append(dia.isoformat())
        dia += timedelta(days=1)
    return datas


def escrever_precos(caminho: Path, fim: str = "2025-06-30", sem_preco: dict | None = None) -> None:
    """^BVSP sobe 0,1% por pregão e CSAN3 cai 0,5% por pregão, a partir de 100."""
    sem_preco = sem_preco or {}
    with caminho.open("w", encoding="utf-8", newline="") as arquivo:
        w = csv.writer(arquivo)
        w.writerow(["Ticker_Yahoo", "Ticker_B3", "Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"])
        for k, dia in enumerate(pregoes("2025-01-02", fim)):
            w.writerow(["^BVSP", "^BVSP", dia, "", "", "", "", 100 * 1.001 ** k, 0])
            if dia not in sem_preco.get("CSAN3", ()):
                w.writerow(["CSAN3.SA", "CSAN3", dia, "", "", "", "", 100 * 0.995 ** k, 0])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.csv = self.tmp / "precos.csv"
        escrever_precos(self.csv)
        self.precos = px.carregar(self.csv, tickers={"CSAN3"})
        self.registro = Registro(self.tmp / "registro")

    def validar(self, a=None, e=None, **kw):
        kw.setdefault("candidatos", ["CSAN3"])
        return validar(a or analise(), e or evidencias(), universo=UNIVERSO, calendario=self.precos.calendario,
                       agora=AGORA, **kw)

    def codigos(self, relatorio):
        return {erro["codigo"] for erro in relatorio["erros"]}


# ------------------------------------------------------------------------------------------- calendário/preços
class PrecosTests(Base):
    def test_carrega_uma_vez_filtrando_tickers(self):
        self.assertEqual(set(self.precos.series), {"CSAN3", "^BVSP"})
        self.assertNotIn("2025-03-03", self.precos.calendario)
        self.assertEqual(len(self.precos.versao), 64)

    def test_duplicadas_e_precos_invalidos_viram_aviso(self):
        with self.csv.open("a", encoding="utf-8") as arquivo:
            arquivo.write("CSAN3.SA,CSAN3,2025-01-02,,,,,1.0,0\nCSAN3.SA,CSAN3,2025-07-01,,,,,nan,0\n")
        base = px.carregar(self.csv, tickers={"CSAN3"})
        self.assertEqual(base.preco("CSAN3", "2025-01-02"), 100.0)
        self.assertEqual(len(base.avisos), 2)

    def test_calendario(self):
        cal = self.precos.calendario
        self.assertEqual(px.pregao_anterior(cal, "2025-02-10"), "2025-02-07")
        self.assertEqual(px.n_esimo_pregao_apos(cal, "2025-02-28", 1), "2025-03-05")     # pula o carnaval
        self.assertIsNone(px.n_esimo_pregao_apos(cal, "2025-06-27", 5))
        self.assertEqual(px.dias_corridos_em_pregoes(cal, "2025-02-10", 10), (8, False))
        pregoes_estimados, estimado = px.dias_corridos_em_pregoes(cal, "2025-06-20", 30)
        self.assertTrue(estimado)
        self.assertGreater(pregoes_estimados, 6)

    def test_horizonte_mais_proximo(self):
        horizontes = [1, 5, 20, 60]
        self.assertEqual([px.horizonte_mais_proximo(p, horizontes) for p in (0, 3, 8, 12, 13, 40, 41, 90)],
                         [1, 5, 5, 5, 20, 60, 60, 60])


# ----------------------------------------------------------------------------------------------------- T01
class ValidadorTests(Base):
    def test_analise_valida_e_congelada(self):
        relatorio, decisao = self.validar()
        self.assertEqual((relatorio["status"], relatorio["erros"]), ("valid", []))
        self.assertEqual(decisao["decision_id"], relatorio["decision_id"])
        self.assertEqual(decisao["ativos"], ["CSAN3"])
        d = decisao["decision"]
        # Cosan: grupo outro -> 10 dias corridos a partir de 2025-02-10 = 8 pregões -> primário 5
        self.assertEqual((d["horizonte_sugerido_dias_corridos"], d["horizonte_sugerido_pregoes"],
                          d["horizonte_primario_dias"]), (10, 8, 5))
        self.assertFalse(d["avaliavel_direcionalmente"])
        self.assertEqual(decisao["evaluation_plan"]["horizontes_dias"], [1, 5, 20, 60])
        existentes = {ev["id"] for ev in evidencias()["evidencias"]}
        self.assertTrue(set(decisao["evidencias"]) <= existentes)

    def test_decision_id_e_idempotente(self):
        r1, d1 = congelar(analise(), evidencias(), self.registro, universo=UNIVERSO, calendario=self.precos.calendario,
                          candidatos=["CSAN3"])
        r2, d2 = congelar(analise(), evidencias(), self.registro, universo=UNIVERSO, calendario=self.precos.calendario,
                          candidatos=["CSAN3"])
        self.assertEqual((d1["decision_id"], d1["frozen_at"]), (d2["decision_id"], d2["frozen_at"]))
        self.assertEqual(len(self.registro.listar("decisao")), 1)

    def test_duracao_da_chamada_nao_muda_o_id(self):
        a1, a2 = analise(), analise()
        a1["agente"]["duracao_ms"], a2["agente"]["duracao_ms"] = {"llm": 1}, {"llm": 999}
        self.assertEqual(self.validar(a1)[1]["decision_id"], self.validar(a2)[1]["decision_id"])

    def test_nova_analise_vira_nova_versao_e_preserva_a_anterior(self):
        kw = dict(universo=UNIVERSO, calendario=self.precos.calendario, candidatos=["CSAN3"])
        _, d1 = congelar(analise(), evidencias(), self.registro, **kw)
        nova = analise()
        nova["direcao"] = "negativo"
        _, d2 = congelar(nova, evidencias(), self.registro, **kw)
        self.assertNotEqual(d1["decision_id"], d2["decision_id"])
        self.assertEqual((d2["decision_version"], d2["supersedes"]), (2, d1["decision_id"]))
        self.assertEqual(self.registro.ler("decisao", d1["decision_id"])["decision"]["direcao"], "indeterminado")

    def test_registro_nao_sobrescreve(self):
        self.registro.gravar("decisao", "dec_x", {"a": 1, "frozen_at": "t1"})
        self.assertEqual(self.registro.gravar("decisao", "dec_x", {"a": 1, "frozen_at": "t2"})[0]["frozen_at"], "t1")
        with self.assertRaises(RegistroImutavel):
            self.registro.gravar("decisao", "dec_x", {"a": 2})

    def test_referencia_inexistente(self):
        a = analise()
        a["afirmacoes"].append({"texto": "inventada", "evidencias": ["ev99"]})
        relatorio, decisao = self.validar(a)
        self.assertEqual((relatorio["status"], decisao), ("invalid", None))
        self.assertIn("referencia_inexistente", self.codigos(relatorio))

    def test_classe_e_grupo_divergentes(self):
        a = analise()
        a["evento"]["classe"] = ["mudanca_controle"]
        a["evento"]["grupo_severidade"] = "financeiro"
        relatorio, _ = self.validar(a)
        self.assertTrue({"classe_divergente", "grupo_divergente"} <= self.codigos(relatorio))

    def test_tickers(self):
        relatorio, _ = self.validar(gerar_analise(evidencias(), ["XPTO3"]), candidatos=None)
        self.assertIn("ticker_fora_universo", self.codigos(relatorio))
        relatorio, _ = self.validar(candidatos=["CSAN4"])
        self.assertIn("ticker_fora_candidatos", self.codigos(relatorio))
        relatorio, _ = validar(analise(), evidencias(), universo={"CSAN3": ("2026-01-01", "2026-11-27")},
                               calendario=self.precos.calendario)
        self.assertIn("ticker_nao_vigente", self.codigos(relatorio))

    def test_horizonte_divergente_das_regras(self):
        a = analise()
        a["horizonte_dias_sugerido"] = 45
        self.assertIn("horizonte_divergente", self.codigos(self.validar(a)[0]))

    def test_severidade_base(self):
        a = analise()
        a["severidade_base"]["razao"] = {"valor": 0.1}
        self.assertIn("severidade_razao_incoerente", self.codigos(self.validar(a)[0]))
        a["severidade_base"]["fonte"] = "quantitativa"
        self.assertIn("severidade_razao_nao_verificavel", self.codigos(self.validar(a)[0]))

    def test_documento_divergente(self):
        e = evidencias()
        a = gerar_analise(copy.deepcopy(e), ["CSAN3"])
        e["documento"]["sha256"] = "0" * 64
        self.assertIn("documento_divergente", self.codigos(self.validar(a, e)[0]))

    def test_status_nao_ok_nao_e_acionavel(self):
        e = evidencias()
        e.update({"status": "texto_insuficiente", "motivo_status": "PDF-imagem", "evidencias": [], "lacunas": [],
                  "avisos": []})
        e.pop("evento_classe")
        relatorio, decisao = self.validar(gerar_analise(e, ["CSAN3"]), e)
        self.assertEqual((relatorio["status"], relatorio["decision_id"], decisao), ("not_actionable", None, None))


# ----------------------------------------------------------------------------------------------------- T02
class AvaliadorTests(Base):
    def decisao(self, direcao: str | None = None) -> dict:
        a = analise()
        if direcao:
            a["direcao"] = direcao
        return self.validar(a)[1]

    def test_politica_temporal_e_calculo(self):
        avaliacao = avaliar(self.decisao(), self.precos, AGORA)
        self.assertEqual(avaliacao["status"], "complete")
        ativo = avaliacao["assets"][0]
        self.assertEqual(ativo["base"]["date"], "2025-02-07")             # pregão anterior a 2025-02-10 (segunda)
        d5 = next(r for r in ativo["results"] if r["horizon_days"] == 5)
        self.assertEqual(d5["date"], "2025-02-17")                        # 5º pregão depois de 2025-02-10
        # 6 pregões entre a base e D+5: ativo 0,995^6 - 1, benchmark 1,001^6 - 1
        self.assertAlmostEqual(d5["asset_return"], 0.995 ** 6 - 1, places=6)
        self.assertAlmostEqual(d5["benchmark_return"], 1.001 ** 6 - 1, places=6)
        self.assertAlmostEqual(d5["abnormal_return"], d5["asset_return"] - d5["benchmark_return"], places=6)
        self.assertEqual(d5["direction_result"], "not_applicable")       # Cosan: indeterminado
        self.assertEqual(avaliacao["primary_result"]["horizon_days"], 5)

    def test_resultado_direcional(self):
        self.assertEqual([resultado_direcional(d, r) for d, r in
                          (("positivo", 0.01), ("positivo", 0.0), ("negativo", -0.01), ("negativo", 0.0),
                           ("misto", -0.5), ("indeterminado", 0.5))],
                         ["correct", "incorrect", "correct", "incorrect", "not_applicable", "not_applicable"])
        resultados = avaliar(self.decisao("negativo"), self.precos, AGORA)["assets"][0]["results"]
        self.assertEqual({r["direction_result"] for r in resultados}, {"correct"})   # CSAN3 cai, ^BVSP sobe

    def test_horizontes_nao_maduros_ficam_pendentes(self):
        escrever_precos(self.csv, fim="2025-03-10")
        avaliacao = avaliar(self.decisao(), px.carregar(self.csv, tickers={"CSAN3"}), AGORA)
        estados = {r["horizon_days"]: r["status"] for r in avaliacao["assets"][0]["results"]}
        self.assertEqual(estados, {1: "complete", 5: "complete", 20: "pending", 60: "pending"})
        self.assertEqual(avaliacao["status"], "partial")

    def test_precos_ausentes(self):
        escrever_precos(self.csv, sem_preco={"CSAN3": {"2025-02-07"}})
        avaliacao = avaliar(self.decisao(), px.carregar(self.csv, tickers={"CSAN3"}), AGORA)
        self.assertEqual(avaliacao["status"], "insufficient_price_data")
        escrever_precos(self.csv, sem_preco={"CSAN3": {"2025-02-17"}})
        avaliacao = avaliar(self.decisao(), px.carregar(self.csv, tickers={"CSAN3"}), AGORA)
        d5 = next(r for r in avaliacao["assets"][0]["results"] if r["horizon_days"] == 5)
        self.assertEqual((avaliacao["status"], d5["status"]), ("insufficient_price_data", "insufficient_price_data"))

    def test_idempotente_e_so_aceita_congelada(self):
        decisao = self.decisao()
        a1 = avaliar_e_gravar(decisao, self.precos, self.registro)
        a2 = avaliar_e_gravar(decisao, self.precos, self.registro)
        self.assertEqual((a1["evaluation_id"], a1["evaluated_at"]), (a2["evaluation_id"], a2["evaluated_at"]))
        self.assertEqual(len(self.registro.listar("avaliacao")), 1)
        with self.assertRaises(ValueError):
            avaliar({**decisao, "status": "draft"}, self.precos)

    def test_avaliacao_nao_altera_a_decisao(self):
        decisao = self.decisao()
        antes = copy.deepcopy(decisao)
        avaliar(decisao, self.precos, AGORA)
        self.assertEqual(decisao, antes)


class MedidaOperavelTests(unittest.TestCase):
    """CSAN3 fecha a R$ 100 até 10/02 (data de corte), abre 11/02 a R$ 110 (salto da notícia) e fecha a R$ 108."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.csv = self.tmp / "precos.csv"
        with self.csv.open("w", encoding="utf-8", newline="") as arquivo:
            w = csv.writer(arquivo)
            w.writerow(["Ticker_Yahoo", "Ticker_B3", "Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"])
            for dia in pregoes("2025-01-02", "2025-06-30"):
                w.writerow(["^BVSP", "^BVSP", dia, 100, "", "", 100, 100, 0])
                abertura, fechamento = ((100, 100) if dia <= "2025-02-10" else (110, 108) if dia == "2025-02-11"
                                        else (108, 108))
                w.writerow(["CSAN3.SA", "CSAN3", dia, abertura, "", "", fechamento, fechamento, 1000])
        self.precos = px.carregar(self.csv, tickers={"CSAN3"}, detalhado=True)

    def avaliar(self, direcao: str) -> dict:
        a = analise()
        a["direcao"] = direcao
        _, decisao = validar(a, evidencias(), universo=UNIVERSO, calendario=self.precos.calendario, agora=AGORA)
        return avaliar(decisao, self.precos, AGORA)

    def test_evento_acerta_e_operavel_erra(self):
        avaliacao = self.avaliar("positivo")
        ativo = avaliacao["assets"][0]
        self.assertEqual(ativo["operable_entry"], {"date": "2025-02-11", "price": 110.0, "benchmark_price": 100.0})
        d5 = next(r for r in ativo["results"] if r["horizon_days"] == 5)
        self.assertEqual((d5["abnormal_return"], d5["direction_result"]), (0.08, "correct"))     # 100 -> 108
        op = d5["operable"]
        self.assertEqual((op["status"], op["entry_date"], op["direction_result"]), ("complete", "2025-02-11", "incorrect"))
        self.assertAlmostEqual(op["abnormal_return"], 108 / 110 - 1, places=6)                 # 110 -> 108
        d1 = next(r for r in ativo["results"] if r["horizon_days"] == 1)
        self.assertAlmostEqual(d1["operable"]["asset_return"], 108 / 110 - 1, places=6)         # o próprio pregão
        self.assertEqual(avaliacao["primary_results"][0]["operable_direction_result"], "incorrect")

    def test_sem_aberturas_a_medida_operavel_fica_indisponivel(self):
        self.precos = px.carregar(self.csv, tickers={"CSAN3"})
        avaliacao = self.avaliar("positivo")
        d5 = next(r for r in avaliacao["assets"][0]["results"] if r["horizon_days"] == 5)
        self.assertEqual((d5["status"], d5["operable"]["status"]), ("complete", "insufficient_price_data"))
        self.assertIn("aberturas não carregadas: medida operável indisponível", avaliacao["data_quality"]["warnings"])


if __name__ == "__main__":
    unittest.main()
