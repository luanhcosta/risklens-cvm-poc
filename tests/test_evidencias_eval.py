"""Testes offline do LLM falso heurístico (`evidencias.dev`) e do harness (`evidencias.eval`).

Texto das páginas vem de fixtures (sem PDF); o PDF em disco é um arquivo mínimo falso (só passa na validação de
integridade). Só `RealPdfTest` usa PDFs reais de tmp/ (ignorados pelo Git) e é pulado se não existirem.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evidencias import apoio, dev, eval as harness, extract, extrator, llm, pipeline, segment, taxonomia as tax

RAIZ = Path(__file__).resolve().parents[1]
FIXTURES = RAIZ / "tests" / "fixtures" / "evidencias"
CORTES = {"cosan": "2025-02-10", "mrv": "2025-07-11", "tenda": "2025-08-07"}
FIXTURE_DE = {"cosan": "cosan_paginas", "mrv": "mrv_paginas", "tenda": "tenda_doc_paginas"}
META = {"categoria": "Fato Relevante", "assunto": "Teste", "data_entrega": "2025-02-10", "codigo_cvm": "1",
        "nome": "EMPRESA TESTE S.A."}


def paginas_de(nome: str) -> list[list[str]]:
    return json.loads((FIXTURES / f"{FIXTURE_DE[nome]}.json").read_text(encoding="utf-8"))["paginas"]


def textos_de(nome: str) -> list[str]:
    return [extract.texto_pagina(p) for p in paginas_de(nome)]


def pdf_falso(n: int = 0) -> bytes:
    """PDF mínimo e válido para o corpus; `n` o torna distinto (sha256 diferente)."""
    return b"%PDF-1.4\n%" + str(n).encode() + b"\n1 0 obj\n<< >>\nendobj\ntrailer\n<< >>\n%%EOF\n"


class TmpMixin:
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.paginas_por_arquivo: dict[str, list[list[str]]] = {}

    def entrada(self, nome: str, n: int = 0, *, com_metadados: bool = True, paginas=None) -> dict:
        arq = self.tmp / f"{nome}_{n}.pdf"
        arq.write_bytes(pdf_falso(n))
        self.paginas_por_arquivo[arq.name] = paginas if paginas is not None else paginas_de(nome)
        return {"arquivo": arq, "protocolo": f"{nome}-{n}", "versao": 1, "data_corte": CORTES.get(nome, "2025-02-10"),
                "metadados": dict(META) if com_metadados else {}}

    def extrator(self, caminho):
        return self.paginas_por_arquivo[Path(caminho).name]

    def avaliar(self, entradas, falhas=None):
        return harness.avaliar(entradas, lambda: dev.LLMFalsoHeuristico(falhas=falhas), rotulo_llm="falso-heuristico",
                               falhas=falhas, extrator_texto=self.extrator, extrator_layout=None)


def mensagens_do(nome: str) -> list[dict]:
    return extrator.montar_mensagens(tax.carregar(), textos_de(nome), "Fato Relevante", "Incêndio em planta")


# ----------------------------------------------------------------------------------------------- LLM falso
class HeuristicoTest(unittest.TestCase):
    def test_le_as_paginas_do_proprio_prompt(self):
        self.assertEqual(dev.paginas_do_prompt(mensagens_do("mrv")), textos_de("mrv"))

    def test_pagina_vazia_no_meio_mantem_a_numeracao(self):
        msgs = extrator.montar_mensagens(tax.carregar(), ["primeira página.", "", "terceira página."], None, None)
        self.assertEqual(dev.paginas_do_prompt(msgs), ["primeira página.", "", "terceira página."])

    def test_so_papeis_e_descricao_e_cada_descricao_tem_base_no_documento(self):
        for nome in FIXTURE_DE:
            candidatos = segment.segmentar(paginas_de(nome))
            for ev in dev.extracao_mecanica(textos_de(nome)):
                self.assertEqual(sorted(ev), ["descricao", "papeis"])
                _, erros = apoio.localizar_apoio(ev["descricao"], candidatos)
                self.assertEqual(erros, [], (nome, ev["descricao"][:80]))

    def test_ignora_cabecalho_cadastral_e_linha_de_local_e_data(self):
        textos = ["Empresa Teste S.A. CNPJ 02.429.144/0001-93 Companhia Aberta de capital aberto no país inteiro. "
                  "A Companhia informa que aprovou a distribuição de R$ 10 milhões aos acionistas. "
                  "Campinas, 16 de outubro de 2025."]
        descricoes = [e["descricao"] for e in dev.extracao_mecanica(textos)]
        self.assertEqual(descricoes, ["A Companhia informa que aprovou a distribuição de R$ 10 milhões aos acionistas."])

    def test_no_maximo_o_limite_de_evidencias_do_schema(self):
        texto = " ".join(f"A Companhia informa o repasse número {k} de R$ {k + 1} milhões ao acionista." for k in range(30))
        self.assertEqual(len(dev.extracao_mecanica([texto])), extrator.MAX_EVIDENCIAS)

    def test_cria_evidencia_para_valor_e_data_e_abre_com_fato_evento(self):
        evs = dev.extracao_mecanica(textos_de("mrv"))
        papeis = [e["papeis"][0] for e in evs]
        self.assertIn("fato_evento", papeis)              # frases de abertura ou só com data
        self.assertIn("quantificacao", papeis)            # frases com US$/R$
        quant = next(e for e in evs if "US$ 144 milhões" in e["descricao"])
        self.assertEqual(quant["papeis"], ["quantificacao"])

    def test_descarta_frases_em_ingles(self):
        textos = [extract.texto_pagina(p) for p in json.loads(
            (FIXTURES / "cpfl_paginas.json").read_text(encoding="utf-8"))["paginas"]]
        for ev in dev.extracao_mecanica(textos):
            self.assertNotEqual(segment.idioma_do_texto(ev["descricao"]), "en")

    def test_descricao_respeita_o_limite_do_schema(self):
        longo = "A Companhia informa " + "um fato muito detalhado " * 60 + "em 10 de fevereiro de 2025."
        evs = dev.extracao_mecanica([longo])
        self.assertTrue(evs and all(len(e["descricao"]) <= extrator.MAX_DESCRICAO for e in evs))

    def test_resposta_valida_no_schema_e_classe_outro_com_descricao_do_assunto(self):
        falso = dev.LLMFalsoHeuristico()
        r = json.loads(falso.completar(mensagens_do("cosan")))
        self.assertEqual(r["evento_classe"], {"codigos": ["outro"], "descricao_outro": "Incêndio em planta"})
        self.assertTrue(r["evidencias"])

    def test_falha_desconhecida_e_recusada(self):
        with self.assertRaises(ValueError):
            dev.LLMFalsoHeuristico(falhas={"falha_que_nao_existe": 1})


class FalhasInjetadasTest(TmpMixin, unittest.TestCase):
    """Cada falha injetada exercita um caminho do extrator (reparo, descarte, fallback, falha)."""

    def rodar(self, falhas):
        falso = dev.LLMFalsoHeuristico(falhas=falhas)
        diag: dict = {}
        e = self.entrada("mrv")
        saida = pipeline.gerar_evidencias(e["protocolo"], 1, e["data_corte"], llm=falso, arquivo_local=e["arquivo"],
                                          metadados=e["metadados"], manifesto=self.tmp / "nao.sqlite",
                                          extrator_texto=self.extrator, extrator_layout=None, diagnostico=diag)
        return saida, diag, falso

    def test_sem_falhas_e_uma_chamada(self):
        saida, diag, falso = self.rodar(None)
        self.assertEqual((saida["status"], len(falso.chamadas), diag["reparos"], diag["rejeitadas"]), ("ok", 1, 0, []))

    def test_numero_inventado_e_corrigido_no_reparo(self):
        saida, diag, _ = self.rodar({"numero_inventado": 1})
        self.assertEqual((diag["reparos"], diag["rejeitadas"]), (1, []))
        self.assertNotIn("987,65", json.dumps(saida, ensure_ascii=False))

    def test_reparo_que_nao_corrige_descarta_a_evidencia(self):
        saida, diag, _ = self.rodar({"numero_inventado": 2, "reparo_corrige": False})
        self.assertEqual(len(diag["rejeitadas"]), 2)
        limpa, _, _ = self.rodar(None)
        self.assertEqual(len(saida["evidencias"]), len(limpa["evidencias"]) - 2)
        self.assertNotIn("987,65", json.dumps(saida, ensure_ascii=False))   # o descartado nunca vai ao contrato

    def test_evidencias_demais_violam_o_schema_e_viram_falha(self):
        saida, _, falso = self.rodar({"evidencias_demais": 1})
        self.assertEqual((saida["status"], len(falso.chamadas)), ("falha", 3))
        self.assertIn("too long", saida["motivo_status"])

    def test_resposta_cortada_e_refeita_com_pedido_menor(self):
        saida, diag, falso = self.rodar({"resposta_cortada": 1})
        self.assertEqual((saida["status"], diag["respostas_cortadas"], diag["tentativas"], len(falso.chamadas)), ("ok", 1, 2, 2))
        self.assertIn("CORTADA", falso.chamadas[1][0][-1]["content"])
        self.assertEqual(falso.chamadas[1][1]["properties"]["evidencias"]["maxItems"], extrator.MAX_EVIDENCIAS_REDUZIDO)
        self.assertEqual(len(falso.max_tokens_pedidos), 2)

    def test_json_invalido_ate_o_limite_ainda_passa(self):
        saida, diag, falso = self.rodar({"json_invalido": 2})
        self.assertEqual((saida["status"], diag["tentativas"], len(falso.chamadas)), ("ok", 3, 3))

    def test_json_invalido_alem_do_limite_vira_falha(self):
        saida, _, falso = self.rodar({"json_invalido": 3})
        self.assertEqual((saida["status"], len(falso.chamadas)), ("falha", 3))
        self.assertEqual(saida["evidencias"], [])

    def test_classe_invalida_alem_do_limite_vira_fallback_outro(self):
        saida, diag, _ = self.rodar({"classe_invalida": 3})
        self.assertEqual(diag["classe_origem"], "fallback_outro")
        self.assertEqual(saida["evento_classe"]["codigos"], ["outro"])

    def test_classe_invalida_corrigida_na_retentativa(self):
        _, diag, _ = self.rodar({"classe_invalida": 1})
        self.assertEqual((diag["tentativas"], diag["classe_origem"]), (2, "llm"))


# ----------------------------------------------------------------------------------------------- harness
class EntradaTest(TmpMixin, unittest.TestCase):
    def test_sem_indice_exige_data_de_corte_padrao(self):
        e = self.entrada("cosan")
        with self.assertRaises(ValueError):
            harness.montar_entradas([e["arquivo"]], None, None)

    def test_sem_nada_e_erro(self):
        with self.assertRaises(ValueError):
            harness.montar_entradas([], None, None)

    def test_diretorio_vira_um_item_por_pdf_com_protocolo_do_nome(self):
        self.entrada("cosan", 1)
        self.entrada("mrv", 2)
        entradas = harness.montar_entradas([self.tmp], None, "2025-02-10")
        self.assertEqual(sorted(e["protocolo"] for e in entradas), ["cosan_1", "mrv_2"])
        self.assertTrue(all(e["versao"] == 1 and e["metadados"] == {} for e in entradas))

    def test_indice_traz_protocolo_data_e_metadados(self):
        e = self.entrada("cosan")
        indice = self.tmp / "indice.json"
        indice.write_text(json.dumps([{"arquivo": str(e["arquivo"]), "protocolo": "P1", "data_corte": "2025-02-10",
                                       "metadados": META}]), encoding="utf-8")
        (item,) = harness.montar_entradas([], indice, None)
        self.assertEqual((item["protocolo"], item["versao"], item["metadados"]["nome"]), ("P1", 1, META["nome"]))

    def test_indice_sem_campo_obrigatorio(self):
        indice = self.tmp / "indice.json"
        indice.write_text(json.dumps([{"arquivo": "x.pdf", "protocolo": "P1"}]), encoding="utf-8")
        with self.assertRaises(ValueError):
            harness.montar_entradas([], indice, None)

    def test_duplicatas_por_sha256_sao_ignoradas(self):
        a, b = self.entrada("cosan", 1), self.entrada("cosan", 2)
        b["arquivo"].write_bytes(a["arquivo"].read_bytes())
        distintas, duplicadas = harness.sem_duplicatas([a, b])
        self.assertEqual((len(distintas), len(duplicadas)), (1, 1))
        self.assertEqual(duplicadas[0]["igual_a"], str(a["arquivo"]))


class TetoTest(TmpMixin, unittest.TestCase):
    def test_vinte_documentos_distintos_passam(self):
        entradas = [self.entrada("cosan", n) for n in range(harness.TETO_DOCUMENTOS)]
        resultado, _ = self.avaliar(entradas)
        self.assertEqual(resultado["agregado"]["documentos"], harness.TETO_DOCUMENTOS)

    def test_vinte_e_um_sao_recusados_antes_de_rodar_qualquer_um(self):
        entradas = [self.entrada("cosan", n) for n in range(harness.TETO_DOCUMENTOS + 1)]
        chamadas = []
        with self.assertRaises(harness.TetoExcedido):
            harness.avaliar(entradas, lambda: dev.LLMFalsoHeuristico(), rotulo_llm="x",
                            extrator_texto=lambda p: chamadas.append(p) or [])
        self.assertEqual(chamadas, [])

    def test_duplicatas_nao_contam_para_o_teto(self):
        base = self.entrada("cosan", 0)
        entradas = [base] * (harness.TETO_DOCUMENTOS + 5)
        resultado, _ = self.avaliar(entradas)
        self.assertEqual(resultado["agregado"]["documentos"], 1)
        self.assertEqual(len(resultado["duplicados_ignorados"]), harness.TETO_DOCUMENTOS + 4)


class HarnessTest(TmpMixin, unittest.TestCase):
    def test_tres_documentos_com_o_falso(self):
        resultado, saidas = self.avaliar([self.entrada(n, k) for k, n in enumerate(FIXTURE_DE)])
        ag = resultado["agregado"]
        self.assertEqual((ag["documentos"], ag["por_status"]), (3, {"ok": 3}))
        self.assertEqual(ag["contrato_invalido"], [])
        self.assertEqual((ag["llm"]["chamadas"], ag["llm"]["reparos"], ag["llm"]["evidencias_rejeitadas"]), (3, 0, 0))
        self.assertEqual(len(saidas), 3)
        for d in resultado["documentos"]:
            self.assertGreater(d["prompt_chars"], 1000)
            self.assertEqual(d["erros_contrato"], [])
            self.assertEqual((d["classe_origem"], d["codigos"]), ("llm", ["outro"]))
            self.assertEqual(set(d["duracao_ms"]), {"extracao", "llm", "verificacao", "total"})
        self.assertEqual(ag["classe"]["frequencia_outro"], 1.0)
        self.assertGreaterEqual(ag["cobertura"]["taxa_global"], 0.8)

    def test_prompt_chars_e_o_da_primeira_chamada(self):
        e = self.entrada("cosan")
        _, _ = self.avaliar([e])
        medidor = harness.Medidor(dev.LLMFalsoHeuristico())
        pipeline.gerar_evidencias(e["protocolo"], 1, e["data_corte"], llm=medidor, arquivo_local=e["arquivo"],
                                  metadados=e["metadados"], manifesto=self.tmp / "n.sqlite",
                                  extrator_texto=self.extrator, extrator_layout=None)
        mensagens = extrator.montar_mensagens(tax.carregar(), textos_de("cosan"), "Fato Relevante", "Teste")
        self.assertEqual(medidor.prompt_chars, sum(len(m["content"]) for m in mensagens))
        self.assertEqual((medidor.chamadas, medidor.entrada_chars), (1, medidor.prompt_chars))

    def test_falhas_injetadas_aparecem_nas_metricas_e_nos_problemas(self):
        resultado, _ = self.avaliar([self.entrada("mrv")], {"numero_inventado": 2, "reparo_corrige": False})
        ag, (d,) = resultado["agregado"], resultado["documentos"]
        self.assertEqual((d["reparos"], d["n_rejeitadas"]), (1, 2))
        self.assertEqual(d["motivos_rejeicao"], {"descricao_numero_ou_data": 2})
        self.assertGreater(ag["llm"]["taxa_rejeicao"], 0)
        self.assertEqual(ag["llm"]["documentos_com_reparo"], 1)
        textos = " ".join(resultado["problemas"])
        self.assertIn("rejeitada", textos)
        self.assertIn("reparo", textos)

    def test_resposta_cortada_e_max_tokens_aparecem_nas_metricas(self):
        resultado, _ = self.avaliar([self.entrada("cosan")], {"resposta_cortada": 1})
        (d,) = resultado["documentos"]
        total = sum(len(t) for t in textos_de("cosan"))
        self.assertEqual((d["respostas_cortadas"], d["max_tokens_pedido"]), (1, extrator.max_tokens_para(total)))
        self.assertEqual(resultado["agregado"]["llm"]["respostas_cortadas"], 1)
        self.assertIn("respostas cortadas", harness.renderizar_md(resultado))

    def test_falha_de_classe_aparece_como_origem_fallback(self):
        resultado, _ = self.avaliar([self.entrada("cosan")], {"classe_invalida": 3})
        self.assertEqual(resultado["agregado"]["classe"]["origem"], {"fallback_outro": 1})
        self.assertIn("fallback_outro", " ".join(resultado["problemas"]))

    def test_texto_insuficiente_nao_entra_nas_metricas_de_llm(self):
        e = self.entrada("cosan", paginas=[["x"]])
        resultado, saidas = self.avaliar([e, self.entrada("mrv", 1)])
        ag = resultado["agregado"]
        self.assertEqual(ag["por_status"], {"ok": 1, "texto_insuficiente": 1})
        self.assertEqual(ag["llm"]["documentos_com_chamada"], 1)
        d = resultado["documentos"][0]
        self.assertEqual((d["status"], d["chamadas_llm"], d["prompt_chars"]), ("texto_insuficiente", 0, None))
        self.assertIn("texto_insuficiente", " ".join(resultado["problemas"]))

    def test_sem_metadados_nao_conta_como_violacao_do_contrato(self):
        resultado, _ = self.avaliar([self.entrada("cosan", com_metadados=False)])
        (d,) = resultado["documentos"]
        self.assertTrue(d["sem_metadados"])
        self.assertEqual(d["erros_contrato"], [])
        self.assertIn("sem metadados", " ".join(resultado["problemas"]))

    def test_violacao_real_do_contrato_e_detectada(self):
        e = self.entrada("cosan")
        with mock.patch.object(harness.contrato, "erros_semanticos", return_value=["regra quebrada"]):
            resultado, _ = self.avaliar([e])
        self.assertEqual(resultado["documentos"][0]["erros_contrato"], ["regra quebrada"])
        self.assertEqual(resultado["agregado"]["contrato_invalido"], [e["protocolo"]])
        self.assertIn("violação do contrato", " ".join(resultado["problemas"]))

    def test_excecao_no_pipeline_nao_derruba_os_demais_documentos(self):
        ruim = self.entrada("cosan", 1)
        ruim["data_corte"] = "10/02/2025"        # o pipeline levanta ValueError
        resultado, saidas = self.avaliar([ruim, self.entrada("mrv", 2)])
        self.assertEqual(resultado["agregado"]["por_status"], {"erro_harness": 1, "ok": 1})
        self.assertEqual(len(saidas), 1)
        self.assertIn("erro_harness", " ".join(resultado["problemas"]))

    def test_categoria_do_erro(self):
        casos = {"o número '9' da descrição não aparece no texto do documento": "descricao_numero_ou_data",
                 "a data 'x' da descrição não aparece no texto do documento": "descricao_numero_ou_data",
                 "o reparo veio inválido": "reparo_invalido", "qualquer outra coisa": "outro"}
        for erro, esperado in casos.items():
            self.assertEqual(harness.categoria_do_erro(erro), esperado, erro)

    def test_agregar_sem_documentos_nao_quebra(self):
        ag = harness.agregar([])
        self.assertEqual((ag["documentos"], ag["cobertura"]["taxa_global"], ag["llm"]["taxa_rejeicao"]), (0, None, None))


class GravacaoTest(TmpMixin, unittest.TestCase):
    def test_grava_json_md_jsonl_e_saidas(self):
        resultado, saidas = self.avaliar([self.entrada(n, k) for k, n in enumerate(FIXTURE_DE)])
        destino = self.tmp / "saida"
        harness.gravar(resultado, saidas, destino)
        dados = json.loads((destino / "eval.json").read_text(encoding="utf-8"))
        self.assertEqual(dados["agregado"]["documentos"], 3)
        linhas = [json.loads(l) for l in (destino / "classes.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(linhas), 3)
        self.assertEqual(set(linhas[0]), {"arquivo", "protocolo", "status", "classe_origem", "codigos", "descricao_outro"})
        self.assertEqual(linhas[0]["classe_origem"], "llm")
        md = (destino / "eval.md").read_text(encoding="utf-8")
        for trecho in ("## Por documento", "## Agregado", "## Problemas encontrados", "frequência de `outro`", "LLM falso"):
            self.assertIn(trecho, md)
        self.assertEqual(len(list((destino / "saidas").glob("*.json"))), 3)
        self.assertEqual(list(destino.rglob("*.part")), [])     # escrita atômica não deixa resto

    def test_cli_recusa_real_com_modelo_nao_configurado(self):
        e = self.entrada("cosan")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            codigo = harness.main([str(e["arquivo"]), "--data-corte-padrao", "2025-02-10", "--real",
                                   "--saida", str(self.tmp / "s")])
        self.assertEqual(codigo, 2)
        self.assertIn("CONFIGURAR", err.getvalue())
        self.assertFalse((self.tmp / "s").exists())

    def test_cli_recusa_acima_do_teto_sem_gravar(self):
        for n in range(harness.TETO_DOCUMENTOS + 1):
            self.entrada("cosan", n)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            codigo = harness.main([str(self.tmp), "--data-corte-padrao", "2025-02-10", "--saida", str(self.tmp / "s")])
        self.assertEqual(codigo, 2)
        self.assertIn("teto", err.getvalue())
        self.assertFalse((self.tmp / "s").exists())

    def test_cli_roda_com_o_falso_e_grava(self):
        e = self.entrada("cosan")
        with mock.patch.object(extract, "extrair_paginas", side_effect=self.extrator), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            codigo = harness.main([str(e["arquivo"]), "--data-corte-padrao", "2025-02-10",
                                   "--saida", str(self.tmp / "s"), "--falhas", '{"numero_inventado": 1}'])
        self.assertEqual(codigo, 0)
        self.assertIn("1 documentos", out.getvalue())
        dados = json.loads((self.tmp / "s" / "eval.json").read_text(encoding="utf-8"))
        self.assertEqual(dados["configuracao"]["falhas"], {"numero_inventado": 1})
        self.assertEqual(dados["agregado"]["llm"]["reparos"], 1)

    def test_cli_real_nao_aceita_falhas(self):
        e = self.entrada("cosan")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(harness.main([str(e["arquivo"]), "--data-corte-padrao", "2025-02-10", "--real",
                                           "--falhas", "{}", "--saida", str(self.tmp / "s")]), 2)

    def test_o_cliente_real_nunca_e_criado_sem_o_flag(self):
        e = self.entrada("cosan")
        with mock.patch.object(llm, "ClienteOpenAI") as cliente, \
                mock.patch.object(extract, "extrair_paginas", side_effect=self.extrator), \
                contextlib.redirect_stdout(io.StringIO()):
            harness.main([str(e["arquivo"]), "--data-corte-padrao", "2025-02-10", "--saida", str(self.tmp / "s")])
        cliente.assert_not_called()


# ----------------------------------------------------------------------------------------------- PDFs reais
@unittest.skipUnless(shutil.which("pdftotext"), "poppler (pdftotext) não instalado")
class RealPdfTest(unittest.TestCase):
    """Harness + falso nos PDFs reais de tmp/ (ignorado pelo Git). Pulado se não existirem."""

    def test_harness_em_pdfs_reais(self):
        base = RAIZ / "tmp" / "evidencias_proto"
        pdfs = {n: base / p for n, p in (("cosan", "cases/cosan_incendio_moove.pdf"), ("mrv", "cases/mrv_impairment_resia.pdf"),
                                         ("localiza", "cases/localiza_ipi.pdf"))}
        if not all(p.exists() for p in pdfs.values()):
            self.skipTest("PDFs de tmp/evidencias_proto ausentes")
        entradas = [{"arquivo": p, "protocolo": n, "versao": 1, "data_corte": CORTES.get(n, "2025-12-31"),
                     "metadados": dict(META) if n != "localiza" else {}} for n, p in pdfs.items()]
        resultado, _ = harness.avaliar(entradas, lambda: dev.LLMFalsoHeuristico(), rotulo_llm="falso-heuristico")
        ag = resultado["agregado"]
        self.assertEqual(ag["por_status"], {"ok": 2, "texto_insuficiente": 1})   # a Localiza é PDF-imagem (sem OCR)
        self.assertEqual(ag["contrato_invalido"], [])
        self.assertEqual(ag["llm"]["evidencias_rejeitadas"], 0)


if __name__ == "__main__":
    unittest.main()
