"""Testes offline da cadeia evidências (contrato v2.x) -> análise financeira (contrato `analise/` + LLM).

LLM sempre falso. A saída da análise é sempre conferida com `analise.contrato.validar`.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from agents.financial import analisar_evidencias, merge_with_rules, parse_json_object, response_schema
from agents.pipeline import build_llm, build_parser, resolve_document
from analise import contrato as contrato_analise, heuristica, regras
from evidencias import llm, pipeline

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "poc" / "contratos" / "exemplos"
FIXTURES = ROOT / "tests" / "fixtures" / "evidencias"
CASES = {"cosan": "CSAN3", "mrv": "MRVE3", "tenda": "TEND3"}
FAKE_PDF = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\ntrailer\n<< >>\n%%EOF\n"


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"evidencias_{name}.json").read_text(encoding="utf-8"))


def llm_answer(evidence: dict, **overrides) -> dict:
    first = evidence["evidencias"][0]["id"]
    answer = {
        "resumo": "Resumo escrito pelo LLM.",
        "resumo_evidencias": [first, "p1.s1"],
        "direcao": "negativo",
        "mecanismo": f"Mecanismo citando {first}.",
        "severidade_sugerida": "media",
        "severidade_racional": "Racional do LLM.",
        "severidade_evidencias": [first, "ev999"],
        "confianca": "alta",
        "incerteza": ["Condição pendente."],
        "afirmacoes": [{"texto": "Afirmação citada.", "evidencias": [first]},
                       {"texto": "Afirmação sem id válido.", "evidencias": ["p1.s2"]}],
    }
    answer.update(overrides)
    return answer


def run(evidence: dict, ticker: str, answers: list) -> tuple[dict, list[str], llm.LLMFalso]:
    fake = llm.LLMFalso(answers, modelo="fake-qwen")
    output, errors = analisar_evidencias(evidence, [ticker], fake)
    return output, errors, fake


class AnalysisOnAugustoContractTests(unittest.TestCase):
    def test_three_examples_are_valid_in_the_analysis_contract(self):
        for name, ticker in CASES.items():
            with self.subTest(caso=name):
                evidence = example(name)
                output, errors, fake = run(evidence, ticker, [llm_answer(evidence)])
                self.assertEqual(errors, [])
                self.assertEqual(output["status"], "ok")
                self.assertEqual(output["agente"]["modelo"], "fake-qwen")
                self.assertIsNotNone(output["agente"]["prompt_hash"])
                # campos do LLM, filtrados pelo código
                self.assertEqual(output["evento"]["resumo"], "Resumo escrito pelo LLM.")
                self.assertEqual(output["evento"]["evidencias"], [evidence["evidencias"][0]["id"]])
                self.assertEqual(output["afirmacoes"], [{"texto": "Afirmação citada.", "evidencias": [evidence["evidencias"][0]["id"]]}])
                # campos garantidos por código vêm das regras do Augusto, não do LLM
                group, secondary = regras.grupo_severidade(evidence["evento_classe"]["codigos"])
                self.assertEqual((output["evento"]["grupo_severidade"], output["evento"]["grupos_secundarios"]), (group, secondary))
                self.assertEqual(output["metodo_sugerido"], "parametrico")
                self.assertEqual([row["ticker"] for row in output["ativos_afetados"]], [ticker])
                self.assertEqual(output["avisos_herdados"], evidence["avisos"])
                # o LLM só recebe a descrição; os trechos literais ficam fora do prompt
                prompt = json.loads(fake.chamadas[0][0][1]["content"])
                self.assertNotIn("segmentos", prompt["evidencias"][0])

    def test_horizon_is_computed_by_code(self):
        evidence = example("mrv")
        output, errors, _ = run(evidence, "MRVE3", [llm_answer(evidence)])
        days, default = regras.horizonte_dias(evidence["evidencias"], evidence["data_corte"])
        expected = regras.HORIZONTE_PADRAO_DIAS[output["evento"]["grupo_severidade"]] if default else days
        self.assertEqual((errors, output["horizonte_dias_sugerido"]), ([], expected))

    def test_direction_is_indeterminate_without_declared_impact(self):
        evidence = example("cosan")
        for row in evidence["evidencias"]:
            row["papeis"] = [role for role in row["papeis"] if role != "impacto_declarado"] or ["fato_evento"]
        evidence["lacunas"] = sorted(set(evidence["lacunas"]) | {"sem_impacto_declarado"})
        output, errors, _ = run(evidence, "CSAN3", [llm_answer(evidence, direcao="negativo")])
        self.assertEqual((errors, output["direcao"]), ([], "indeterminado"))

    def test_confidence_is_never_high_with_inherited_warning_on_cited_evidence(self):
        evidence = example("mrv")
        warned = {aviso["evidencia"] for aviso in evidence["avisos"] if aviso["evidencia"]}
        self.assertTrue(warned)
        answer = llm_answer(evidence, confianca="alta", resumo_evidencias=sorted(warned))
        output, errors, _ = run(evidence, "MRVE3", [answer])
        self.assertEqual((errors, output["confianca"]), ([], "media"))

    def test_invalid_fields_fall_back_to_the_heuristic(self):
        evidence = example("tenda")
        output, errors, _ = run(evidence, "TEND3", [{"direcao": "muito ruim", "afirmacoes": "x"}])
        base = heuristica.analisar(evidence["evidencias"], output["evento"]["grupo_severidade"], evidence["avisos"])
        self.assertEqual(errors, [])
        self.assertEqual(output["afirmacoes"], base["afirmacoes"])
        self.assertEqual(output["severidade_sugerida"], base["severidade_sugerida"])
        self.assertEqual(output["evento"]["resumo"], base["resumo"])

    def test_llm_failure_is_a_valid_failure(self):
        output, errors, _ = run(example("cosan"), "CSAN3", ["isto não é json"])
        self.assertEqual((errors, output["status"], output["evento"]), ([], "falha", None))
        self.assertIn("LLM", output["motivo_status"])

    def test_evidence_v1_or_outside_contract_is_rejected_without_llm(self):
        for change in ("v1", "campo_v1"):
            with self.subTest(caso=change):
                evidence = example("cosan")
                if change == "v1":
                    evidence["schema_version"] = "1.0"
                else:
                    evidence["evidencias"][0]["segmento_id"] = "p1.s1"
                output, errors, fake = run(evidence, "CSAN3", [])
                self.assertEqual((errors, output["status"], fake.chamadas), ([], "falha", []))

    def test_not_ok_evidence_status_is_propagated(self):
        evidence = copy.deepcopy(example("cosan"))
        evidence.update({"status": "texto_insuficiente", "motivo_status": "PDF-imagem", "evidencias": [], "lacunas": [], "avisos": []})
        evidence.pop("evento_classe")
        output, errors, fake = run(evidence, "CSAN3", [])
        self.assertEqual((errors, output["status"], output["motivo_status"], fake.chamadas), ([], "texto_insuficiente", "PDF-imagem", []))

    def test_response_schema_restricts_ids(self):
        evidence = example("tenda")
        _, _, fake = run(evidence, "TEND3", [llm_answer(evidence)])
        schema = fake.chamadas[0][1]
        self.assertEqual(schema, response_schema([row["id"] for row in evidence["evidencias"]]))
        self.assertEqual(set(schema["required"]), set(heuristica.analisar(evidence["evidencias"], "financeiro", [])))

    def test_response_schema_bounds_the_output(self):
        schema = response_schema(["ev1", "ev2"])
        properties = schema["properties"]
        self.assertEqual(properties["afirmacoes"]["maxItems"], 6)
        self.assertEqual(properties["incerteza"]["maxItems"], 5)
        self.assertEqual(properties["resumo_evidencias"]["maxItems"], 2)
        for key in ("resumo", "mecanismo", "severidade_racional"):
            self.assertIn("maxLength", properties[key])

    def test_prompt_hash_identifies_the_prompt_version_not_the_document(self):
        hashes = set()
        for name, ticker in CASES.items():
            evidence = example(name)
            output, _, _ = run(evidence, ticker, [llm_answer(evidence)])
            hashes.add(output["agente"]["prompt_hash"])
        self.assertEqual(len(hashes), 1)

    def test_outputs_without_llm_call_keep_the_prompt_version(self):
        evidence = copy.deepcopy(example("cosan"))
        evidence.update({"status": "texto_insuficiente", "motivo_status": "PDF-imagem", "evidencias": [], "lacunas": [], "avisos": []})
        evidence.pop("evento_classe")
        failed, _, _ = run(evidence, "CSAN3", [])
        ok, _, _ = run(example("cosan"), "CSAN3", [llm_answer(example("cosan"))])
        self.assertEqual(failed["agente"]["prompt_hash"], ok["agente"]["prompt_hash"])

    def test_merge_keeps_only_valid_refs(self):
        evidence = example("cosan")
        base = heuristica.analisar(evidence["evidencias"], "outro", [])
        merged = merge_with_rules({"severidade_evidencias": ["ev999"]}, base, evidence["evidencias"], [])
        self.assertEqual(merged["severidade_evidencias"], base["severidade_evidencias"])

    def test_parse_json_object_with_markdown(self):
        self.assertEqual(parse_json_object('```json\n{"ok": true}\n```'), {"ok": True})


class ChainTests(unittest.TestCase):
    """O agente de evidências da Helena alimenta a análise, com o mesmo cliente de LLM."""

    def test_evidence_pipeline_feeds_analysis(self):
        reference = example("cosan")
        pages = json.loads((FIXTURES / "cosan_paginas.json").read_text(encoding="utf-8"))["paginas"]
        evidence_answer = json.loads((FIXTURES / "cosan_resposta_llm.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "doc.pdf"
            pdf.write_bytes(FAKE_PDF)
            fake = llm.LLMFalso([evidence_answer, llm_answer(reference)], modelo="fake-qwen")
            document = reference["documento"]
            evidence = pipeline.gerar_evidencias(
                document["protocolo"], 1, reference["data_corte"], llm=fake, arquivo_local=pdf,
                metadados={"categoria": document["categoria"], "assunto": document["assunto_declarado"],
                           "data_entrega": document["data_entrega"], "codigo_cvm": document["companhia"]["codigo_cvm"]},
                manifesto=Path(tmp) / "sem_manifesto.sqlite",
                extrator_texto=lambda _path: pages, extrator_layout=None,
            )
            output, errors = analisar_evidencias(evidence, ["CSAN3"], fake)

        self.assertEqual(evidence["status"], "ok")
        self.assertEqual((errors, output["status"], len(fake.chamadas)), ([], "ok", 2))
        self.assertEqual(output["evento"]["classe"], evidence["evento_classe"]["codigos"])
        self.assertEqual(contrato_analise.validar(output, evidence), [])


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
