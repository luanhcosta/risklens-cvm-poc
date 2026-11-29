"""Testes offline da cadeia evidências (contrato v2.x) -> análise financeira. LLM sempre falso."""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agents.financial import GROUPS, FinancialAnalysisAgent, parse_json_object
from agents.pipeline import build_llm, build_parser, resolve_document
from evidencias import SCHEMA_VERSION as EVIDENCE_SCHEMA_VERSION
from evidencias import llm, pipeline, taxonomia as tax

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "poc" / "contratos" / "exemplos"
FIXTURES = ROOT / "tests" / "fixtures" / "evidencias"
CASES = {"cosan": "CSAN3", "mrv": "MRVE3", "tenda": "TEND3"}
FAKE_PDF = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\ntrailer\n<< >>\n%%EOF\n"


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"evidencias_{name}.json").read_text(encoding="utf-8"))


def analysis_response(evidence: dict, ticker: str, **overrides) -> dict:
    first = evidence["evidencias"][0]["id"]
    response = {
        "evento": {"resumo": "Resumo do evento.", "evidencias": [first, "p1.s1", "ev999"]},
        "ativos_afetados": [{"ticker": ticker, "mecanismo": "efeito no resultado"}, {"ticker": "XXXX3", "mecanismo": "inventado"}],
        "direcao": "negativo",
        "mecanismo": f"Mecanismo [{first}].",
        "severidade_sugerida": "media",
        "severidade_base": {"racional": "Leitura das evidências.", "evidencias": [first]},
        "confianca": "media",
        "incerteza": [],
        "horizonte_dias_sugerido": 20,
        "metodo_sugerido": "historico",
        "afirmacoes": [{"texto": "Afirmação citada.", "evidencias": [first]}, {"texto": "Sem citação válida.", "evidencias": ["p1.s2"]}],
    }
    response.update(overrides)
    return response


