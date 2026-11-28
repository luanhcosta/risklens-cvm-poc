from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from agents.evidence import EvidenceAgent, extract_dates, extract_values, normalize_roles, split_sentences
from agents.financial import FinancialAnalysisAgent
from agents.llm import parse_json_object
from agents.pipeline import build_document_request


TAXONOMY = {
    "taxonomia": "cvm44_art2",
    "versao": "1.0",
    "classes": [
        {"codigo": "paralisacao_ou_retomada_operacao", "glosa": "Operação paralisada ou retomada."},
        {"codigo": "outro", "glosa": "Nenhuma classe descreve o evento."},
    ],
}


class FakeLlm:
    model = "fake-qwen"

    def __init__(self, responses):
        self.responses = iter(responses)

    def complete_json(self, system, user, max_tokens=1200):
        return next(self.responses)


class HelpersTests(unittest.TestCase):
    def test_parse_json_object_with_markdown(self):
        self.assertEqual(parse_json_object('```json\n{"ok": true}\n```'), {"ok": True})

    def test_split_and_extract(self):
        rows = split_sentences("Primeiro fato. Segundo fato!")
        self.assertEqual([row["segmento_id"] for row in rows], ["p1.s1", "p1.s2"])
        self.assertEqual(extract_values("impacto de US$ 144 milhões")[0]["numero"], 144_000_000)
        self.assertEqual(extract_dates("08 de fevereiro de 2025", "2025-02-10")[0]["iso"], "2025-02-08")

    def test_role_guardrails(self):
        self.assertNotIn("prazo", normalize_roles("Evento em 8 de fevereiro.", ["fato_evento", "prazo"]))
        self.assertIn("condicao_ou_incerteza", normalize_roles("Há eventuais impactos.", ["fato_evento"]))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.taxonomy = Path(self.tmp.name) / "taxonomy.json"
        self.taxonomy.write_text(json.dumps(TAXONOMY), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_agents_preserve_contracts(self):
        llm = FakeLlm([
            {
                "evento_codigos": ["outro"],
                "rotulos": [
                    {"segmento_id": "p1.s1", "papeis": ["fato_evento"]},
                    {"segmento_id": "p1.s2", "papeis": ["mitigacao"]},
                ],
            },
            {
                "evento": {"resumo": "Incêndio em instalação da controlada.", "evidencias": ["p1.s1"]},
                "ativos_afetados": [{"ticker": "CSAN3", "mecanismo": "consolidação"}],
                "direcao": "negativo",
                "mecanismo": "O evento pode afetar a controlada [p1.s1].",
                "severidade_sugerida": "baixa",
                "severidade_base": {"racional": "Evento localizado.", "evidencias": ["p1.s1"]},
                "confianca": "media",
                "incerteza": [],
                "horizonte_dias_sugerido": 5,
                "metodo_sugerido": "historico",
                "afirmacoes": [{"texto": "Houve incêndio.", "evidencias": ["p1.s1"]}],
            },
        ])
        request = {
            "data_corte": "2025-02-10",
            "documento": {"protocolo": "p", "versao": 1, "sha256": "a" * 64},
            "texto": "Houve incêndio na planta. O fogo foi controlado.",
        }
        evidence = EvidenceAgent(llm, self.taxonomy).run(request)
        analysis = FinancialAnalysisAgent(llm, self.taxonomy).run(evidence, [{"ticker": "CSAN3"}])

        self.assertEqual(evidence["evento_classe"]["codigos"], ["outro"])
        self.assertEqual(analysis["documento_ref"]["protocolo"], "p")
        self.assertEqual(analysis["evento"]["classe"], ["outro"])
        self.assertEqual(analysis["direcao"], "indeterminado")
        self.assertEqual(analysis["ativos_afetados"][0]["ticker"], "CSAN3")

    def test_build_request_from_downloaded_pdf(self):
        root = Path(self.tmp.name)
        pdf = root / "data" / "raw" / "cvm" / "ipe" / "documents" / "2025" / "document.pdf"
        pdf.parent.mkdir(parents=True)
        pdf.write_bytes(b"%PDF-1.7 fake test file")
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()

        manifest = root / "documents_manifest.sqlite"
        connection = sqlite3.connect(manifest)
        connection.execute(
            """
            CREATE TABLE documents (
                protocol TEXT, version TEXT, delivery_date TEXT, reference_date TEXT,
                cvm_code TEXT, company_cnpj TEXT, category TEXT, document_type TEXT,
                subject TEXT, sha256 TEXT, local_path TEXT, status TEXT
            )
            """
        )
        connection.execute(
            "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "PROTO-1", "2", "2025-02-10", "2025-02-09", "19836",
                "50.746.577/0001-15", "Fato Relevante", "", "Evento real", digest,
                pdf.relative_to(root).as_posix(), "downloaded",
            ),
        )
        connection.commit()
        connection.close()

        securities = root / "active_securities.csv"
        securities.write_text(
            "ticker_b3,ticker_yahoo,cnpj,company_name,cnpj_source,first_date,last_date\n"
            "CSAN3,CSAN3.SA,50746577000115,COSAN S.A.,fca,2005-11-18,2026-11-27\n",
            encoding="utf-8",
        )
        extracted = "A companhia informou um evento real."
        with patch("agents.pipeline.subprocess.run", return_value=MagicMock(stdout=extracted)):
            request = build_document_request(
                pdf.relative_to(root),
                manifest,
                securities,
                project_dir=root,
            )

        self.assertEqual(request["documento"]["protocolo"], "PROTO-1")
        self.assertEqual(request["documento"]["versao"], 2)
        self.assertEqual(request["documento"]["sha256"], digest)
        self.assertEqual(request["documento"]["companhia"]["nome"], "COSAN S.A.")
        self.assertEqual(request["ativos_candidatos"], [{"ticker": "CSAN3", "vigente_em": "2025-02-10"}])
        self.assertEqual(request["texto"], extracted)


if __name__ == "__main__":
    unittest.main()
