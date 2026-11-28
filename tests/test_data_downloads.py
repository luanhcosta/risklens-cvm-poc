from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.download_full_data import LinkParser, validate
from scripts.download_ipe_documents import extension_from_headers
from scripts.download_yahoo_market_data import build_fca_universe


class DataDownloadTests(unittest.TestCase):
    def test_link_parser_collects_index_links(self) -> None:
        parser = LinkParser()
        parser.feed('<a href="file_2020.zip">x</a><a href="HIST/">hist</a>')
        self.assertEqual(parser.links, ["file_2020.zip", "HIST/"])

    def test_validate_uses_final_extension_for_partial_zip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            partial = root / "archive.zip.part"
            with zipfile.ZipFile(partial, "w") as archive:
                archive.writestr("data.csv", "a;b\n1;2\n")
            validate(partial, root / "archive.zip")

    def test_content_type_defines_document_extension(self) -> None:
        suffix = extension_from_headers(
            "application/pdf",
            "",
            "https://example.invalid/download?id=1",
        )
        self.assertEqual(suffix, ".pdf")

    def test_fca_universe_is_not_limited_to_cda(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive_path = root / "fca_cia_aberta_2024.zip"
            csv_text = (
                "CNPJ_Companhia;Data_Referencia;Nome_Empresarial;Valor_Mobiliario;"
                "Codigo_Negociacao;Data_Inicio_Negociacao;Data_Fim_Negociacao\n"
                "00.000.000/0001-00;2024-01-01;Companhia A;Ações Ordinárias;ABCD3;2020-01-01;\n"
                "11.111.111/0001-11;2024-01-01;Companhia B;Ações Preferenciais;EFGH4;2021-01-01;\n"
            )
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.writestr("fca_cia_aberta_valor_mobiliario_2024.csv", csv_text.encode("cp1252"))
            rows = build_fca_universe(root, 0)
            self.assertEqual([row["ticker_b3"] for row in rows], ["ABCD3", "EFGH4"])


if __name__ == "__main__":
    unittest.main()
