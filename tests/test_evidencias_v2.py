"""Testes offline do agente de evidências v2.1: o LLM lê o documento inteiro e escreve as evidências (só descrições).

LLM sempre FALSO (evidencias.llm.LLMFalso) ou HTTP simulado; texto das páginas vem de fixtures. Só `RealPdfTest`
toca PDFs reais (tmp/, ignorado pelo Git) e é pulado se não existirem ou se o poppler não estiver instalado.
"""

import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evidencias import (apoio, contrato, diagnostico, extract, extrator, llm, pipeline, rules, segment,
                        taxonomia as tax)

RAIZ = Path(__file__).resolve().parents[1]
FIXTURES = RAIZ / "tests" / "fixtures" / "evidencias"
EXEMPLOS = RAIZ / "poc" / "contratos" / "exemplos"
PDF_FALSO = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\ntrailer\n<< >>\n%%EOF\n"
SHA_FALSO = hashlib.sha256(PDF_FALSO).hexdigest()

CASOS = {
    "cosan": {"protocolo": "019836IPE100220250104569805-67", "corte": "2025-02-10", "paginas": "cosan_paginas", "layout": None,
              "pdf": "cases/cosan_incendio_moove.pdf"},
    "mrv": {"protocolo": "020915IPE110720250130256062-51", "corte": "2025-07-11", "paginas": "mrv_paginas", "layout": None,
            "pdf": "cases/mrv_impairment_resia.pdf"},
    "tenda": {"protocolo": "021148IPE070820250156772467-37", "corte": "2025-08-07", "paginas": "tenda_doc_paginas",
              "layout": "tenda_doc_layout", "pdf": "cases2/tenda_guidance.pdf"},
}


def _fixture(nome: str) -> list:
    return json.loads((FIXTURES / f"{nome}.json").read_text(encoding="utf-8"))["paginas"]


def exemplo(nome: str) -> dict:
    return json.loads((EXEMPLOS / f"evidencias_{nome}.json").read_text(encoding="utf-8"))


def resposta_llm(nome: str) -> dict:
    return json.loads((FIXTURES / f"{nome}_resposta_llm.json").read_text(encoding="utf-8"))


def metadados_de(ref: dict) -> dict:
    d = ref["documento"]
    return {"categoria": d["categoria"], "assunto": d["assunto_declarado"], "data_entrega": d["data_entrega"],
            "codigo_cvm": d["companhia"]["codigo_cvm"], "nome": d["companhia"]["nome"]}


def sem_agente(saida: dict) -> dict:
    return {k: v for k, v in saida.items() if k != "agente"}


class TmpDirMixin:
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pdf = self.tmp / "doc.pdf"
        self.pdf.write_bytes(PDF_FALSO)


# ----------------------------------------------------------------------------------------------- taxonomia
class TaxonomiaTest(unittest.TestCase):
    def test_carrega_a_taxonomia_do_repo(self):
        t = tax.carregar()
        self.assertEqual(t.id, "cvm44_art2/1.0")
        self.assertEqual(len(t.classes), 23)
        self.assertIn("outro", t.codigos)
        self.assertIn("modificacao_projecoes", t.codigos)

    def test_texto_do_prompt_traz_cada_codigo_glosa_e_as_regras(self):
        t = tax.carregar()
        texto = t.texto_para_prompt()
        for c in t.classes:
            self.assertIn(c["codigo"], texto)
            self.assertIn(c["glosa"], texto)
            if c["texto_cvm"]:
                self.assertIn(c["texto_cvm"], texto)
        for regra in t.regras_de_uso:
            self.assertIn(regra, texto)

    def test_taxonomia_invalida(self):
        base = json.loads(tax.CAMINHO_PADRAO.read_text(encoding="utf-8"))

        def grava(dados):
            p = Path(tempfile.mkdtemp()) / "t.json"
            p.write_text(json.dumps(dados), encoding="utf-8")
            return p

        sem_outro = {**base, "classes": [c for c in base["classes"] if c["codigo"] != "outro"]}
        repetida = {**base, "classes": base["classes"] + [base["classes"][0]]}
        sem_glosa = {**base, "classes": [dict(base["classes"][0], glosa="")] + base["classes"][1:]}
        for nome, dados in (("sem outro", sem_outro), ("repetida", repetida), ("sem glosa", sem_glosa)):
            with self.subTest(caso=nome), self.assertRaises(tax.TaxonomiaInvalida):
                tax.carregar(grava(dados))