class FinancialAgentContractV2Tests(unittest.TestCase):
    def run_agent(self, evidence: dict, ticker: str, responses: list) -> tuple[dict, llm.LLMFalso]:
        fake = llm.LLMFalso(responses, modelo="fake-qwen")
        return FinancialAnalysisAgent(fake).run(evidence, [{"ticker": ticker, "vigente_em": evidence["data_corte"]}]), fake

    def test_reads_the_three_contract_examples(self):
        for name, ticker in CASES.items():
            with self.subTest(caso=name):
                evidence = example(name)
                ids = {row["id"] for row in evidence["evidencias"]}
                analysis, fake = self.run_agent(evidence, ticker, [analysis_response(evidence, ticker)])

                self.assertEqual(analysis["status"], "ok", analysis["motivo_status"])
                self.assertFalse(analysis["evidencia_insuficiente"])
                self.assertEqual(analysis["evento"]["classe"], evidence["evento_classe"]["codigos"])
                self.assertEqual(analysis["evento"]["classe_taxonomia"], evidence["evento_classe"]["taxonomia"])
                self.assertEqual(analysis["documento_ref"]["protocolo"], evidence["documento"]["protocolo"])
                self.assertEqual(analysis["evidencias_ref"]["schema_version"], EVIDENCE_SCHEMA_VERSION)
                # só ids v2.0 existentes sobrevivem; refs v1.0 e inventadas são descartadas
                self.assertEqual(analysis["evento"]["evidencias"], [evidence["evidencias"][0]["id"]])
                self.assertEqual(len(analysis["afirmacoes"]), 1)
                self.assertEqual([row["ticker"] for row in analysis["ativos_afetados"]], [ticker])
                cited = {row["evidencia"] for row in analysis["citacoes"]}
                self.assertTrue(cited <= ids)
                for row in analysis["citacoes"]:
                    self.assertTrue(all("trecho" in segment for segment in row["segmentos"]))
                self.assertEqual(analysis["limites"], evidence["lacunas"])
                # o prompt leva a descrição e não o trecho literal
                prompt = json.loads(fake.chamadas[0][0][1]["content"])
                self.assertIn("descricao", prompt["evidencias"][0])
                self.assertNotIn("segmentos", prompt["evidencias"][0])

    def test_direction_is_indeterminate_without_declared_impact(self):
        evidence = example("cosan")
        for row in evidence["evidencias"]:
            row["papeis"] = [role for role in row["papeis"] if role != "impacto_declarado"] or ["fato_evento"]
        evidence["lacunas"] = sorted(set(evidence["lacunas"]) | {"sem_impacto_declarado"})
        analysis, _ = self.run_agent(evidence, "CSAN3", [analysis_response(evidence, "CSAN3")])
        self.assertEqual(analysis["status"], "ok", analysis["motivo_status"])
        self.assertEqual(analysis["direcao"], "indeterminado")

    def test_no_quantification_is_stated_in_severity_rationale(self):
        evidence = example("cosan")
        self.assertIn("sem_quantificacao", evidence["lacunas"])
        analysis, _ = self.run_agent(evidence, "CSAN3", [analysis_response(evidence, "CSAN3")])
        self.assertIn("magnitude vem das faixas do motor", analysis["severidade_base"]["racional"])

    def test_fallbacks_use_descricao(self):
        evidence = example("mrv")
        analysis, _ = self.run_agent(evidence, "MRVE3", [{}])
        self.assertEqual(analysis["status"], "ok")
        self.assertEqual(analysis["afirmacoes"][0]["texto"], evidence["evidencias"][0]["descricao"][:600])
        self.assertEqual(analysis["afirmacoes"][0]["evidencias"], [evidence["evidencias"][0]["id"]])

    def test_rejects_contract_v1(self):
        evidence = example("cosan")
        evidence["schema_version"] = "1.0"
        analysis, fake = self.run_agent(evidence, "CSAN3", [])
        self.assertEqual(analysis["status"], "falha")
        self.assertIn(EVIDENCE_SCHEMA_VERSION, analysis["motivo_status"])
        self.assertEqual(fake.chamadas, [])

    def test_rejects_bundle_outside_contract(self):
        evidence = example("cosan")
        evidence["evidencias"][0]["segmento_id"] = "p1.s1"
        analysis, fake = self.run_agent(evidence, "CSAN3", [])
        self.assertEqual(analysis["status"], "falha")
        self.assertIn("segmento_id", analysis["motivo_status"])
        self.assertEqual(fake.chamadas, [])

    def test_not_ok_evidence_becomes_insufficient(self):
        evidence = copy.deepcopy(example("cosan"))
        evidence.update({"status": "texto_insuficiente", "motivo_status": "PDF-imagem", "evidencias": [], "lacunas": []})
        evidence.pop("evento_classe")
        analysis, fake = self.run_agent(evidence, "CSAN3", [])
        self.assertEqual((analysis["status"], analysis["evidencia_insuficiente"]), ("evidencia_insuficiente", True))
        self.assertEqual(analysis["motivo_status"], "PDF-imagem")
        self.assertEqual(fake.chamadas, [])

    def test_invalid_llm_answer_is_a_failure(self):
        analysis, _ = self.run_agent(example("cosan"), "CSAN3", ["isto não é json"])
        self.assertEqual(analysis["status"], "falha")

    def test_every_taxonomy_code_has_a_group(self):
        self.assertEqual(set(tax.carregar().codigos) - set(GROUPS), set())

    def test_response_schema_restricts_ids_and_tickers(self):
        evidence = example("tenda")
        _, fake = self.run_agent(evidence, "TEND3", [analysis_response(evidence, "TEND3")])
        schema = fake.chamadas[0][1]
        ids = [row["id"] for row in evidence["evidencias"]]
        self.assertEqual(schema["properties"]["evento"]["properties"]["evidencias"]["items"]["enum"], ids)
        self.assertEqual(schema["properties"]["ativos_afetados"]["items"]["properties"]["ticker"]["enum"], ["TEND3"])
        self.assertEqual(set(schema["required"]), set(schema["properties"]))

    def test_parse_json_object_with_markdown(self):
        self.assertEqual(parse_json_object('```json\n{"ok": true}\n```'), {"ok": True})


