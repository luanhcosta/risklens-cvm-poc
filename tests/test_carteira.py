"""Testes da simulação de carteira (T05), com preços, CDI e decisões sintéticos e resultados calculados à mão."""

from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from decisao import carteira as ct
from decisao import precos as px
from decisao.registro import Registro
from tests.test_decisao import pregoes

AGORA = datetime(2026, 11, 29, tzinfo=timezone.utc)
DIAS = pregoes("2024-12-20", "2025-06-30")


def caminho_de_preco(base: float, saltos: dict[str, tuple[float, float]]) -> dict[str, tuple[float, float]]:
    """{data: (abertura, fechamento)}; depois de um salto, o preço fica no novo fechamento."""
    serie, atual = {}, base
    for dia in DIAS:
        if dia in saltos:
            serie[dia] = saltos[dia]
            atual = saltos[dia][1]
        else:
            serie[dia] = (atual, atual)
    return serie


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.registro = Registro(self.tmp / "registro")
        self.n = 0
        self.escrever_precos({
            "AAA3": (caminho_de_preco(10.0, {"2025-02-11": (10.0, 11.0)}), 1e6),
            "BBB3": (caminho_de_preco(10.0, {"2025-02-11": (10.0, 9.0)}), 1e6),
            "CCC3": (caminho_de_preco(20.0, {}), 1e5),
            "CCC4": (caminho_de_preco(20.0, {}), 9e6),
        })
        self.escrever_cdi(0.0)

    def escrever_precos(self, ativos: dict) -> None:
        self.csv = self.tmp / "precos.csv"
        with self.csv.open("w", encoding="utf-8", newline="") as arquivo:
            w = csv.writer(arquivo)
            w.writerow(["Ticker_Yahoo", "Ticker_B3", "Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"])
            for dia in DIAS:
                w.writerow(["^BVSP", "^BVSP", dia, 100, "", "", 100, 100, 0])
                for ticker, (serie, volume) in ativos.items():
                    abertura, fechamento = serie[dia]
                    w.writerow([ticker, ticker, dia, abertura, "", "", fechamento, fechamento, volume])
        self.precos = px.carregar(self.csv, tickers=set(ativos), detalhado=True)

    def escrever_cdi(self, taxa_diaria: float) -> None:
        """Mesmo formato da série 12 do BCB: `"dd/mm/aaaa";"0,040000"` (% a.d. com vírgula)."""
        caminho = self.tmp / "cdi.csv"
        valor = f"{taxa_diaria * 100:.6f}".replace(".", ",")
        linhas = ['"data";"valor"'] + [f'"{d[8:]}/{d[5:7]}/{d[:4]}";"{valor}"' for d in DIAS]
        caminho.write_text("\n".join(linhas) + "\n", encoding="utf-8")
        self.cdi, self.cdi_versao = ct.carregar_cdi(caminho)

    def decisao(self, data_corte: str, direcao: str, ativos: list[str], confianca: str = "media", horizonte: int = 5,
                modelo: str = "m1") -> dict:
        self.n += 1
        d = {"schema_version": "1.0", "decision_id": f"dec_{self.n:03d}", "status": "frozen", "data_corte": data_corte,
             "decision_key": {"protocolo": f"P{self.n}", "versao": 1, "data_corte": data_corte}, "decision_version": 1,
             "documento_ref": {"protocolo": f"P{self.n}", "versao": 1}, "ativos": ativos,
             "evento": {"classe": ["outro"]},
             "decision": {"direcao": direcao, "confianca": confianca, "horizonte_primario_dias": horizonte},
             "provenance": {"modelo": modelo, "prompt_hash": "p1"}}
        self.registro.gravar("decisao", d["decision_id"], d)
        return d

    def simular(self, estrategia: str, decisoes: list[dict], **kw) -> dict:
        return ct.simular(decisoes, self.precos, self.cdi, ct.ConfigCarteira(ano=2025, **kw), estrategia)