# ----------------------------------------------------------------------------------------------- descrição x trechos
class DescricaoTest(unittest.TestCase):
    TRECHOS = ["Em relação a Margem, estimava-se oscilação entre o mínimo de 34,0% e o máximo de 36,0% para o segmento Tenda, "
               "e entre o mínimo de 20,0% e o máximo de 24,0% para o segmento Alea. Divulgado em 16 de dezembro de 2024.",
               "Limites (%) Anterior Realizado 6M25 Tenda 34,0 36,0 36,6 ALEA 20,0 24,0 5,5"]

    def test_descricao_ok(self):
        d = "Margem da Tenda: faixa de 34,0% a 36,0%; realizado em 6M25: 36,6%. Divulgado em 16 de dezembro de 2024."
        self.assertEqual(rules.conferir_descricao(d, self.TRECHOS), [])

    def test_numero_ou_data_que_nao_esta_nos_trechos(self):
        problemas = rules.conferir_descricao("Margem de 35,0% divulgada em 3 de março de 2020.", self.TRECHOS)
        self.assertTrue(any("35,0" in p for p in problemas))
        self.assertTrue(any("3 de março de 2020" in p for p in problemas))

    def test_numero_e_comparado_inteiro_nao_por_pedaco(self):
        self.assertTrue(rules.conferir_descricao("margem de 36", ["margem de 36,6%"]))      # 36 não está em 36,6
        self.assertTrue(rules.conferir_descricao("margem de 6,6", ["margem de 36,6%"]))     # nem 6,6 em 36,6
        self.assertEqual(rules.conferir_descricao("margem de 36,6", ["margem de 36,6%."]), [])

    def test_descricao_sem_numero_sempre_passa(self):
        self.assertEqual(rules.conferir_descricao("O fogo foi controlado pelo Corpo de Bombeiros.", ["qualquer"]), [])

    def test_valores_so_os_da_descricao_com_confirmacao(self):
        d = "Faixa da Tenda de 34,0% a 36,0%; realizado em 6M25: 36,6%."
        v = rules.valores_da_evidencia(d, self.TRECHOS)
        self.assertEqual([(x["texto"][:5], x["qualificador"], x["segmento"], x["explicito"]) for x in v],
                         [("34,0%", "faixa", 0, True), ("36,6", "exato", 1, False)])
        self.assertTrue(all("20,0" not in x["texto"] for x in v))      # os números da Alea ficam de fora
        self.assertEqual(v[1]["numero"], 36.6)
        self.assertEqual(v[1]["tipo"], "percentual")

    def test_numero_nu_monetario_pela_leitura_da_descricao(self):
        trechos = ["Limites de Vendas (R$ Milhões) Realizado 6M25 Tenda 2.039,8 ALEA 244,5"]
        v = rules.valores_da_evidencia("Realizado em 6M25: R$ 2.039,8 milhões.", trechos)
        self.assertEqual([(x["texto"], x["numero"], x["moeda"], x["explicito"]) for x in v],
                         [("2.039,8", 2039800000, "BRL", False)])

    def test_descricao_sem_simbolo_nao_gera_valor(self):
        self.assertEqual(rules.valores_da_evidencia("Realizado em 6M25: 36,6.", self.TRECHOS), [])

    def test_datas_so_as_que_a_descricao_repete(self):
        d1 = rules.datas_da_evidencia("Divulgado em 16 de dezembro de 2024.", self.TRECHOS, "2025-01-01")
        self.assertEqual([(x["iso"], x["segmento"], x["posterior_ao_corte"]) for x in d1], [("2024-12-16", 0, False)])
        self.assertEqual(rules.datas_da_evidencia("Sem data.", self.TRECHOS, "2025-01-01"), [])

    def test_aviso_de_data_futura_vem_dos_trechos_mesmo_que_a_descricao_nao_repita(self):
        ev = {"id": "ev1", "descricao": "Sem data.", "datas": [], "segmentos": [{"trecho": "Divulgado em 5 de dezembro de 2025."}]}
        avisos = rules.derivar_avisos([ev], "2025-07-11")
        self.assertEqual([(a["codigo"], a["evidencia"], a["detalhe"]) for a in avisos],
                         [("data_citada_posterior_ao_corte", "ev1", "2025-12-05 > data_corte 2025-07-11")])
        self.assertEqual(rules.derivar_avisos([ev], "2026-01-01"), [])


# ----------------------------------------------------------------------------------------------- prompt e schema
class ExtratorPromptTest(unittest.TestCase):
    def setUp(self):
        self.t = tax.carregar()
        self.paginas = [" ".join(p) for p in _fixture("tenda_doc_paginas")]
        self.layouts = [(1, "Tenda   34,0   36,0"), (2, "Consolidado   360,0   400,0   289,4")]
        self.msgs = extrator.montar_mensagens(self.t, self.paginas, "Fato Relevante", "Revisão das projeções", self.layouts)
        self.user = self.msgs[1]["content"]

    def test_estrutura_das_mensagens(self):
        self.assertEqual([m["role"] for m in self.msgs], ["system", "user"])
        self.assertIn("Fato Relevante", self.user)
        self.assertIn("Revisão das projeções", self.user)

    def test_documento_inteiro_com_marcadores_de_pagina(self):
        for n, texto in enumerate(self.paginas, 1):
            self.assertIn(f"=== PÁGINA {n} ===", self.user)
            self.assertIn(texto, self.user)       # texto da página inteiro, sem cortar em frases

    def test_taxonomia_vai_no_prompt(self):
        for c in self.t.classes:
            self.assertIn(c["codigo"], self.user)
            self.assertIn(c["glosa"], self.user)

    def test_leitura_alinhada_e_so_apoio(self):
        self.assertIn("LEITURAS ALINHADAS DE TABELAS", self.user)
        self.assertIn("NÃO copie linhas deste bloco", self.user)
        self.assertIn("Consolidado   360,0   400,0   289,4", self.user)
        sem = extrator.montar_mensagens(self.t, self.paginas, None, None, None)[1]["content"]
        self.assertNotIn("LEITURAS ALINHADAS", sem)
        self.assertIn("não informada", sem)

    def test_instrucoes_essenciais_estao_no_sistema(self):
        s = self.msgs[0]["content"].lower()
        for frase in ("exatamente", "autossuficiente", "não lê o documento", "inteiro", "no máximo 12 evidências",
                      "mais importante para a menos importante", "400 caracteres", "nunca copie frases", "sem avaliar",
                      "outro", "descricao_outro", "somente em português", "cnpj"):
            self.assertIn(frase, s, frase)
        self.assertNotIn("âncora", s)
        self.assertNotIn("8 palavras", s)

    def test_schema_da_resposta_so_papeis_e_descricao_com_limites(self):
        s = extrator.schema_resposta(self.t)
        self.assertEqual(s["properties"]["evento_classe"]["properties"]["codigos"]["items"]["enum"], self.t.codigos)
        evidencias = s["properties"]["evidencias"]
        self.assertEqual(evidencias["maxItems"], extrator.MAX_EVIDENCIAS)
        item = evidencias["items"]
        self.assertEqual(item["properties"]["papeis"]["items"]["enum"], extrator.PAPEIS)
        self.assertEqual(sorted(item["required"]), ["descricao", "papeis"])
        self.assertEqual(sorted(item["properties"]), ["descricao", "papeis"])      # sem segmentos nem âncoras
        self.assertEqual(item["properties"]["descricao"]["maxLength"], extrator.MAX_DESCRICAO)
        reduzido = extrator.schema_resposta(self.t, extrator.MAX_EVIDENCIAS_REDUZIDO, extrator.DESCRICAO_REDUZIDA)
        self.assertEqual(reduzido["properties"]["evidencias"]["maxItems"], extrator.MAX_EVIDENCIAS_REDUZIDO)

    def test_max_tokens_proporcional_ao_documento(self):
        self.assertEqual(extrator.max_tokens_para(100), extrator.MIN_MAX_TOKENS)
        self.assertLess(extrator.max_tokens_para(2_000), 1_200)          # documento curto não precisa de 4096
        self.assertLess(extrator.max_tokens_para(2_000), extrator.max_tokens_para(20_000))

    def test_prompt_hash_estavel_e_sensivel_a_taxonomia(self):
        self.assertEqual(extrator.prompt_hash(self.t), extrator.prompt_hash(tax.carregar()))
        outra = tax.Taxonomia(self.t.taxonomia, "9.9", self.t.classes, self.t.regras_de_uso)
        self.assertNotEqual(extrator.prompt_hash(self.t), extrator.prompt_hash(outra))
        self.assertRegex(extrator.prompt_hash(self.t), r"^[0-9a-f]{64}$")


