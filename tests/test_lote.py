"""Testes do lote anual (cadeia completa até o relatório anual). LLM falso, manifesto e preços sintéticos."""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evidencias import llm
from lote import anual
from lote.__main__ import endpoint_responde
from tests.test_agents import llm_answer
from tests.test_decisao import escrever_precos, evidencias

COSAN = "019836IPE100220250104569805-67"
CNPJ_COSAN = "50.746.577/0001-15"


class LoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.manifesto = self.tmp / "manifest.sqlite"
        conexao = sqlite3.connect(self.manifesto)
        conexao.execute("CREATE TABLE documents (protocol TEXT, version TEXT, delivery_date TEXT, reference_date TEXT, "
                        "company_cnpj TEXT, local_path TEXT, status TEXT, category TEXT)")
        linhas = [
            (COSAN, "1", "2025-02-10", CNPJ_COSAN, "Fato Relevante", "downloaded"),
            ("SEGUNDO", "1", "2025-02-10", CNPJ_COSAN, "Fato Relevante", "downloaded"),
            ("SEGUNDO", "2", "2025-02-10", CNPJ_COSAN, "Fato Relevante", "downloaded"),     # versão vigente
            ("QUEBRA", "1", "2025-03-05", CNPJ_COSAN, "Fato Relevante", "downloaded"),
            ("COMUNICADO", "1", "2025-02-11", CNPJ_COSAN, "Comunicado ao Mercado", "downloaded"),
            ("OUTRO-ANO", "1", "2024-05-02", CNPJ_COSAN, "Fato Relevante", "downloaded"),
            ("NAO-BAIXADO", "1", "2025-04-01", CNPJ_COSAN, "Fato Relevante", "pending"),
        ]
        for protocolo, versao, data, cnpj, categoria, status in linhas:
            conexao.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (protocolo, versao, data, data, cnpj, f"x/{protocolo}.pdf", status, categoria))
        conexao.commit()
        conexao.close()
        self.universo = self.tmp / "active_securities.csv"
        self.universo.write_text("ticker_b3,ticker_yahoo,cnpj,company_name,cnpj_source,first_date,last_date\n"
                                 "CSAN3,CSAN3.SA,50746577000115,COSAN S.A.,fca,2005-11-18,2026-11-27\n", encoding="utf-8")
        self.precos = self.tmp / "precos.csv"
        escrever_precos(self.precos)

    def config(self, **kw) -> anual.ConfigLote:
        base = dict(ano=2025, manifesto=self.manifesto, universo=self.universo, precos=self.precos,
                    saida=self.tmp / "saida", registro=self.tmp / "registro")
        return anual.ConfigLote(**{**base, **kw})

    @staticmethod
    def evidencias_falsas(protocolo, versao, data_corte, **_):
        if protocolo == "QUEBRA":
            raise RuntimeError("documento corrompido")
        saida = copy.deepcopy(evidencias())
        saida["documento"]["protocolo"], saida["documento"]["versao"] = protocolo, versao
        return saida

    def executar(self, respostas, **kw):
        falso = llm.LLMFalso(respostas, modelo="fake-qwen")
        with mock.patch.object(anual, "gerar_evidencias", side_effect=self.evidencias_falsas):
            resumo = anual.executar(self.config(**kw), falso, saida_log=lambda _: None)
        return resumo, falso

    def test_selecao(self):
        docs = anual.selecionar(self.config())
        self.assertEqual([(d.protocolo, d.versao) for d in docs], [(COSAN, 1), ("SEGUNDO", 2), ("QUEBRA", 1)])
        self.assertEqual(len(anual.selecionar(self.config(categorias=()))), 4)
        self.assertEqual(len(anual.selecionar(self.config(limite=1))), 1)

    def test_cadeia_completa_ate_o_relatorio_anual(self):
        resposta = lambda mensagens, schema: llm_answer(evidencias())
        resumo, _ = self.executar(resposta)
        self.assertEqual(resumo["documentos"], 3)
        self.assertEqual(resumo["etapa_llm"], {"erro": 1, "executada": 2})
        self.assertEqual(resumo["validacao"], {"valid": 2, "—": 1})
        self.assertEqual(resumo["entrega"], {"complete": 2, "—": 1})        # llm_answer diz "negativo"
        self.assertEqual([e["protocolo"] for e in resumo["erros"]], ["QUEBRA"])
        pasta = self.tmp / "saida" / f"{COSAN}_v1"
        for arquivo in ("input.json", "evidencias.json", "evidencias-diagnostico.json", "analise-financeira.json"):
            self.assertTrue((pasta / arquivo).is_file(), arquivo)
        self.assertTrue((self.tmp / "saida" / "resumo.json").is_file())
        # T04: as saídas esperadas são os documentos selecionados; o que quebrou aparece como ausente
        [relatorio] = resumo["relatorios_completos"]
        f = relatorio["funnel"]
        self.assertEqual((f["expected_outputs"], f["inference_outputs"], f["missing_outputs"]), (3, 2, 1))
        self.assertEqual(relatorio["data_quality"]["missing_protocols"], ["QUEBRA"])
        self.assertEqual(f["frozen_decisions"], 2)

    def test_retomada_reaproveita_analises_e_refaz_falhas(self):
        resposta = lambda mensagens, schema: llm_answer(evidencias())
        self.executar(resposta)
        resumo, falso = self.executar([])                                    # sem respostas: o LLM não pode ser chamado
        self.assertEqual(falso.chamadas, [])
        self.assertEqual(resumo["etapa_llm"], {"erro": 1, "reaproveitada": 2})
        self.assertEqual(len(resumo["relatorios_completos"]), 1)

        caminho = self.tmp / "saida" / f"{COSAN}_v1" / "analise-financeira.json"
        analise = json.loads(caminho.read_text(encoding="utf-8"))
        caminho.write_text(json.dumps({**analise, "status": "falha"}), encoding="utf-8")
        resumo, falso = self.executar(lambda mensagens, schema: llm_answer(evidencias()))
        self.assertEqual(resumo["etapa_llm"], {"erro": 1, "executada": 1, "reaproveitada": 1})

    def test_endpoint_fora_do_ar(self):
        self.assertIsNotNone(endpoint_responde("http://127.0.0.1:9/v1"))


if __name__ == "__main__":
    unittest.main()