class SimulacaoTests(Base):
    def test_compra_com_peso_igual_valor_exato(self):
        # entra na abertura de 11/02 a R$ 10 (6% de 100 mil = 600 ações), sai no fechamento de D+5 (17/02) a R$ 11
        r = self.simular("modelo_compra_peso_igual", [self.decisao("2025-02-10", "positivo", ["AAA3"])])
        [op] = r["operacoes"]
        self.assertEqual((op["quantidade"], op["entrada"]["data"], op["saida"]["data"]), (600, "2025-02-11", "2025-02-17"))
        self.assertEqual((op["entrada"]["preco"], op["saida"]["preco"], op["saida"]["motivo"]), (10.0, 11.0, "horizonte"))
        self.assertAlmostEqual(op["resultado"], 600 - 6.0 - 6.6, places=2)
        self.assertAlmostEqual(r["metricas"]["patrimonio_final"], 100_000 + 587.4, places=2)

    def test_peso_pela_confianca(self):
        alta = self.simular("modelo_compra_peso_confianca", [self.decisao("2025-02-10", "positivo", ["AAA3"], "alta")])
        self.assertEqual(alta["operacoes"][0]["quantidade"], 1000)              # 10%
        baixa = self.simular("modelo_compra_peso_confianca", [self.decisao("2025-02-10", "positivo", ["AAA3"], "baixa")])
        self.assertEqual(baixa["operacoes"][0]["quantidade"], 300)              # 3%

    def test_venda_a_descoberto_com_aluguel(self):
        decisoes = [self.decisao("2025-02-10", "negativo", ["BBB3"])]
        so_compra = self.simular("modelo_compra_peso_igual", decisoes)
        self.assertEqual((so_compra["operacoes"], so_compra["sinais"]["ignorados"]),
                         ([], {"negativo_em_carteira_so_compra": 1}))
        [op] = self.simular("modelo_compra_venda_peso_igual", decisoes)["operacoes"]
        aluguel = 600 * 9.0 * 0.03 / 252 * 5                                     # 5 pregões marcados a R$ 9
        self.assertEqual(op["direcao"], "venda_descoberto")
        self.assertAlmostEqual(op["aluguel"], aluguel, places=2)
        self.assertAlmostEqual(op["resultado"], 600 - 6.0 - 5.4 - aluguel, places=2)

    def test_abstencao_nao_opera(self):
        r = self.simular("modelo_compra_venda_peso_igual", [self.decisao("2025-02-10", "indeterminado", ["AAA3"])])
        self.assertEqual((r["operacoes"], r["sinais"]["ignorados"]), ([], {"abstencao": 1}))
        self.assertEqual(r["metricas"]["patrimonio_final"], 100_000)

    def test_ticker_mais_liquido(self):
        [op] = self.simular("modelo_compra_peso_igual",
                            [self.decisao("2025-02-10", "positivo", ["CCC3", "CCC4"])])["operacoes"]
        self.assertEqual(op["ticker"], "CCC4")

    def test_limite_de_exposicao_e_caixa(self):
        decisoes = [self.decisao("2025-02-10", "positivo", ["AAA3"]), self.decisao("2025-02-10", "positivo", ["CCC4"])]
        r = self.simular("modelo_compra_peso_igual", decisoes, peso_igual=0.6)
        quantidades = {o["ticker"]: o["quantidade"] for o in r["operacoes"]}
        self.assertEqual(quantidades["AAA3"], 6000)                               # 60% de 100 mil a R$ 10
        self.assertLessEqual(quantidades["CCC4"] * 20.0, 100_000 - 60_000 - 60)   # só o que sobrou de caixa
        self.assertGreater(quantidades["CCC4"], 0)

    def test_renovacao_e_inversao(self):
        renovada = self.simular("modelo_compra_peso_igual", [self.decisao("2025-02-10", "positivo", ["CCC4"]),
                                                             self.decisao("2025-02-12", "positivo", ["CCC4"])])
        [op] = renovada["operacoes"]
        self.assertEqual((renovada["sinais"]["renovados"], op["renovacoes"], op["saida"]["data"]), (1, 1, "2025-02-19"))
        invertida = self.simular("modelo_compra_venda_peso_igual", [self.decisao("2025-02-10", "positivo", ["CCC4"]),
                                                                    self.decisao("2025-02-12", "negativo", ["CCC4"])])
        motivos = [(o["direcao"], o["saida"]["motivo"]) for o in invertida["operacoes"]]
        self.assertEqual(motivos, [("compra", "inversao"), ("venda_descoberto", "horizonte")])

    def test_fim_do_ano(self):
        r = self.simular("modelo_compra_peso_igual", [self.decisao("2025-06-24", "positivo", ["CCC4"], horizonte=20),
                                                      self.decisao("2025-06-30", "positivo", ["AAA3"])])
        [op] = r["operacoes"]
        self.assertEqual((op["saida"]["data"], op["saida"]["motivo"]), ("2025-06-30", "fim_do_ano"))
        self.assertEqual(r["sinais"]["ignorados"], {"entrada_fora_do_ano": 1})

    def test_caixa_rende_cdi(self):
        self.escrever_cdi(0.0004)
        r = self.simular("modelo_compra_peso_igual", [])
        pregoes_do_ano = [d for d in self.precos.calendario if d[:4] == "2025"]
        self.assertAlmostEqual(r["metricas"]["patrimonio_final"], 100_000 * 1.0004 ** len(pregoes_do_ano), places=1)
        ref = ct.referencias(self.precos, self.cdi, ct.ConfigCarteira(ano=2025))
        self.assertAlmostEqual(ref["cdi"]["patrimonio_final"], r["metricas"]["patrimonio_final"], places=1)
        self.assertEqual(ref["ibovespa_compra_e_mantem"]["retorno_total"], 0.0)

    def test_baselines(self):
        decisoes = [self.decisao("2025-02-10", "indeterminado", ["AAA3"]),
                    self.decisao("2025-02-10", "indeterminado", ["BBB3"])]
        todos = self.simular("baseline_comprar_todo_evento", decisoes)
        self.assertEqual(len(todos["operacoes"]), 2)                               # compra até as abstenções
        sorteio = [self.simular("baseline_sorteio", decisoes)["operacoes"] for _ in range(2)]
        self.assertEqual(sorteio[0], sorteio[1])

    def test_preco_ajustado_alto_nao_impede_a_operacao(self):
        self.escrever_precos({"GRP3": (caminho_de_preco(40_000_000.0, {"2025-02-11": (40_000_000.0, 44_000_000.0)}), 1.0)})
        [op] = self.simular("modelo_compra_peso_igual", [self.decisao("2025-02-10", "positivo", ["GRP3"])])["operacoes"]
        self.assertAlmostEqual(op["valor_entrada"], 6000.0, places=2)
        self.assertAlmostEqual(op["retorno"], (6000 * 0.1 - 6.0 - 6.6) / 6000, places=6)

    def test_carteira_so_em_cdi_tem_sharpe_indefinido(self):
        self.escrever_cdi(0.0004)
        self.assertIsNone(self.simular("modelo_compra_peso_igual", [])["metricas"]["sharpe_sobre_cdi"])

    def test_metricas(self):
        r = self.simular("modelo_compra_peso_igual", [self.decisao("2025-02-10", "positivo", ["BBB3"])])
        m = r["metricas"]
        self.assertLess(m["max_drawdown"], 0)
        self.assertEqual((m["operacoes"], m["operacoes_vencedoras"]), (1, 0))
        self.assertEqual(m["maiores_perdas"][0]["ticker"], "BBB3")