# ----------------------------------------------------------------------------------------------- fluxo do extrator
PAGINAS = [
    ["A Companhia informa que houve um incêndio em 08 de fevereiro de 2025 na planta de Duque de Caxias e que não há "
     "vítimas. A produção das demais unidades segue normal e o prejuízo estimado é de R$ 12 milhões até o fim do mês."],
    ["The Company informs that there was a fire at the plant of Duque de Caxias and that the production of the other "
     "units will continue as normal in the country."],
]
CANDIDATOS = segment.segmentar(PAGINAS)
DESC_FOGO = "A Companhia informa o incêndio ocorrido em 08 de fevereiro de 2025 na planta de Duque de Caxias, sem vítimas."
DESC_PREJ = "O prejuízo estimado é de R$ 12 milhões até o fim do mês e a produção das demais unidades segue normal."
DESC_SEM_NUMERO = "A produção das demais unidades segue normal."


def resp(evidencias, classe=None):
    return {"evento_classe": classe or {"codigos": ["outro"], "descricao_outro": "Incêndio sem paralisação"},
            "evidencias": evidencias}


EV_FOGO = {"papeis": ["fato_evento"], "descricao": DESC_FOGO}
EV_PREJ = {"papeis": ["quantificacao"], "descricao": DESC_PREJ}
EV_SEM_NUMERO = {"papeis": ["impacto_declarado"], "descricao": DESC_SEM_NUMERO}


class ApoioTest(unittest.TestCase):
    def test_o_apoio_traz_o_trecho_literal_que_contem_o_numero_e_a_data(self):
        trechos, erros = apoio.localizar_apoio(DESC_FOGO, CANDIDATOS)
        self.assertEqual(erros, [])
        self.assertEqual(len(trechos), 1)
        t = trechos[0]
        self.assertEqual(" ".join(PAGINAS[0])[t.char_inicio:t.char_fim], t.trecho)
        self.assertIn("08 de fevereiro de 2025", t.trecho)

    def test_descricao_sem_numero_nem_data_fica_sem_apoio(self):
        self.assertEqual(apoio.localizar_apoio(DESC_SEM_NUMERO, CANDIDATOS), ([], []))

    def test_numero_ou_data_inexistente_no_documento_e_erro(self):
        _, erros = apoio.localizar_apoio("O prejuízo é de R$ 15 milhões desde 3 de março de 2020.", CANDIDATOS)
        texto = " ".join(erros)
        self.assertIn("'15'", texto)
        self.assertIn("3 de março de 2020", texto)
        self.assertIn("não aparece no texto do documento", texto)

    def test_numero_fora_do_corpo_mas_no_documento_vale_sem_trecho_de_apoio(self):
        """A data do documento costuma estar só na assinatura: a descrição pode citá-la."""
        paginas = [["A Companhia informa o fato em linguagem geral e sem números nesta frase de abertura do documento."],
                   ["Rio de Janeiro, 28 de maio de 2025"]]
        candidatos = segment.segmentar(paginas)
        textos = [" ".join(p) for p in paginas]
        desc = "A Companhia informa o fato em 28 de maio de 2025."
        _, erros = apoio.localizar_apoio(desc, candidatos)                   # sem o texto do documento: erro
        self.assertTrue(erros)
        trechos, erros = apoio.localizar_apoio(desc, candidatos, textos)    # com ele: vale, sem apoio para a data
        self.assertEqual(erros, [])
        _, erros = apoio.localizar_apoio("A Companhia informa o fato em 29 de maio de 2031.", candidatos, textos)
        self.assertTrue(erros)                                               # inexistente em qualquer lugar: erro

    def test_numero_so_na_versao_em_ingles_nao_conta(self):
        candidatos = segment.segmentar([["A Companhia informa o fato em linguagem geral e sem números nesta frase."],
                                        ["The Company informs the fact of 77 plants in the country and for the market."]])
        _, erros = apoio.localizar_apoio("A empresa tem 77 plantas.", candidatos)
        self.assertEqual(len(erros), 1)

    def test_preferencia_pelo_texto_explicito_em_vez_do_numero_nu_da_tabela(self):
        candidatos = segment.segmentar([["A margem passou a oscilar entre o mínimo de 36,0% e o máximo de 37,0% no ano de 2025 para o segmento.",
                                         "Limites de Margem (%)", "Atual", "36,0", "37,0", "Realizado", "36,6"]])
        trechos, erros = apoio.localizar_apoio("Margem atual de 36,0% a 37,0%.", candidatos)
        self.assertEqual(erros, [])
        self.assertTrue(trechos[0].trecho.startswith("A margem passou a oscilar"))
        valores = rules.valores_da_evidencia("Margem atual de 36,0% a 37,0%.", [t.trecho for t in trechos])
        self.assertTrue(valores and valores[0]["explicito"])

    def test_cobertura_completa_os_numeros_que_a_confirmacao_nao_trouxe(self):
        trechos, erros = apoio.localizar_apoio(DESC_FOGO + " " + DESC_PREJ, CANDIDATOS)
        self.assertEqual(erros, [])
        self.assertEqual([t.pagina for t in trechos], [1, 1])      # as duas frases, na ordem do documento
        self.assertLess(trechos[0].char_inicio, trechos[1].char_inicio)


