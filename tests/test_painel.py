"""Testes do painel HTML de visualização (`decisao/painel.py`): dados de caso e de consolidado anual, e a
renderização em si. Sem LLM, sem rede, sem navegador — a renderização só confere que o HTML é bem formado e que
o JSON embutido corresponde aos dados passados; não executa o JavaScript.
"""

from __future__ import annotations

import copy
import csv
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from analise.pipeline import gerar_analise
from decisao import painel
from decisao import precos as px
from decisao.avaliador import avaliar_e_gravar, resultado_direcional
from decisao.registro import Registro
from decisao.validador import carregar_universo, congelar  # noqa: F401 (carregar_universo não usado aqui, mantém paridade com outros testes)

ROOT = Path(__file__).resolve().parents[1]
EXEMPLOS = ROOT / "poc" / "contratos" / "exemplos"
FERIADOS = {"2025-03-03", "2025-03-04"}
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


def escrever_precos(caminho: Path, fim: str = "2025-09-30") -> None:
    """^BVSP sobe 0,1% por pregão; CSAN3 cai 0,5%; MRVE3 sobe 0,3% (para dar direção negativa "correct")."""
    with caminho.open("w", encoding="utf-8", newline="") as arquivo:
        w = csv.writer(arquivo)
        w.writerow(["Ticker_Yahoo", "Ticker_B3", "Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"])
        for k, dia in enumerate(pregoes("2025-01-02", fim)):
            w.writerow(["^BVSP", "^BVSP", dia, "", "", "", "", 100 * 1.001 ** k, 0])
            w.writerow(["CSAN3.SA", "CSAN3", dia, "", "", "", "", 100 * 0.995 ** k, 0])
            w.writerow(["MRVE3.SA", "MRVE3", dia, "", "", "", "", 100 * 1.004 ** k, 0])


def extrair_dados(html: str) -> dict:
    bloco = html.split("const DADOS = ", 1)[1].split(";\nconst estado", 1)[0]
    return json.loads(bloco)


class DadosCasoTests(unittest.TestCase):
    def test_linha_caso_campos_do_contrato(self) -> None:
        a = analise("cosan", "CSAN3")
        linha = painel.linha_caso("cosan", evidencias("cosan"), a)
        self.assertEqual(linha["id"], "cosan")
        self.assertEqual(linha["ticker"], "CSAN3")
        self.assertEqual(linha["direcao"], a["direcao"])
        self.assertEqual(linha["severidade_sugerida"], a["severidade_sugerida"])
        self.assertEqual(linha["grupo_severidade"], a["evento"]["grupo_severidade"])
        self.assertEqual(linha["modelo"], a["agente"]["modelo"])
        self.assertEqual(linha["qtd_evidencias"], len(evidencias("cosan")["evidencias"]))
        self.assertEqual(linha["qtd_afirmacoes"], len(a["afirmacoes"]))

    def test_linha_caso_tolera_status_nao_ok(self) -> None:
        vazio = {"status": "falha", "motivo_status": "x", "data_corte": None, "agente": {"modelo": None},
                 "documento_ref": {}, "evento": None, "ativos_afetados": [], "direcao": None, "mecanismo": None,
                 "severidade_sugerida": None, "severidade_base": None, "confianca": None, "incerteza": [],
                 "horizonte_dias_sugerido": None, "metodo_sugerido": None, "afirmacoes": [], "limites": [],
                 "avisos_herdados": []}
        linha = painel.linha_caso("x", {"evidencias": []}, vazio)
        self.assertEqual(linha["status"], "falha")
        self.assertIsNone(linha["ticker"])
        self.assertEqual(linha["classe"], "")

    def test_dados_casos_mantem_escopo_por_caso(self) -> None:
        casos = [("cosan", evidencias("cosan"), analise("cosan", "CSAN3")), ("mrv", evidencias("mrv"), analise("mrv", "MRVE3"))]
        dados = painel.dados_casos(casos)
        self.assertEqual([c["id"] for c in dados["casos"]], ["cosan", "mrv"])
        self.assertTrue(all(e["caso_id"] == "cosan" for e in dados["evidencias"] if e["caso_id"] == "cosan"))
        ids_evidencia_cosan = {e["caso_id"] for e in dados["evidencias"]}
        self.assertEqual(ids_evidencia_cosan, {"cosan", "mrv"})
        # mrv tem aviso herdado (data_citada_posterior_ao_corte); cosan não tem.
        self.assertEqual({a["caso_id"] for a in dados["avisos"]}, {"mrv"})


class CasoDoDiretorioTests(unittest.TestCase):
    def test_le_evidencias_e_analise_do_diretorio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            entrada, saida = evidencias("cosan"), analise("cosan", "CSAN3")
            (pasta / "evidencias.json").write_text(json.dumps(entrada), encoding="utf-8")
            (pasta / "analise-financeira.json").write_text(json.dumps(saida), encoding="utf-8")
            nome, entrada_lida, analise_lida = painel.caso_do_diretorio("meu-caso", pasta)
            self.assertEqual(nome, "meu-caso")
            self.assertEqual(entrada_lida, entrada)
            self.assertEqual(analise_lida, saida)


class LinhasAnoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.csv = self.tmp / "precos.csv"
        escrever_precos(self.csv)
        self.precos = px.carregar(self.csv, tickers={"CSAN3", "MRVE3"}, detalhado=True)
        self.registro = Registro(self.tmp / "registro")
        # MRV: direção negativa de verdade, para a linha ter abnormal_return/direction_result preenchidos.
        _, self.decisao = congelar(analise("mrv", "MRVE3"), evidencias("mrv"), self.registro, universo=UNIVERSO,
                                   calendario=self.precos.calendario, candidatos=["MRVE3"], agora=AGORA)
        avaliar_e_gravar(self.decisao, self.precos, self.registro)

    def test_uma_linha_por_ticker_no_ano_certo(self) -> None:
        linhas = painel.linhas_ano(self.registro, 2025)
        self.assertEqual(len(linhas), 1)
        linha = linhas[0]
        self.assertEqual(linha["ticker"], "MRVE3")
        self.assertEqual(linha["mes"], "2025-07")
        self.assertEqual(linha["direcao"], "negativo")
        self.assertIsNotNone(linha["abnormal_return"])
        self.assertEqual(linha["direction_result"], resultado_direcional("negativo", linha["abnormal_return"]))

    def test_ano_sem_decisoes_fica_vazio(self) -> None:
        self.assertEqual(painel.linhas_ano(self.registro, 2024), [])

    def test_decisao_nao_avaliavel_entra_sem_direction_result_do_avaliador(self) -> None:
        # cosan: direção indeterminada -> não avaliável; ainda assim entra na linha (sem travar o painel).
        _, decisao_cosan = congelar(analise("cosan", "CSAN3"), evidencias("cosan"), Registro(self.tmp / "registro2"),
                                    universo=UNIVERSO, calendario=self.precos.calendario, candidatos=["CSAN3"], agora=AGORA)
        registro2 = Registro(self.tmp / "registro2")
        avaliar_e_gravar(decisao_cosan, self.precos, registro2)
        linhas = painel.linhas_ano(registro2, 2025)
        self.assertEqual(len(linhas), 1)
        self.assertEqual(linhas[0]["direction_result"], "not_applicable")


class RenderizarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dados_caso = painel.dados_casos([("cosan", evidencias("cosan"), analise("cosan", "CSAN3"))])
        self.linha_ano = [{
            "decision_id": "dec_x", "ticker": "MRVE3", "data_corte": "2025-07-11", "mes": "2025-07",
            "protocolo": "P1", "versao": 1, "classe": "financeiro", "grupo_severidade": "financeiro",
            "direcao": "negativo", "severidade": "media", "confianca": "media", "horizonte_primario_dias": 5,
            "avaliacao_status": "complete", "abnormal_return": -0.03, "direction_result": "correct",
            "operable_abnormal_return": -0.02, "operable_direction_result": "correct",
        }]

    def test_sem_nenhum_dado_leva_a_erro(self) -> None:
        with self.assertRaises(ValueError):
            painel.renderizar()

    def test_somente_casos(self) -> None:
        html = painel.renderizar(casos=self.dados_caso)
        self.assertIn("<!doctype html", html)
        self.assertIn('id="view-individual"', html)
        self.assertNotIn('id="view-anual"', html)
        self.assertNotIn("__DADOS_JSON__", html)
        dados = extrair_dados(html)
        self.assertEqual(dados["casos"][0]["id"], "cosan")
        self.assertEqual(dados["decisoes_ano"], [])

    def test_somente_ano(self) -> None:
        html = painel.renderizar(decisoes_ano=self.linha_ano)
        self.assertIn('id="view-anual"', html)
        self.assertNotIn('id="view-individual"', html)
        dados = extrair_dados(html)
        self.assertEqual(dados["decisoes_ano"], self.linha_ano)
        self.assertEqual(dados["casos"], [])

    def test_com_ambos_mostra_abas(self) -> None:
        html = painel.renderizar(casos=self.dados_caso, decisoes_ano=self.linha_ano)
        self.assertIn('id="view-individual"', html)
        self.assertIn('id="view-anual"', html)
        self.assertIn('data-tab="anual"', html)

    def test_nao_depende_de_rede(self) -> None:
        # Sem CDN: só a URI de namespace do SVG (http://www.w3.org/2000/svg) menciona "http", nunca um <script src=...>.
        html = painel.renderizar(casos=self.dados_caso)
        self.assertNotIn("<script src=", html)
        self.assertNotIn('href="http', html)


class GravarTests(unittest.TestCase):
    def test_cria_diretorios_e_escreve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "sub" / "dir" / "painel.html"
            resultado = painel.gravar(caminho, "<html></html>")
            self.assertEqual(resultado, caminho)
            self.assertEqual(caminho.read_text(encoding="utf-8"), "<html></html>")


if __name__ == "__main__":
    unittest.main()
