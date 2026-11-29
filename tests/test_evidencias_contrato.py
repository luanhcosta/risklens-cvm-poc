"""Valida o JSON Schema v2.1 do agente de evidências e os exemplos do contrato.

Testes offline: só leem poc/contratos/ e as fixtures de texto. Além do schema, checam as regras semânticas que o
JSON Schema não expressa (offsets, descrição x trechos, valores, datas, lacunas, taxonomia).
"""

import copy
import json
import re
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from evidencias.contrato import (CAMPOS_PROIBIDOS_EVIDENCIA, SCHEMA, erros_contra_paginas, erros_schema,
                                 erros_semanticos)

RAIZ = Path(__file__).resolve().parents[1]
CONTRATOS = RAIZ / "poc" / "contratos"
FIXTURES = RAIZ / "tests" / "fixtures" / "evidencias"
EXEMPLOS = sorted((CONTRATOS / "exemplos").glob("evidencias_*.json"))
FIXTURE_DO_EXEMPLO = {"cosan": "cosan_paginas", "mrv": "mrv_paginas", "tenda": "tenda_doc_paginas"}


def carregar(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def exemplo(nome: str) -> dict:
    return carregar(CONTRATOS / "exemplos" / f"evidencias_{nome}.json")


def textos_paginas(nome: str) -> list[str]:
    paginas = json.loads((FIXTURES / f"{FIXTURE_DO_EXEMPLO[nome]}.json").read_text(encoding="utf-8"))["paginas"]
    return [" ".join(p) for p in paginas]


class SchemaValidoTest(unittest.TestCase):
    def test_schema_e_json_schema_valido(self):
        Draft202012Validator.check_schema(SCHEMA)

    def test_versao(self):
        self.assertEqual(SCHEMA["properties"]["schema_version"], {"const": "2.1"})

    def test_existem_os_tres_exemplos(self):
        self.assertEqual({p.name for p in EXEMPLOS},
                         {"evidencias_cosan.json", "evidencias_mrv.json", "evidencias_tenda.json"})


class ExemplosTest(unittest.TestCase):
    def test_exemplos_validam_no_schema_e_nas_regras_semanticas(self):
        for path in EXEMPLOS:
            with self.subTest(exemplo=path.name):
                saida = carregar(path)
                self.assertEqual(erros_schema(saida), [])
                self.assertEqual(erros_semanticos(saida), [])

    def test_segmentos_dos_exemplos_sao_identicos_ao_texto_das_paginas(self):
        for nome in FIXTURE_DO_EXEMPLO:
            with self.subTest(exemplo=nome):
                self.assertEqual(erros_contra_paginas(exemplo(nome), textos_paginas(nome)), [])

    def test_exemplos_do_md_iguais_aos_arquivos(self):
        """O .md e os exemplos não podem divergir (mudam juntos)."""
        md = (CONTRATOS / "evidencias.md").read_text(encoding="utf-8")
        sec7 = md.split("## 7. Exemplos reais")[1].split("\n## 8.")[0]
        blocos = [json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", sec7, flags=re.S)]
        arquivos = [carregar(p) for p in EXEMPLOS]
        chave = lambda d: d["documento"]["protocolo"]
        self.assertEqual(sorted(blocos, key=chave), sorted(arquivos, key=chave))

    def test_casos_conhecidos(self):
        cosan, mrv, tenda = exemplo("cosan"), exemplo("mrv"), exemplo("tenda")
        self.assertEqual(cosan["lacunas"], ["sem_valor_financeiro", "sem_quantificacao", "sem_prazo_ou_duracao"])
        self.assertEqual(cosan["evento_classe"]["codigos"], ["outro"])
        self.assertEqual(mrv["lacunas"], ["sem_mitigacao"])
        self.assertEqual([(a["codigo"], a["evidencia"]) for a in mrv["avisos"]],
                         [("data_citada_posterior_ao_corte", "ev1")])
        self.assertEqual(tenda["evento_classe"]["codigos"], ["modificacao_projecoes"])
        self.assertEqual([(a["codigo"], a["evidencia"]) for a in tenda["avisos"]], [("texto_parcial", "ev6")])

    def test_evidencia_com_segmentos_de_paginas_diferentes_e_com_tabela(self):
        """Resultado líquido da Tenda: prosa na página 1 e a tabela na página 2, numa evidência só."""
        ev6 = next(e for e in exemplo("tenda")["evidencias"] if e["id"] == "ev6")
        self.assertEqual(sorted({s["pagina"] for s in ev6["segmentos"]}), [1, 2])
        self.assertTrue(ev6["segmentos"][-1]["trecho"].startswith("Limites de Resultado Líquido"))      # a tabela, na p. 2

    def test_valores_so_os_da_propria_evidencia(self):
        """ev2 (margem da Tenda) não herda os números da Alea, que estão na mesma frase."""
        ev2 = next(e for e in exemplo("tenda")["evidencias"] if e["id"] == "ev2")
        textos = " ".join(v["texto"] for v in ev2["valores"])
        self.assertIn("34,0%", textos)
        self.assertNotIn("20,0%", textos)
        self.assertEqual([(v["texto"], v["explicito"]) for v in ev2["valores"] if not v["explicito"]], [("36,6", False)])

    def test_numero_nu_de_tabela_entra_marcado_como_nao_explicito(self):
        ev4 = next(e for e in exemplo("tenda")["evidencias"] if e["id"] == "ev4")
        nu = next(v for v in ev4["valores"] if v["texto"] == "2.039,8")
        self.assertFalse(nu["explicito"])
        self.assertEqual((nu["tipo"], nu["moeda"], nu["numero"]), ("monetario", "BRL", 2039800000))

    def test_descricao_outro_nunca_vai_ao_contrato(self):
        for nome in FIXTURE_DO_EXEMPLO:
            self.assertNotIn("descricao_outro", json.dumps(exemplo(nome)))


class SchemaRejeitaTest(unittest.TestCase):
    """Entradas inválidas devem ser rejeitadas (o schema impõe as regras)."""

    def setUp(self):
        self.base = exemplo("mrv")

    def assertRejeita(self, saida):
        self.assertNotEqual(erros_schema(saida), [])

    def test_status_nao_ok_exige_motivo_e_nao_tem_evento_classe(self):
        saida = copy.deepcopy(self.base)
        saida.update(status="falha", motivo_status=None, evidencias=[], lacunas=[], avisos=[])
        self.assertRejeita(saida)
        saida["motivo_status"] = "PDF truncado (sem %%EOF)"
        self.assertEqual(erros_schema(saida), [])
        self.assertTrue(erros_semanticos(saida))  # evento_classe só existe com status ok

    def test_status_ok_exige_evento_classe_e_nao_aceita_motivo(self):
        saida = copy.deepcopy(self.base)
        del saida["evento_classe"]
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["motivo_status"] = "qualquer coisa"
        self.assertRejeita(saida)

    def test_status_invalido(self):
        saida = copy.deepcopy(self.base)
        saida["status"] = "quase_ok"
        self.assertRejeita(saida)

    def test_id_precisa_ser_ev_numero(self):
        for id_ in ("p1.s1", "ev", "EV1", "ev1a", ""):
            with self.subTest(id=id_):
                saida = copy.deepcopy(self.base)
                saida["evidencias"][0]["id"] = id_
                self.assertRejeita(saida)

    def test_papeis_vazio_acima_de_tres_invalido_ou_repetido(self):
        for papeis in ([], ["fato_evento", "prazo", "mitigacao", "quantificacao"], ["relevante_para_risco"],
                       ["prazo", "prazo"]):
            with self.subTest(papeis=papeis):
                saida = copy.deepcopy(self.base)
                saida["evidencias"][0]["papeis"] = papeis
                self.assertRejeita(saida)

    def test_campos_obrigatorios_da_evidencia(self):
        for campo in ("id", "papeis", "descricao", "segmentos", "valores", "datas", "verificada_no_original"):
            with self.subTest(campo=campo):
                saida = copy.deepcopy(self.base)
                del saida["evidencias"][0][campo]
                self.assertRejeita(saida)

    def test_segmentos_pode_ser_vazio_e_cada_um_tem_offsets_e_trecho(self):
        saida = copy.deepcopy(self.base)
        ev = saida["evidencias"][0]
        ev["segmentos"], ev["valores"], ev["datas"] = [], [], []        # v2.1: descrição sem número nem data
        self.assertEqual(erros_schema(saida), [])
        for campo in ("pagina", "char_inicio", "char_fim", "trecho"):
            saida = copy.deepcopy(self.base)
            del saida["evidencias"][0]["segmentos"][0][campo]
            self.assertRejeita(saida)

    def test_descricao_vazia(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["descricao"] = ""
        self.assertRejeita(saida)

    def test_valor_exige_segmento_e_explicito(self):
        for campo in ("segmento", "explicito"):
            saida = copy.deepcopy(self.base)
            del saida["evidencias"][1]["valores"][0][campo]
            self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["explicito"] = "sim"
        self.assertRejeita(saida)

    def test_data_exige_segmento(self):
        saida = copy.deepcopy(self.base)
        del saida["evidencias"][1]["datas"][0]["segmento"]
        self.assertRejeita(saida)

    def test_faixa_exige_numero_max_e_so_faixa_tem(self):
        saida = exemplo("tenda")
        faixa = next(v for e in saida["evidencias"] for v in e["valores"] if v["qualificador"] == "faixa")
        del faixa["numero_max"]
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["numero_max"] = 5
        self.assertRejeita(saida)

    def test_percentual_nao_tem_moeda_e_valor_e_numero(self):
        saida = exemplo("tenda")
        pct = next(v for e in saida["evidencias"] for v in e["valores"] if v["tipo"] == "percentual")
        pct["moeda"] = "USD"
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["numero"] = "144000000"
        self.assertRejeita(saida)

    def test_data_nao_iso_sha_invalido_lacuna_e_aviso_invalidos(self):
        saida = copy.deepcopy(self.base)
        saida["data_corte"] = "11/07/2025"
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["documento"]["sha256"] = "abc"
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["lacunas"] = ["sem_risco"]
        self.assertRejeita(saida)
        saida = copy.deepcopy(self.base)
        saida["avisos"][0]["codigo"] = "moeda_inconsistente"  # checagem de moeda é do verificador
        self.assertRejeita(saida)

    def test_aviso_aponta_para_ev_ou_null(self):
        saida = copy.deepcopy(self.base)
        saida["avisos"].append({"codigo": "versao_nao_vigente", "evidencia": None, "detalhe": "versão 2 existe"})
        self.assertEqual(erros_schema(saida), [])
        saida["avisos"][0]["evidencia"] = "p1.s1"
        self.assertRejeita(saida)

    def test_documento_parcial_so_quando_status_nao_ok(self):
        saida = copy.deepcopy(self.base)
        saida.update(status="falha", motivo_status="documento não está no manifesto", evidencias=[], lacunas=[],
                     avisos=[], documento={"protocolo": "X", "versao": 1})
        del saida["evento_classe"]
        self.assertEqual(erros_schema(saida), [])
        saida["status"], saida["motivo_status"] = "ok", None
        saida["evento_classe"] = {"taxonomia": "cvm44_art2/1.0", "codigos": ["outro"]}
        self.assertRejeita(saida)  # com status ok o documento precisa estar completo

    def test_nome_da_companhia_e_opcional_e_campo_extra_e_tolerado(self):
        saida = copy.deepcopy(self.base)
        del saida["documento"]["companhia"]["nome"]
        saida["campo_novo"] = 1
        saida["evidencias"][0]["campo_novo"] = "x"
        self.assertEqual(erros_schema(saida), [])


class SemanticaRejeitaTest(unittest.TestCase):
    """As regras semânticas também precisam pegar erros (senão o teste dos exemplos não vale nada)."""

    def setUp(self):
        self.base = exemplo("tenda")

    def test_ids_fora_de_sequencia(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["id"] = "ev9"
        self.assertTrue(erros_semanticos(saida))

    def test_offset_inconsistente(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["segmentos"][0]["char_fim"] += 1
        self.assertTrue(erros_semanticos(saida))

    def test_segmentos_fora_de_ordem(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["segmentos"].reverse()
        self.assertTrue(erros_semanticos(saida))

    def test_trecho_diferente_do_texto_da_pagina(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["segmentos"][0]["trecho"] = "x" * len(saida["evidencias"][0]["segmentos"][0]["trecho"])
        self.assertTrue(erros_contra_paginas(saida, textos_paginas("tenda")))

    def test_descricao_com_numero_que_nao_esta_nos_trechos(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["descricao"] += " Margem de 35,5%."
        self.assertTrue(any("35,5" in e for e in erros_contra_paginas(saida, textos_paginas("tenda"))))   # número que não está no documento

    def test_descricao_com_data_que_nao_esta_nos_trechos(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][0]["descricao"] += " Divulgado em 3 de março de 2020."
        self.assertTrue(any("data" in e for e in erros_contra_paginas(saida, textos_paginas("tenda"))))

    def test_valor_fora_do_segmento_indicado(self):
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["segmento"] = 3
        self.assertTrue(erros_semanticos(saida))
        saida = copy.deepcopy(self.base)
        saida["evidencias"][1]["valores"][0]["segmento"] = 99
        self.assertTrue(erros_semanticos(saida))

    def test_data_posterior_sem_aviso_e_flag_inconsistente(self):
        saida = exemplo("mrv")
        saida["avisos"] = []
        self.assertTrue(erros_semanticos(saida))
        saida = exemplo("mrv")
        saida["evidencias"][0]["datas"][0]["posterior_ao_corte"] = False
        self.assertTrue(erros_semanticos(saida))

    def test_aviso_para_evidencia_inexistente(self):
        saida = copy.deepcopy(self.base)
        saida["avisos"].append({"codigo": "texto_parcial", "evidencia": "ev99", "detalhe": "x"})
        self.assertTrue(erros_semanticos(saida))

    def test_lacuna_nao_derivada(self):
        saida = copy.deepcopy(self.base)
        saida["lacunas"] = []
        self.assertTrue(erros_semanticos(saida))

    def test_campos_proibidos_na_evidencia(self):
        for campo in CAMPOS_PROIBIDOS_EVIDENCIA:
            with self.subTest(campo=campo):
                saida = copy.deepcopy(self.base)
                saida["evidencias"][0][campo] = "x"
                self.assertEqual(erros_schema(saida), [])      # o schema tolera campo extra...
                self.assertTrue(erros_semanticos(saida))        # ...mas a nossa saída não deve ter

    def test_evento_classe_fora_da_taxonomia_ou_com_outro_combinado(self):
        saida = copy.deepcopy(self.base)
        saida["evento_classe"]["codigos"] = ["inventada"]
        self.assertTrue(erros_semanticos(saida))
        saida["evento_classe"]["codigos"] = ["outro", "modificacao_projecoes"]
        self.assertTrue(erros_semanticos(saida))
        saida["evento_classe"] = {"taxonomia": "cvm44_art2/9.9", "codigos": ["outro"]}
        self.assertTrue(erros_semanticos(saida))

    def test_descricao_outro_proibida_no_contrato(self):
        saida = copy.deepcopy(self.base)
        saida["evento_classe"]["descricao_outro"] = "x"
        self.assertTrue(erros_semanticos(saida))


if __name__ == "__main__":
    unittest.main()