class ExtratorFluxoTest(unittest.TestCase):
    def setUp(self):
        self.t = tax.carregar()
        self.msgs = extrator.montar_mensagens(self.t, [" ".join(p) for p in PAGINAS], "Fato Relevante", "Incêndio")

    def rodar(self, respostas, **kw):
        falso = respostas if isinstance(respostas, llm.LLMFalso) else llm.LLMFalso(respostas)
        return extrator.extrair(falso, self.msgs, self.t, CANDIDATOS, **kw), falso

    def test_caminho_feliz_mantem_a_ordem_do_llm_e_acha_o_apoio(self):
        r, falso = self.rodar([resp([EV_PREJ, EV_FOGO, EV_SEM_NUMERO])])     # a ordem do LLM é a de importância
        self.assertEqual(len(falso.chamadas), 1)
        self.assertEqual([e.descricao for e in r.evidencias], [DESC_PREJ, DESC_FOGO, DESC_SEM_NUMERO])
        seg = r.evidencias[0].segmentos[0]
        self.assertEqual(" ".join(PAGINAS[0])[seg.char_inicio:seg.char_fim], seg.trecho)
        self.assertTrue(seg.trecho.startswith("A produção das demais") and seg.trecho.endswith("até o fim do mês."))
        self.assertEqual(r.evidencias[2].segmentos, [])                     # sem número nem data: sem apoio
        self.assertEqual((r.evento_classe, r.classe_origem, r.rejeitadas), (["outro"], "llm", []))
        self.assertEqual(r.descricao_outro, "Incêndio sem paralisação")

    def test_resposta_com_cerca_de_markdown_e_aceita(self):
        r, _ = self.rodar(["```json\n" + json.dumps(resp([EV_FOGO])) + "\n```"])
        self.assertEqual(len(r.evidencias), 1)

    def test_max_tokens_e_repassado_ao_cliente_e_so_quando_informado(self):
        _, falso = self.rodar([resp([EV_FOGO])], max_tokens=777)
        self.assertEqual(falso.max_tokens_pedidos, [777])
        _, falso = self.rodar([resp([EV_FOGO])])
        self.assertEqual(falso.max_tokens_pedidos, [None])

    def test_json_invalido_pede_de_novo_com_o_erro_na_conversa(self):
        r, falso = self.rodar(["isto não é json", resp([EV_FOGO])])
        self.assertEqual((r.tentativas, len(falso.chamadas)), (2, 2))
        ultimas = falso.chamadas[1][0]
        self.assertEqual(ultimas[-2]["role"], "assistant")
        self.assertIn("JSON inválido", ultimas[-1]["content"])

    def test_json_invalido_sempre_levanta(self):
        with self.assertRaises(extrator.RespostaInvalida) as ctx:
            self.rodar(["nada", "nada", "nada"])
        self.assertIn("3 tentativas", str(ctx.exception))

    def test_schema_invalido_papel_inexistente(self):
        ruim = resp([dict(EV_FOGO, papeis=["relevante_para_risco"])])
        r, falso = self.rodar([ruim, resp([EV_FOGO])])
        self.assertEqual(r.tentativas, 2)
        with self.assertRaises(extrator.RespostaInvalida):
            self.rodar([ruim, ruim, ruim])

    def test_resposta_com_segmentos_ou_ancoras_e_recusada_pelo_schema(self):
        com_seg = resp([dict(EV_FOGO, segmentos=[{"pagina": 1, "inicio": "a", "fim": "b"}])])
        r, falso = self.rodar([com_seg, resp([EV_FOGO])])
        self.assertEqual(r.tentativas, 2)

    def test_mais_evidencias_que_o_limite_e_recusado_e_o_schema_enviado_tem_o_limite(self):
        demais = resp([EV_FOGO] * (extrator.MAX_EVIDENCIAS + 1))
        r, falso = self.rodar([demais, resp([EV_FOGO])])
        self.assertEqual(r.tentativas, 2)
        self.assertEqual(falso.chamadas[0][1]["properties"]["evidencias"]["maxItems"], extrator.MAX_EVIDENCIAS)
        self.assertIn("too long", falso.chamadas[1][0][-1]["content"])

    def test_descricao_acima_do_limite_e_recusada(self):
        longa = resp([dict(EV_FOGO, descricao="A Companhia informa o fato. " * 40)])
        r, _ = self.rodar([longa, resp([EV_FOGO])])
        self.assertEqual(r.tentativas, 2)

    def test_resposta_cortada_pede_menos_e_nao_devolve_o_lixo_ao_modelo(self):
        falso = llm.LLMFalso(['{"evento_classe": {"codigos": ["outro"', resp([EV_FOGO])], finish_reasons=["length", "stop"])
        r, _ = self.rodar(falso)
        self.assertEqual((r.tentativas, r.respostas_cortadas, len(r.evidencias)), (2, 1, 1))
        segunda = falso.chamadas[1][0]
        self.assertEqual(len(segunda), len(self.msgs))                                  # sem a resposta quebrada na conversa
        self.assertNotIn("assistant", [m["role"] for m in segunda])
        self.assertIn("CORTADA", segunda[-1]["content"])
        self.assertIn(str(extrator.MAX_EVIDENCIAS_REDUZIDO), segunda[-1]["content"])
        self.assertIn(self.msgs[-1]["content"], segunda[-1]["content"])               # o pedido original continua lá
        self.assertEqual(falso.chamadas[1][1]["properties"]["evidencias"]["maxItems"], extrator.MAX_EVIDENCIAS_REDUZIDO)

    def test_json_quebrado_sem_ser_por_tamanho_continua_devolvendo_a_resposta_ao_modelo(self):
        falso = llm.LLMFalso(["lixo", resp([EV_FOGO])], finish_reasons=["stop", "stop"])
        r, _ = self.rodar(falso)
        self.assertEqual((r.respostas_cortadas, falso.chamadas[1][0][-2]["role"]), (0, "assistant"))

    def test_numero_inventado_na_descricao_gera_reparo(self):
        inventada = dict(EV_PREJ, descricao=DESC_PREJ.replace("R$ 12 milhões", "R$ 15 milhões"))
        r, falso = self.rodar([resp([inventada]), {"evidencias": [EV_PREJ]}])
        pedido = falso.chamadas[1][0][-1]["content"]
        self.assertIn("REJEITADAS", pedido)
        self.assertIn("15", pedido)
        self.assertIn("não aparece no texto do documento", pedido)
        self.assertEqual((r.reparos, r.rejeitadas), (1, []))
        self.assertEqual(r.evidencias[0].descricao, DESC_PREJ)
        self.assertEqual(falso.chamadas[1][1]["required"], ["evidencias"])      # schema do reparo: só evidências

    def test_evidencia_reparada_volta_a_sua_posicao_de_importancia(self):
        inventada = dict(EV_FOGO, descricao=DESC_FOGO.replace("2025", "2031"))
        r, _ = self.rodar([resp([inventada, EV_PREJ]), {"evidencias": [EV_FOGO]}])
        self.assertEqual([e.descricao for e in r.evidencias], [DESC_FOGO, DESC_PREJ])

    def test_reparo_ainda_invalido_descarta_e_registra(self):
        errada = dict(EV_FOGO, descricao=DESC_FOGO.replace("2025", "2031"))
        r, _ = self.rodar([resp([errada, EV_PREJ]), {"evidencias": [errada]}])
        self.assertEqual([e.descricao for e in r.evidencias], [DESC_PREJ])
        self.assertEqual(len(r.rejeitadas), 1)
        self.assertIn("2031", " ".join(r.rejeitadas[0]["erros"]))

    def test_reparo_que_vem_invalido_descarta(self):
        errada = dict(EV_FOGO, descricao=DESC_FOGO.replace("2025", "2031"))
        r, _ = self.rodar([resp([errada]), "lixo"])
        self.assertEqual((len(r.evidencias), len(r.rejeitadas)), (0, 1))
        self.assertIn("o reparo veio inválido", r.rejeitadas[0]["erros"])

    def test_sem_reparos_permitidos(self):
        errada = dict(EV_FOGO, descricao=DESC_FOGO.replace("2025", "2031"))
        r, falso = self.rodar([resp([errada])], max_reparos=0)
        self.assertEqual((len(falso.chamadas), len(r.rejeitadas)), (1, 1))

    def test_classe_invalida_vira_outro_e_preserva_as_evidencias(self):
        ruim = resp([EV_FOGO], classe={"codigos": ["classe_que_nao_existe"]})
        r, falso = self.rodar([ruim, ruim, ruim])
        self.assertEqual((r.evento_classe, r.classe_origem, r.tentativas), (["outro"], "fallback_outro", 3))
        self.assertEqual(len(r.evidencias), 1)

    def test_outro_combinado_e_normalizado(self):
        r, _ = self.rodar([resp([EV_FOGO], classe={"codigos": ["outro", "modificacao_projecoes"]})])
        self.assertEqual((r.evento_classe, r.classe_origem), (["modificacao_projecoes"], "normalizada"))
        self.assertIsNone(r.descricao_outro)

    def test_descricao_outro_so_com_outro(self):
        r, _ = self.rodar([resp([EV_FOGO], classe={"codigos": ["modificacao_projecoes"], "descricao_outro": "x"})])
        self.assertIsNone(r.descricao_outro)


