"""Valida o JSON Schema do agente de evidências e os exemplos do contrato.

Testes offline: só leem poc/contratos/. Além do schema, checam as regras
semânticas que o JSON Schema não expressa (offsets, datas, derivação das lacunas).
"""

import copy
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from evidencias.contrato import CAMPOS_CORTADOS, SCHEMA as SCHEMA_CONTRATO, erros_schema, erros_semanticos

RAIZ = Path(__file__).resolve().parents[1]
CONTRATOS = RAIZ / "poc" / "contratos"
SCHEMA = SCHEMA_CONTRATO
EXEMPLOS = sorted((CONTRATOS / "exemplos").glob("evidencias_*.json"))


def carregar(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class SchemaValidoTest(unittest.TestCase):
    def test_schema_e_json_schema_valido(self):
        Draft202012Validator.check_schema(SCHEMA)

    def test_existem_exemplos(self):
        nomes = {p.name for p in EXEMPLOS}
        self.assertEqual(nomes, {"evidencias_cosan.json", "evidencias_mrv.json"})


class ExemplosTest(unittest.TestCase):
    def test_exemplos_validam_no_schema(self):
        for path in EXEMPLOS:
            with self.subTest(exemplo=path.name):
                self.assertEqual(erros_schema(carregar(path)), [])

    def test_exemplos_passam_nas_regras_semanticas(self):
        for path in EXEMPLOS:
            with self.subTest(exemplo=path.name):
                self.assertEqual(erros_semanticos(carregar(path)), [])

    def test_exemplos_do_md_iguais_aos_arquivos(self):
        """O .md e os exemplos não podem divergir (mudam juntos)."""
        import re

        md = (CONTRATOS / "evidencias.md").read_text(encoding="utf-8")
        sec7 = md.split("## 7. Exemplos reais")[1].split("## 8.")[0]
        blocos = [json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", sec7, flags=re.S)]
        arquivos = [carregar(p) for p in EXEMPLOS]
        self.assertEqual(sorted(blocos, key=lambda d: d["documento"]["protocolo"]),
                         sorted(arquivos, key=lambda d: d["documento"]["protocolo"]))

    def test_casos_conhecidos(self):
        cosan = carregar(CONTRATOS / "exemplos" / "evidencias_cosan.json")
        mrv = carregar(CONTRATOS / "exemplos" / "evidencias_mrv.json")
        self.assertEqual(cosan["lacunas"], ["sem_valor_financeiro", "sem_quantificacao", "sem_prazo_ou_duracao"])
        self.assertEqual(mrv["lacunas"], ["sem_mitigacao"])
        self.assertEqual([a["codigo"] for a in mrv["avisos"]], ["data_citada_posterior_ao_corte"])


class SchemaRejeitaTest(unittest.TestCase):
    """Entradas inválidas devem ser rejeitadas (garante que o schema impõe as regras)."""

    def setUp(self):
        self.base = carregar(CONTRATOS / "exemplos" / "evidencias_mrv.json")

    def assertRejeita(self, saida):
        self.assertNotEqual(erros_schema(saida), [])

    def test_status_nao_ok_exige_motivo(self):
        saida = copy.deepcopy(self.base)
        saida.update(status="falha", motivo_status=None, evidencias=[], lacunas=[], avisos=[])
        self.assertRejeita(saida)
        saida["motivo_status"] = "PDF truncado (sem %%EOF)"
        self.assertEqual(erros_schema(saida), [])

    def test_status_ok_nao_aceita_motivo(self):
        saida = copy.deepcopy(self.base)
        saida["motivo_status"] = "qualquer coisa"
        self.assertRejeita(saida)

    def test_status_invalido(self):
        saida = copy.deepcopy(self.base)
        saida["status"] = "quase_ok"
        self.assertRejeita(saida)

    def test_papeis_vazio_ou_acima_de_tres_ou_invalido_ou_repetido(self):
        for papeis in ([], ["fato_evento", "prazo", "mitigacao", "quantificacao"],
                       ["relevante_para_risco"], ["prazo", "prazo"]):
            with self.subTest(papeis=papeis):
                saida = copy.deepcopy(self.base)
                saida["evidencias"][0]["papeis"] = papeis
                self.assertRejeita(saida)

    def test_id_antigo_ev1_rejeitado(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["segmento_id"] = "ev1"
        self.assertRejeita(saida)

    def test_campo_extra_e_tolerado_pelo_schema(self):
        """Schema permissivo: acrescentar campo mantém a versão (seção 10 do contrato)."""
        saida = copy.deepcopy(self.base)
        saida["campo_novo"] = 1
        saida["evidencias"][0]["campo_novo"] = "x"
        saida["documento"]["campo_novo"] = "x"
        self.assertEqual(erros_schema(saida), [])

    def test_faixa_exige_numero_max(self):
        saida = copy.deepcopy(self.base)
        valor = saida["evidencias"][1]["valores"][0]
        valor["qualificador"] = "faixa"
        self.assertRejeita(saida)
        valor["numero_max"] = 150000000
        self.assertEqual(erros_schema(saida), [])

    def test_numero_max_so_em_faixa(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["numero_max"] = 150000000
        self.assertRejeita(saida)

    def test_percentual_nao_tem_moeda(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0].update(tipo="percentual", moeda="USD")
        self.assertRejeita(saida)

    def test_valor_como_texto_rejeitado(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["numero"] = "144000000"
        self.assertRejeita(saida)

    def test_data_nao_iso_rejeitada(self):
        saida = copy.deepcopy(self.base)
        saida["data_corte"] = "11/07/2025"
        self.assertRejeita(saida)

    def test_sha256_invalido(self):
        saida = copy.deepcopy(self.base)
        saida["documento"]["sha256"] = "abc"
        self.assertRejeita(saida)

    def test_lacuna_e_aviso_invalidos(self):
        saida = copy.deepcopy(self.base)
        saida["lacunas"] = ["sem_risco"]
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["avisos"][0]["codigo"] = "moeda_inconsistente"  # checagem de moeda é do verificador
        self.assertRejeita(saida)

    def test_documento_parcial_so_quando_status_nao_ok(self):
        """Documento fora do corpus: só protocolo e versao são obrigatórios, e só se status != ok."""
        saida = copy.deepcopy(self.base)
        saida.update(status="falha", motivo_status="documento não está no manifesto", evidencias=[],
                     lacunas=[], avisos=[], documento={"protocolo": "X", "versao": 1})
        self.assertEqual(erros_schema(saida), [])
        saida["status"], saida["motivo_status"] = "ok", None
        self.assertRejeita(saida)  # com status ok o documento precisa estar completo
        saida = copy.deepcopy(self.base)
        saida.update(status="falha", motivo_status="x", evidencias=[], lacunas=[], avisos=[],
                     documento={"protocolo": "X"})
        self.assertRejeita(saida)  # versao continua obrigatória

    def test_tipo_segmento_e_opcional_e_so_aceita_sentenca_ou_tabela(self):
        saida = copy.deepcopy(self.base)
        self.assertNotIn("tipo_segmento", saida["evidencias"][0])  # ausente = sentenca
        for tipo in ("sentenca", "tabela"):
            saida["evidencias"][0]["tipo_segmento"] = tipo
            self.assertEqual(erros_schema(saida), [])
        saida["evidencias"][0]["tipo_segmento"] = "grafico"
        self.assertRejeita(saida)

    def test_tabela_layout_opcional_string_e_so_em_tabela(self):
        saida = copy.deepcopy(self.base)
        ev = saida["evidencias"][1]
        ev["tabela_layout"] = ev["trecho"]
        self.assertEqual(erros_schema(saida), [])           # o schema só confere o tipo
        self.assertTrue(erros_semanticos(saida))             # mas sem tipo_segmento = tabela é erro semântico
        ev["tipo_segmento"] = "tabela"
        self.assertEqual(erros_semanticos(saida), [])
        ev["tabela_layout"] = "só parte"                     # não contém as células do trecho
        self.assertTrue(erros_semanticos(saida))
        ev["tabela_layout"] = 5
        self.assertRejeita(saida)
        ev["tabela_layout"] = ""
        self.assertRejeita(saida)

    def test_nome_da_companhia_e_opcional(self):
        saida = copy.deepcopy(self.base)
        del saida["documento"]["companhia"]["nome"]
        self.assertEqual(erros_schema(saida), [])

    def test_aviso_de_documento_pode_ter_evidencia_nula(self):
        saida = copy.deepcopy(self.base)
        saida["avisos"].append({"codigo": "versao_nao_vigente", "evidencia": None, "detalhe": "versão 2 existe"})
        self.assertEqual(erros_schema(saida), [])


class SchemaSemanticaRejeitaTest(unittest.TestCase):
    """As regras semânticas também precisam pegar erros (senão o teste dos exemplos não vale nada)."""

    def setUp(self):
        self.base = carregar(CONTRATOS / "exemplos" / "evidencias_mrv.json")

    def test_offset_inconsistente(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["char_fim"] += 1
        self.assertTrue(erros_semanticos(saida))

    def test_data_posterior_sem_aviso(self):
        saida = copy.deepcopy(self.base)
        saida["avisos"] = []
        self.assertTrue(erros_semanticos(saida))

    def test_lacuna_nao_derivada(self):
        saida = copy.deepcopy(self.base)
        saida["lacunas"] = []
        self.assertTrue(erros_semanticos(saida))

    def test_campo_cortado_na_nossa_saida(self):
        for campo in CAMPOS_CORTADOS:
            with self.subTest(campo=campo):
                saida = copy.deepcopy(self.base)
                saida["evidencias"][0][campo] = "x"
                self.assertEqual(erros_schema(saida), [])  # schema tolera...
                self.assertTrue(erros_semanticos(saida))  # ...mas a nossa saída não deve ter

    def test_valor_fora_do_trecho(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["texto"] = "US$ 999 milhões"
        self.assertTrue(erros_semanticos(saida))


if __name__ == "__main__":
    unittest.main()
