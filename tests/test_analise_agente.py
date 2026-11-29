"""Testes do agente de análise financeira contra os 3 exemplos reais do agente de evidências
(`poc/contratos/exemplos/evidencias_{cosan,mrv,tenda}.json`, contrato v2.0) e contra o
contrato próprio (`analise-financeira.md` / `poc/contratos/analise_financeira.schema.json`).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from analise import contrato, pipeline, regras

RAIZ = Path(__file__).resolve().parent.parent
EXEMPLOS = RAIZ / "poc" / "contratos" / "exemplos"


def carregar(nome: str) -> dict:
    return json.loads((EXEMPLOS / f"evidencias_{nome}.json").read_text(encoding="utf-8"))


class RegrasTests(unittest.TestCase):
    def test_grupo_severidade_principal_e_secundarios_diferentes(self) -> None:
        grupo, secundarios = regras.grupo_severidade(["mudanca_composicao_patrimonio", "recuperacao_judicial_falencia_litigio"])
        self.assertEqual(grupo, "financeiro")
        self.assertEqual(secundarios, ["juridico_regulatorio"])

    def test_grupo_severidade_secundario_igual_ao_principal_nao_duplica(self) -> None:
        grupo, secundarios = regras.grupo_severidade(["mudanca_composicao_patrimonio", "modificacao_projecoes"])
        self.assertEqual(grupo, "financeiro")
        self.assertEqual(secundarios, [])

    def test_grupo_severidade_outro(self) -> None:
        grupo, secundarios = regras.grupo_severidade(["outro"])
        self.assertEqual(grupo, "outro")
        self.assertEqual(secundarios, [])

    def test_todos_os_22_codigos_mapeados(self) -> None:
        taxonomia = json.loads((RAIZ / "poc" / "contratos" / "taxonomia_evento.json").read_text(encoding="utf-8"))
        codigos = {c["codigo"] for c in taxonomia["classes"]}
        self.assertEqual(codigos, set(regras.GRUPO_POR_CODIGO))

    def test_horizonte_sem_evidencia_prazo_usa_padrao(self) -> None:
        dias, usou_padrao = regras.horizonte_dias([{"papeis": ["fato_evento"], "datas": []}], "2025-01-01")
        self.assertTrue(usou_padrao)
        self.assertEqual(dias, 0)

    def test_horizonte_com_evidencia_prazo_calcula_dias(self) -> None:
        ev = {"papeis": ["prazo"], "datas": [{"iso": "2025-01-31", "posterior_ao_corte": True}]}
        dias, usou_padrao = regras.horizonte_dias([ev], "2025-01-01")
        self.assertFalse(usou_padrao)
        self.assertEqual(dias, 30)


class PipelineGateTests(unittest.TestCase):
    def test_status_nao_ok_propaga_sem_analisar(self) -> None:
        entrada = {"status": "texto_insuficiente", "motivo_status": "PDF escaneado", "data_corte": "2025-01-01",
                   "documento": {"protocolo": "P1", "versao": 1, "sha256": None}}
        saida = pipeline.gerar_analise(entrada)
        self.assertEqual(saida["status"], "texto_insuficiente")
        self.assertEqual(saida["motivo_status"], "PDF escaneado")
        self.assertIsNone(saida["evento"])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_sem_fato_evento_vira_evento_nao_reconhecido(self) -> None:
        entrada = {
            "status": "ok", "motivo_status": None, "data_corte": "2025-01-01",
            "documento": {"protocolo": "P1", "versao": 1, "sha256": "abc"},
            "evento_classe": {"taxonomia": "cvm44_art2/1.0", "codigos": ["outro"]},
            "lacunas": [], "avisos": [],
            "evidencias": [{"id": "ev1", "papeis": ["mitigacao"], "descricao": "x",
                             "segmentos": [], "valores": [], "datas": [], "verificada_no_original": True}],
        }
        saida = pipeline.gerar_analise(entrada)
        self.assertEqual(saida["status"], "evento_nao_reconhecido")
        self.assertEqual(contrato.erros_schema(saida), [])


class ExemplosReaisTests(unittest.TestCase):
    """Roda o pipeline (analisador heurístico, sem LLM) sobre os 3 casos reais do agente de
    evidências e confere contra o contrato e contra as expectativas de analise-financeira.md §6."""

    def _gerar(self, nome: str, ativos: list[str]) -> tuple[dict, dict]:
        entrada = carregar(nome)
        saida = pipeline.gerar_analise(entrada, ativos_candidatos=ativos)
        erros = contrato.validar(saida, entrada)
        self.assertEqual(erros, [], f"{nome}: saída viola o contrato: {erros}")
        return saida, entrada

    def test_cosan_evento_operacional_sem_numeros(self) -> None:
        saida, entrada = self._gerar("cosan", ["CSAN3"])
        self.assertEqual(saida["status"], "ok")
        self.assertEqual(saida["evento"]["classe"], ["outro"])
        self.assertEqual(saida["evento"]["grupo_severidade"], "outro")
        self.assertEqual(saida["evento"]["grupos_secundarios"], [])
        self.assertEqual(saida["direcao"], "indeterminado")
        self.assertEqual(saida["severidade_sugerida"], "baixa")
        self.assertEqual(saida["severidade_base"]["fonte"], "contextual")
        self.assertIn(saida["confianca"], ("baixa", "media"))
        self.assertEqual(saida["metodo_sugerido"], "parametrico")
        self.assertEqual(saida["ativos_afetados"], [{"ticker": "CSAN3", "mecanismo": saida["mecanismo"]}])
        self.assertTrue(set(entrada["lacunas"]).issubset(set(saida["limites"])))
        self.assertEqual(saida["avisos_herdados"], [])
        self.assertTrue(saida["afirmacoes"])

    def test_mrv_direcao_negativa_e_confianca_rebaixada_por_aviso(self) -> None:
        saida, entrada = self._gerar("mrv", ["MRVE3"])
        self.assertEqual(saida["status"], "ok")
        self.assertEqual(set(saida["evento"]["classe"]), {"mudanca_composicao_patrimonio", "modificacao_projecoes"})
        self.assertEqual(saida["evento"]["grupo_severidade"], "financeiro")
        self.assertEqual(saida["evento"]["grupos_secundarios"], [])
        self.assertEqual(saida["direcao"], "negativo")
        self.assertIn(saida["severidade_sugerida"], ("media", "alta"))
        # há aviso herdado (data_citada_posterior_ao_corte): nunca "alta".
        self.assertNotEqual(saida["confianca"], "alta")
        self.assertEqual(len(saida["avisos_herdados"]), 1)
        self.assertEqual(saida["avisos_herdados"][0]["codigo"], "data_citada_posterior_ao_corte")
        self.assertTrue(set(entrada["lacunas"]).issubset(set(saida["limites"])))

    def test_tenda_tabelas_e_valores_explicito_false_nao_quebram_o_pipeline(self) -> None:
        saida, entrada = self._gerar("tenda", ["TEND3"])
        self.assertEqual(saida["status"], "ok")
        self.assertEqual(saida["evento"]["classe"], ["modificacao_projecoes"])
        self.assertEqual(saida["evento"]["grupo_severidade"], "financeiro")
        # sem evidência de impacto_declarado (lacuna sem_impacto_declarado): direção indeterminada.
        self.assertEqual(saida["direcao"], "indeterminado")
        self.assertIn("sem_impacto_declarado", entrada["lacunas"])
        self.assertIn("sem_impacto_declarado", saida["limites"])
        # aviso texto_parcial herdado sem alteração.
        self.assertEqual(saida["avisos_herdados"], entrada["avisos"])
        self.assertEqual(saida["avisos_herdados"][0]["codigo"], "texto_parcial")
        self.assertNotEqual(saida["confianca"], "alta")

    def test_sem_ativos_candidatos_fica_registrado_em_limites(self) -> None:
        saida, _ = self._gerar("cosan", [])
        self.assertEqual(saida["ativos_afetados"], [])
        self.assertIn("ativos_candidatos_vazio", saida["limites"])

    def test_todos_os_ids_citados_existem_na_entrada(self) -> None:
        for nome in ("cosan", "mrv", "tenda"):
            with self.subTest(nome=nome):
                saida, entrada = self._gerar(nome, ["X3"])
                ids_conhecidos = {ev["id"] for ev in entrada["evidencias"]}
                for a in saida["afirmacoes"]:
                    for eid in a["evidencias"]:
                        self.assertIn(eid, ids_conhecidos)
                for eid in saida["evento"]["evidencias"]:
                    self.assertIn(eid, ids_conhecidos)
                for eid in saida["severidade_base"]["evidencias"]:
                    self.assertIn(eid, ids_conhecidos)


if __name__ == "__main__":
    unittest.main()