# ----------------------------------------------------------------------------------------------- pipeline
class PipelineV2Test(TmpDirMixin, unittest.TestCase):
    def rodar(self, nome="cosan", respostas=None, paginas=None, layout="auto", diag=None, **kw):
        caso = CASOS[nome]
        ref = exemplo(nome)
        paginas = paginas if paginas is not None else _fixture(caso["paginas"])
        lay = (_fixture(caso["layout"]) if caso["layout"] else None) if layout == "auto" else layout
        falso = kw.pop("llm", None) or llm.LLMFalso(respostas if respostas is not None else [resposta_llm(nome)],
                                                    modelo="referencia-manual-claude-sonnet-5-5")
        args = dict(llm=falso, arquivo_local=self.pdf, metadados=metadados_de(ref), manifesto=self.tmp / "nao_existe.sqlite",
                    extrator_texto=lambda _p: paginas, extrator_layout=(lambda _p: lay) if lay is not None else None,
                    diagnostico=diag)
        args.update(kw)
        return pipeline.gerar_evidencias(caso["protocolo"], 1, caso["corte"], **args), falso

    def assertValida(self, saida, nome=None):
        self.assertEqual(contrato.erros_schema(saida), [])
        self.assertEqual(contrato.erros_semanticos(saida), [])
        if nome:
            self.assertEqual(contrato.erros_contra_paginas(saida, [" ".join(p) for p in _fixture(CASOS[nome]["paginas"])]), [])

    def test_os_tres_exemplos_do_contrato_saem_identicos(self):
        """Código + a resposta do LLM falso = exemplo do contrato, campo a campo (menos o bloco agente)."""
        for nome in CASOS:
            with self.subTest(caso=nome):
                saida, _ = self.rodar(nome)
                self.assertValida(saida, nome)
                self.assertEqual(saida["documento"]["sha256"], SHA_FALSO)   # o PDF aqui é falso; o real: RealPdfTest
                saida["documento"]["sha256"] = exemplo(nome)["documento"]["sha256"]
                self.assertEqual(sem_agente(saida), sem_agente(exemplo(nome)))

    def test_bloco_agente_e_metadados_do_prompt(self):
        saida, falso = self.rodar("cosan")
        ag = saida["agente"]
        self.assertEqual(ag["modelo"], "referencia-manual-claude-sonnet-5-5")
        self.assertRegex(ag["prompt_hash"], r"^[0-9a-f]{64}$")
        self.assertEqual(set(ag["duracao_ms"]), {"extracao", "llm", "verificacao"})
        self.assertEqual(saida["modo"], "completo")
        self.assertEqual(saida["schema_version"], "2.1")

    def test_uma_unica_chamada_com_o_documento_inteiro_e_sem_leitura_alinhada_quando_nao_ha_tabela(self):
        _, falso = self.rodar("cosan")
        self.assertEqual(len(falso.chamadas), 1)
        user = falso.chamadas[0][0][1]["content"]
        self.assertIn("=== PÁGINA 1 ===", user)
        self.assertIn("=== PÁGINA 2 ===", user)
        self.assertNotIn("LEITURAS ALINHADAS", user)

    def test_tabelas_vao_ao_prompt_como_leitura_alinhada(self):
        _, falso = self.rodar("tenda")
        user = falso.chamadas[0][0][1]["content"]
        self.assertIn("LEITURAS ALINHADAS DE TABELAS", user)
        linha = next(l for l in user.split("\n") if l.strip().startswith("Consolidado"))
        self.assertEqual(linha.split(), ["Consolidado", "360,0", "400,0", "289,4"])

    def test_aviso_de_ordem_so_na_evidencia_da_tabela_duvidosa(self):
        saida, _ = self.rodar("tenda")
        avisos = [(a["codigo"], a["evidencia"]) for a in saida["avisos"]]
        self.assertEqual(avisos, [("texto_parcial", "ev6")])
        self.assertIn("fora da ordem de leitura", saida["avisos"][0]["detalhe"])

    def test_sem_layout_nao_ha_aviso_de_ordem(self):
        saida, falso = self.rodar("tenda", layout=None)
        self.assertEqual(saida["avisos"], [])
        self.assertNotIn("LEITURAS ALINHADAS", falso.chamadas[0][0][1]["content"])
        self.assertEqual(saida["status"], "ok")

    def test_layout_que_falha_nao_derruba_o_pipeline(self):
        def quebra(_p):
            raise extract.ExtracaoErro("pdftotext -layout falhou")

        saida, _ = self.rodar("tenda", extrator_layout=quebra)
        self.assertEqual(saida["status"], "ok")
        self.assertEqual(saida["avisos"], [])

    def test_descricao_outro_vai_so_ao_diagnostico(self):
        diag = {}
        saida, _ = self.rodar("cosan", diag=diag)
        self.assertNotIn("descricao_outro", json.dumps(saida))
        self.assertEqual(diag["descricao_outro"], "Incêndio em planta de controlada sem paralisação declarada")
        self.assertEqual(diag["classe_origem"], "llm")

    def test_diagnostico_traz_cobertura_tentativas_e_rejeicoes(self):
        diag = {}
        self.rodar("mrv", diag=diag)
        self.assertEqual((diag["tentativas"], diag["reparos"], diag["rejeitadas"]), (1, 0, []))
        self.assertEqual(diag["cobertura"]["taxa"], 1.0)
        self.assertEqual(set(diag["duracao_ms"]), {"extracao", "llm", "verificacao"})

    def test_classe_com_falha_do_modelo_vira_outro_no_contrato(self):
        resp_ = copy.deepcopy(resposta_llm("mrv"))
        resp_["evento_classe"] = {"codigos": ["inventada"]}
        diag = {}
        saida, _ = self.rodar("mrv", respostas=[resp_] * 3, diag=diag)
        self.assertEqual(saida["evento_classe"]["codigos"], ["outro"])
        self.assertEqual(diag["classe_origem"], "fallback_outro")
        self.assertValida(saida)

    def test_evidencia_rejeitada_nao_aparece_no_contrato(self):
        resp_ = copy.deepcopy(resposta_llm("mrv"))
        resp_["evidencias"][1]["descricao"] += " Margem de 99,9%."
        saida, _ = self.rodar("mrv", respostas=[resp_, {"evidencias": [resp_["evidencias"][1]]}])
        self.assertEqual(len(saida["evidencias"]), 3)
        self.assertNotIn("99,9", json.dumps(saida))
        self.assertValida(saida)

    def test_data_futura_gera_aviso_mesmo_sem_repetir_na_descricao(self):
        resp_ = copy.deepcopy(resposta_llm("mrv"))
        resp_["evidencias"][0]["descricao"] = "A MRV comunica, em 11 de julho de 2025, a revisão estratégica da subsidiária Resia."
        saida, _ = self.rodar("mrv", respostas=[resp_])
        self.assertEqual([d["iso"] for d in saida["evidencias"][0]["datas"]], ["2025-07-11"])    # só a que a descrição repete
        self.assertEqual([(a["codigo"], a["evidencia"]) for a in saida["avisos"]], [("data_citada_posterior_ao_corte", "ev1")])

    def test_sem_numero_nem_data_nao_ha_trecho_de_apoio_nem_aviso_de_data(self):
        resp_ = copy.deepcopy(resposta_llm("mrv"))
        resp_["evidencias"][0]["descricao"] = "A MRV comunica a revisão estratégica da subsidiária Resia."
        saida, _ = self.rodar("mrv", respostas=[resp_])
        self.assertEqual((saida["evidencias"][0]["segmentos"], saida["evidencias"][0]["datas"], saida["avisos"]), ([], [], []))
        self.assertValida(saida)

    def test_max_tokens_pedido_acompanha_o_tamanho_do_documento(self):
        diag = {}
        _, falso = self.rodar("cosan", diag=diag)
        total = sum(len(extract.texto_pagina(p)) for p in _fixture("cosan_paginas"))
        self.assertEqual(falso.max_tokens_pedidos, [extrator.max_tokens_para(total)])
        self.assertEqual((diag["max_tokens_pedido"], diag["respostas_cortadas"]), (extrator.max_tokens_para(total), 0))

    def test_trecho_com_portugues_e_ingles_misturados_gera_aviso(self):
        misto = ("A Companhia agradece o Sr. Chen pelo seu comprometimento durante o seu mandato em 16 de outubro de 2024 "
                 "The Company would like to laud Mr. Chen for his dedication during his period at the Company in Brazil.")
        paginas = [[misto, "Texto de apoio em português que descreve o fato de que trata o documento em questão."]]
        self.assertEqual(segment.idioma_do_texto(misto), "misto")
        resp_ = resp([{"papeis": ["fato_evento"],
                       "descricao": "A Companhia agradece o Sr. Chen pelo comprometimento em 16 de outubro de 2024."}])
        saida, _ = self.rodar("cosan", respostas=[resp_], paginas=paginas)
        self.assertEqual([a["detalhe"] for a in saida["avisos"]], [pipeline.DETALHE_MISTO])

    # ---- status
    def test_documento_fora_do_corpus(self):
        saida = pipeline.gerar_evidencias("INEXISTENTE", 1, "2025-01-01", llm=llm.LLMFalso([]),
                                          manifesto=self.tmp / "nao_existe.sqlite")
        self.assertEqual(saida["status"], "falha")
        self.assertIsNone(saida["documento"]["sha256"])
        self.assertNotIn("evento_classe", saida)
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_texto_insuficiente_nao_chama_o_llm(self):
        saida, falso = self.rodar("cosan", paginas=[["Imagem escaneada"]] * 6)
        self.assertEqual(saida["status"], "texto_insuficiente")
        self.assertEqual(falso.chamadas, [])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_extracao_falha(self):
        def quebra(_p):
            raise extract.ExtracaoErro("pdftotext falhou")

        saida, falso = self.rodar("cosan", extrator_texto=quebra)
        self.assertEqual((saida["status"], falso.chamadas), ("falha", []))
        self.assertIn("extração", saida["motivo_status"])

    def test_llm_fora_do_ar(self):
        def cai(_m, _s):
            raise llm.LLMErro("chamada ao LLM falhou: conexão recusada")

        saida, _ = self.rodar("cosan", llm=llm.LLMFalso(cai))
        self.assertEqual(saida["status"], "falha")
        self.assertIn("conexão recusada", saida["motivo_status"])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_resposta_do_llm_fora_do_formato(self):
        saida, _ = self.rodar("cosan", respostas=["lixo", "lixo", "lixo"])
        self.assertEqual(saida["status"], "falha")
        self.assertIn("resposta do LLM inválida", saida["motivo_status"])

    def test_llm_sem_nenhuma_evidencia_valida(self):
        saida, _ = self.rodar("cosan", respostas=[resp([])])
        self.assertEqual(saida["status"], "evidencia_insuficiente")
        self.assertEqual(saida["evidencias"], [])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_documento_grande_demais_para_a_chamada_unica(self):
        grande = [["palavra de que trata o texto " * 100] * 300]
        saida, falso = self.rodar("cosan", paginas=grande)
        self.assertEqual((saida["status"], falso.chamadas), ("falha", []))
        self.assertIn("documento longo", saida["motivo_status"])

    def test_pagina_vazia_gera_texto_parcial_do_documento(self):
        saida, _ = self.rodar("cosan", paginas=_fixture("cosan_paginas") + [[]])
        self.assertEqual([(a["codigo"], a["evidencia"]) for a in saida["avisos"]], [("texto_parcial", None)])
        self.assertValida(saida)

    def test_data_corte_obrigatoria_e_iso(self):
        for corte in ("", "10/02/2025", None):
            with self.subTest(corte=corte), self.assertRaises(ValueError):
                pipeline.gerar_evidencias("P", 1, corte, llm=llm.LLMFalso([]))