class RegistroTests(Base):
    def test_gera_por_modelo_idempotente_com_csv(self):
        self.decisao("2025-02-10", "positivo", ["AAA3"], modelo="m1")
        self.decisao("2025-02-10", "negativo", ["BBB3"], modelo="m2")
        self.decisao("2024-02-10", "positivo", ["AAA3"], modelo="m1")              # outro ano
        config = ct.ConfigCarteira(ano=2025)
        s1 = ct.gerar_e_gravar(self.registro, self.precos, self.cdi, self.cdi_versao, config)
        s2 = ct.gerar_e_gravar(self.registro, self.precos, self.cdi, self.cdi_versao, config)
        self.assertEqual({s["model_version"]["modelo"] for s in s1}, {"m1", "m2"})
        self.assertEqual([s["simulation_id"] for s in s1], [s["simulation_id"] for s in s2])
        self.assertEqual([s["generated_at"] for s in s1], [s["generated_at"] for s in s2])
        self.assertEqual(set(s1[0]["estrategias"]), set(ct.ESTRATEGIAS))
        base = self.registro.caminho("simulacao", s1[0]["simulation_id"])
        for sufixo in ("-operacoes.csv", "-patrimonio.csv"):
            self.assertTrue(base.with_name(base.stem + sufixo).is_file())
        self.assertEqual(ct.tickers_do_ano(self.registro, 2025), {"AAA3", "BBB3"})


if __name__ == "__main__":
    unittest.main()