class ChainTests(unittest.TestCase):
    """O agente de evidências da Helena alimenta o agente financeiro, com o mesmo cliente de LLM."""

    def test_evidence_pipeline_feeds_financial_agent(self):
        reference = example("cosan")
        pages = json.loads((FIXTURES / "cosan_paginas.json").read_text(encoding="utf-8"))["paginas"]
        evidence_answer = json.loads((FIXTURES / "cosan_resposta_llm.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "doc.pdf"
            pdf.write_bytes(FAKE_PDF)
            fake = llm.LLMFalso([evidence_answer, analysis_response(reference, "CSAN3")], modelo="fake-qwen")
            document = reference["documento"]
            evidence = pipeline.gerar_evidencias(
                document["protocolo"], 1, reference["data_corte"], llm=fake, arquivo_local=pdf,
                metadados={"categoria": document["categoria"], "assunto": document["assunto_declarado"],
                           "data_entrega": document["data_entrega"], "codigo_cvm": document["companhia"]["codigo_cvm"]},
                manifesto=Path(tmp) / "sem_manifesto.sqlite",
                extrator_texto=lambda _path: pages, extrator_layout=None,
            )
            analysis = FinancialAnalysisAgent(fake).run(evidence, [{"ticker": "CSAN3", "vigente_em": reference["data_corte"]}])

        self.assertEqual(evidence["status"], "ok")
        self.assertEqual(analysis["status"], "ok", analysis["motivo_status"])
        self.assertEqual(len(fake.chamadas), 2)
        self.assertEqual(analysis["evento"]["classe"], evidence["evento_classe"]["codigos"])
        self.assertEqual(analysis["documento_ref"]["sha256"], hashlib.sha256(FAKE_PDF).hexdigest())


class OrchestrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pdf = self.root / "data" / "raw" / "cvm" / "ipe" / "documents" / "2025" / "document.pdf"
        self.pdf.parent.mkdir(parents=True)
        self.pdf.write_bytes(FAKE_PDF)
        self.manifest = self.root / "documents_manifest.sqlite"
        connection = sqlite3.connect(self.manifest)
        connection.execute(
            "CREATE TABLE documents (protocol TEXT, version TEXT, delivery_date TEXT, reference_date TEXT, "
            "company_cnpj TEXT, local_path TEXT, status TEXT)"
        )
        connection.execute(
            "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("PROTO-1", "2", "2025-02-10", "2025-02-09", "50.746.577/0001-15", self.pdf.relative_to(self.root).as_posix(), "downloaded"),
        )
        connection.commit()
        connection.close()
        self.securities = self.root / "active_securities.csv"
        self.securities.write_text(
            "ticker_b3,ticker_yahoo,cnpj,company_name,cnpj_source,first_date,last_date\n"
            "CSAN3,CSAN3.SA,50746577000115,COSAN S.A.,fca,2005-11-18,2026-11-27\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve_by_path_and_by_protocol(self):
        expected = {
            "protocolo": "PROTO-1", "versao": 2, "data_corte": "2025-02-10",
            "arquivo": self.pdf.relative_to(self.root).as_posix(),
            "ativos_candidatos": [{"ticker": "CSAN3", "vigente_em": "2025-02-10"}],
        }
        by_path = resolve_document(manifest_path=self.manifest, securities_path=self.securities,
                                   document_path=self.pdf.relative_to(self.root), project_dir=self.root)
        by_protocol = resolve_document(manifest_path=self.manifest, securities_path=self.securities,
                                       protocol="PROTO-1", version=2, project_dir=self.root)
        self.assertEqual(by_path, expected)
        self.assertEqual(by_protocol, expected)

    def test_explicit_ticker_and_cutoff_override(self):
        request = resolve_document(manifest_path=self.manifest, securities_path=self.securities, protocol="PROTO-1",
                                   version=2, explicit_tickers=["rent3"], data_corte="2025-02-11", project_dir=self.root)
        self.assertEqual(request["ativos_candidatos"], [{"ticker": "RENT3", "vigente_em": "2025-02-11"}])

    def test_unknown_protocol(self):
        with self.assertRaises(ValueError):
            resolve_document(manifest_path=self.manifest, securities_path=self.securities, protocol="X", version=1)

    def test_llm_config_requires_model_and_accepts_overrides(self):
        config = self.root / "evidencias.yml"
        config.write_text("llm:\n  base_url: http://localhost:8000/v1\n  modelo: CONFIGURAR\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            build_llm(build_parser().parse_args(["run", "--protocolo", "P", "--config", str(config)]))
        client = build_llm(build_parser().parse_args([
            "run", "--protocolo", "P", "--config", str(config),
            "--endpoint", "http://127.0.0.1:18080/v1", "--model", "qwen3.5-0.8b", "--response-format", "json_object",
        ]))
        self.assertEqual((client.config.base_url, client.modelo, client.config.response_format),
                         ("http://127.0.0.1:18080/v1", "qwen3.5-0.8b", "json_object"))


if __name__ == "__main__":
    unittest.main()