# ----------------------------------------------------------------------------------------------- diagnóstico
class DiagnosticoTest(unittest.TestCase):
    def setUp(self):
        self.paginas = _fixture("tenda_doc_paginas")
        self.ev = exemplo("tenda")["evidencias"]

    def test_cobertura_total_no_exemplo(self):
        c = diagnostico.cobertura(self.paginas, self.ev, "2025-08-07")
        self.assertEqual((c["frases_com_valor_ou_data"], c["cobertas"]), (11, 10))
        self.assertIn("lucro do ano", c["frases_nao_cobertas"][0]["trecho"])      # R$ 360 e R$ 400 sem a casa decimal

    def test_evidencia_que_some_derruba_a_cobertura_e_lista_o_que_faltou(self):
        sem = [e for e in self.ev if e["id"] not in ("ev4", "ev5")]        # as de vendas líquidas
        c = diagnostico.cobertura(self.paginas, sem, "2025-08-07")
        self.assertLess(c["taxa"], 1.0)
        achados = " ".join(f["trecho"] for f in c["frases_nao_cobertas"])
        self.assertIn("Vendas Líquidas", achados)

    def test_sem_evidencias_cobertura_zero(self):
        c = diagnostico.cobertura(self.paginas, [], "2025-08-07")
        self.assertEqual((c["cobertas"], c["taxa"]), (0, 0.0))

    def test_documento_sem_valor_nem_data(self):
        c = diagnostico.cobertura([["A companhia informa o fato de que trata em linguagem geral e sem números."]], [], "2025-01-01")
        self.assertIsNone(c["taxa"])


# ----------------------------------------------------------------------------------------------- cliente HTTP
class ClienteLLMTest(unittest.TestCase):
    def cliente(self, **kw):
        return llm.ClienteOpenAI(llm.ConfigLLM(base_url="http://srv:8000/v1/", modelo="qwen-teste", **kw))

    def resposta(self, conteudo="{}", status=200):
        r = mock.Mock(status_code=status)
        r.json.return_value = {"choices": [{"message": {"content": conteudo}}]}
        r.raise_for_status.side_effect = None if status < 400 else llm.requests.HTTPError("erro")
        return r

    def test_envia_modelo_mensagens_temperatura_e_schema(self):
        msgs = [{"role": "user", "content": "oi"}]
        with mock.patch.object(llm.requests, "post", return_value=self.resposta('{"a": 1}')) as post:
            saida = self.cliente().completar(msgs, {"type": "object"})
        self.assertEqual(saida, '{"a": 1}')
        args, kwargs = post.call_args
        self.assertEqual(args[0], "http://srv:8000/v1/chat/completions")
        corpo = json.loads(kwargs["data"])
        self.assertEqual((corpo["model"], corpo["messages"], corpo["temperature"]), ("qwen-teste", msgs, 0.0))
        self.assertEqual(corpo["response_format"]["type"], "json_schema")
        self.assertEqual(corpo["response_format"]["json_schema"]["schema"], {"type": "object"})
        self.assertNotIn("Authorization", kwargs["headers"])

    def test_max_tokens_do_pedido_respeita_o_teto_da_config(self):
        with mock.patch.object(llm.requests, "post", return_value=self.resposta()) as post:
            c = self.cliente(max_tokens=4096)
            c.completar([], None)
            self.assertEqual(json.loads(post.call_args.kwargs["data"])["max_tokens"], 4096)       # sem pedido: o teto
            c.completar([], None, max_tokens=900)
            self.assertEqual(json.loads(post.call_args.kwargs["data"])["max_tokens"], 900)        # pedido menor vale
            c.completar([], None, max_tokens=99999)
            self.assertEqual(json.loads(post.call_args.kwargs["data"])["max_tokens"], 4096)       # nunca passa do teto

    def test_penalidade_de_repeticao_e_corpo_extra_so_quando_configurados(self):
        with mock.patch.object(llm.requests, "post", return_value=self.resposta()) as post:
            self.cliente().completar([], None)
            corpo = json.loads(post.call_args.kwargs["data"])
            self.assertNotIn("frequency_penalty", corpo)
            self.assertNotIn("repeat_penalty", corpo)
            self.cliente(frequency_penalty=0.3, extra_body={"repeat_penalty": 1.1}).completar([], None)
            corpo = json.loads(post.call_args.kwargs["data"])
            self.assertEqual((corpo["frequency_penalty"], corpo["repeat_penalty"]), (0.3, 1.1))

    def test_guarda_o_finish_reason_da_ultima_resposta(self):
        r = self.resposta('{"a": 1}')
        r.json.return_value = {"choices": [{"message": {"content": '{"a":'}, "finish_reason": "length"}]}
        c = self.cliente()
        with mock.patch.object(llm.requests, "post", return_value=r):
            c.completar([], None)
        self.assertEqual(c.ultimo_finish_reason, "length")
        with mock.patch.object(llm.requests, "post", return_value=self.resposta()):
            c.completar([], None)
        self.assertIsNone(c.ultimo_finish_reason)                      # resposta sem o campo: não herda o anterior

    def test_response_format_none_e_json_object(self):
        with mock.patch.object(llm.requests, "post", return_value=self.resposta()) as post:
            self.cliente(response_format="none").completar([], {"type": "object"})
            self.assertNotIn("response_format", json.loads(post.call_args.kwargs["data"]))
            self.cliente(response_format="json_object").completar([], None)
            self.assertEqual(json.loads(post.call_args.kwargs["data"])["response_format"], {"type": "json_object"})

    def test_chave_vem_da_variavel_de_ambiente_e_nao_do_arquivo(self):
        with mock.patch.dict(os.environ, {"CHAVE_TESTE": "segredo"}), \
                mock.patch.object(llm.requests, "post", return_value=self.resposta()) as post:
            self.cliente(api_key_env="CHAVE_TESTE").completar([], None)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer segredo")

    def test_erros_viram_llmerro(self):
        for efeito in (llm.requests.ConnectionError("recusada"), llm.requests.Timeout("lento")):
            with self.subTest(efeito=type(efeito).__name__), mock.patch.object(llm.requests, "post", side_effect=efeito):
                with self.assertRaises(llm.LLMErro):
                    self.cliente().completar([], None)
        with mock.patch.object(llm.requests, "post", return_value=self.resposta(status=500)), self.assertRaises(llm.LLMErro):
            self.cliente().completar([], None)
        with mock.patch.object(llm.requests, "post", return_value=self.resposta(conteudo="  ")), self.assertRaises(llm.LLMErro):
            self.cliente().completar([], None)
        malformada = mock.Mock()
        malformada.json.return_value = {"sem": "choices"}
        with mock.patch.object(llm.requests, "post", return_value=malformada), self.assertRaises(llm.LLMErro):
            self.cliente().completar([], None)

    def test_config_do_repo_nao_tem_segredo_e_exige_base_url_e_modelo(self):
        cfg = llm.carregar_config()
        self.assertTrue(cfg.base_url.startswith("http"))
        self.assertIsNone(cfg.api_key_env)
        texto = llm.CONFIG_PADRAO.read_text(encoding="utf-8").lower()
        for proibido in ("sk-", "bearer", "password", "senha"):
            self.assertNotIn(proibido, texto)
        p = Path(tempfile.mkdtemp()) / "c.yml"
        p.write_text("llm:\n  base_url: http://x\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            llm.carregar_config(p)

    def test_llm_falso_sem_resposta_e_por_funcao(self):
        with self.assertRaises(llm.LLMErro):
            llm.LLMFalso([]).completar([], None)
        self.assertEqual(llm.LLMFalso(lambda m, s: {"x": 1}).completar([], None), '{"x": 1}')


# ----------------------------------------------------------------------------------------------- CLI
class CLITest(TmpDirMixin, unittest.TestCase):
    def test_cli_grava_saida_e_diagnostico_e_devolve_codigo_de_erro(self):
        from evidencias.__main__ import main

        cfg = self.tmp / "c.yml"
        cfg.write_text("llm:\n  base_url: http://x\n  modelo: m\n", encoding="utf-8")
        saida, diag = self.tmp / "saida.json", self.tmp / "diag.json"
        # o PDF é falso (o poppler falha), então o status é "falha": o que importa é o encanamento da CLI
        with mock.patch.object(llm, "ClienteOpenAI", lambda config: llm.LLMFalso([])):
            codigo = main(["--protocolo", "X", "--data-corte", "2025-01-01", "--config", str(cfg), "--arquivo-local",
                           str(self.pdf), "--manifesto", str(self.tmp / "nao.sqlite"), "--saida", str(saida),
                           "--diagnostico", str(diag)])
        self.assertEqual(codigo, 1)
        dados = json.loads(saida.read_text(encoding="utf-8"))
        self.assertEqual(dados["schema_version"], "2.1")
        self.assertIn(dados["status"], ("falha", "texto_insuficiente"))
        self.assertEqual(contrato.erros_schema(dados), [])
        self.assertTrue(diag.exists())
        self.assertFalse(saida.with_suffix(".json.part").exists())

    def test_cli_sem_data_corte_e_erro(self):
        from evidencias.__main__ import main

        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
            main(["--protocolo", "X"])
        self.assertEqual(ctx.exception.code, 2)


# ----------------------------------------------------------------------------------------------- PDFs reais
@unittest.skipUnless(shutil.which("pdftotext"), "poppler (pdftotext) não instalado")
class RealPdfTest(unittest.TestCase):
    """Poppler de verdade em PDFs de tmp/ (ignorado pelo Git). Pulado se os PDFs não existirem."""

    def test_pdf_real_reproduz_o_exemplo_inclusive_o_sha256(self):
        for nome, caso in CASOS.items():
            with self.subTest(caso=nome):
                pdf = RAIZ / "tmp" / "evidencias_proto" / caso["pdf"]
                if not pdf.exists():
                    self.skipTest(f"{pdf.name} ausente")
                ref = exemplo(nome)
                saida = pipeline.gerar_evidencias(caso["protocolo"], 1, caso["corte"],
                                                  llm=llm.LLMFalso([resposta_llm(nome)], modelo="referencia-manual-claude-sonnet-5-5"),
                                                  arquivo_local=pdf, metadados=metadados_de(ref),
                                                  manifesto=Path("/nao/existe.sqlite"))
                self.assertEqual(saida["status"], "ok")
                self.assertEqual(contrato.erros_schema(saida) + contrato.erros_semanticos(saida), [])
                self.assertEqual(sem_agente(saida), sem_agente(ref))


if __name__ == "__main__":
    unittest.main()
