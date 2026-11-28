"""Testes offline do agente de evidências (B2): corpus, extração, segmentação, regras, baseline.

Usam fixtures de TEXTO (tests/fixtures/evidencias/*.json, sem PDF), SQLite temporário e
extrator falso. Só `RealPdfTest` toca PDFs reais, e apenas se existirem em tmp/ e o poppler
estiver instalado (senão é pulado).
"""

import contextlib
import csv
import hashlib
import io
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from evidencias import baseline, contrato, corpus, extract, pipeline, rules, segment

RAIZ = Path(__file__).resolve().parents[1]
FIXTURES = RAIZ / "tests" / "fixtures" / "evidencias"
EXEMPLOS = RAIZ / "poc" / "contratos" / "exemplos"
PDF_FALSO = b"%PDF-1.4\n1 0 obj\n<< >>\nendobj\ntrailer\n<< >>\n%%EOF\n"

CASOS = {
    "cosan": {"protocolo": "019836IPE100220250104569805-67", "corte": "2025-02-10"},
    "mrv": {"protocolo": "020915IPE110720250130256062-51", "corte": "2025-07-11"},
}


def paginas_fixture(nome: str) -> list[list[str]]:
    return json.loads((FIXTURES / f"{nome}_paginas.json").read_text(encoding="utf-8"))["paginas"]


def layout_fixture(nome: str) -> list[str]:
    return json.loads((FIXTURES / f"{nome}_layout.json").read_text(encoding="utf-8"))["paginas"]


def exemplo(nome: str) -> dict:
    return json.loads((EXEMPLOS / f"evidencias_{nome}.json").read_text(encoding="utf-8"))


def metadados_de(ref: dict) -> dict:
    doc = ref["documento"]
    return {"categoria": doc["categoria"], "assunto": doc["assunto_declarado"], "data_entrega": doc["data_entrega"],
            "codigo_cvm": doc["companhia"]["codigo_cvm"], "nome": doc["companhia"]["nome"]}


def criar_manifesto(caminho: Path, linhas: list[dict]) -> None:
    """Manifesto com o mesmo esquema do scripts/download_ipe_documents.py."""
    con = sqlite3.connect(caminho)
    con.execute(
        """CREATE TABLE documents (url TEXT PRIMARY KEY, protocol TEXT, version TEXT, delivery_date TEXT,
        reference_date TEXT, cvm_code TEXT, company_cnpj TEXT, category TEXT, document_type TEXT, subject TEXT,
        source_archive TEXT, status TEXT NOT NULL DEFAULT 'pending', local_path TEXT, content_type TEXT,
        size_bytes INTEGER, sha256 TEXT, error TEXT, updated_at_utc TEXT)"""
    )
    for i, linha in enumerate(linhas):
        padrao = {"url": f"https://exemplo/{i}", "protocol": "P1", "version": "1", "delivery_date": "2025-02-10",
                  "cvm_code": "19836", "category": "Fato Relevante", "subject": "Assunto X", "status": "downloaded"}
        padrao.update(linha)
        colunas = ", ".join(padrao)
        con.execute(f"INSERT INTO documents ({colunas}) VALUES ({', '.join('?' * len(padrao))})", list(padrao.values()))
    con.commit()
    con.close()


class TmpDirMixin:
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class CorpusTest(TmpDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.manifesto = self.tmp / "manifest.sqlite"
        self.pdf = self.tmp / "data" / "doc.pdf"
        self.pdf.parent.mkdir()
        self.pdf.write_bytes(PDF_FALSO)
        self.sha = hashlib.sha256(PDF_FALSO).hexdigest()

    def carregar(self, **kw):
        return corpus.carregar("P1", 1, manifesto=self.manifesto, raiz=self.tmp, dir_ipe=self.tmp, **kw)

    def manifesto_com(self, **linha):
        base = {"local_path": "data/doc.pdf", "sha256": self.sha}
        base.update(linha)
        criar_manifesto(self.manifesto, [base])

    def test_documento_valido(self):
        self.manifesto_com()
        doc = self.carregar()
        self.assertEqual((doc.status, doc.motivo), ("ok", None))
        self.assertEqual(doc.caminho, self.pdf)
        self.assertEqual(doc.sha256, self.sha)
        self.assertEqual((doc.categoria, doc.assunto, doc.data_entrega, doc.codigo_cvm),
                         ("Fato Relevante", "Assunto X", "2025-02-10", "19836"))

    def test_fora_do_manifesto(self):
        criar_manifesto(self.manifesto, [])
        doc = self.carregar()
        self.assertEqual(doc.status, "falha")
        self.assertIn("não está no manifesto", doc.motivo)

    def test_manifesto_inexistente(self):
        self.assertEqual(self.carregar().status, "falha")

    def test_nao_baixado(self):
        self.manifesto_com(status="pending", local_path=None, sha256=None)
        doc = self.carregar()
        self.assertEqual(doc.status, "falha")
        self.assertIn("pending", doc.motivo)

    def test_sha256_diferente_do_manifesto(self):
        self.manifesto_com(sha256="0" * 64)
        doc = self.carregar()
        self.assertEqual(doc.status, "falha")
        self.assertIn("sha256", doc.motivo)

    def test_pdf_truncado(self):
        self.pdf.write_bytes(PDF_FALSO[:-30])
        self.manifesto_com(sha256=hashlib.sha256(self.pdf.read_bytes()).hexdigest())
        doc = self.carregar()
        self.assertEqual(doc.status, "falha")
        self.assertIn("truncado", doc.motivo)

    def test_nao_e_pdf(self):
        self.pdf.write_bytes(b"<html>erro</html>" + b"%%EOF")
        self.manifesto_com(sha256=hashlib.sha256(self.pdf.read_bytes()).hexdigest())
        doc = self.carregar()
        self.assertEqual(doc.status, "formato_nao_suportado")

    def test_arquivo_ausente(self):
        self.manifesto_com(local_path="data/some.pdf")
        doc = self.carregar()
        self.assertEqual(doc.status, "falha")
        self.assertIn("não encontrado", doc.motivo)

    def test_arquivo_local_sem_manifesto_usa_metadados(self):
        doc = self.carregar(arquivo_local=self.pdf, metadados={"categoria": "Fato Relevante", "codigo_cvm": "1",
                                                              "data_entrega": "2025-01-01", "assunto": "A", "nome": "ACME"})
        self.assertEqual(doc.status, "ok")
        self.assertEqual((doc.nome_companhia, doc.codigo_cvm), ("ACME", "1"))

    def test_versao_nao_vigente_gera_aviso(self):
        criar_manifesto(self.manifesto, [
            {"version": "1", "local_path": "data/doc.pdf", "sha256": self.sha},
            {"version": "2", "status": "pending"},
        ])
        doc = self.carregar()
        self.assertEqual(doc.status, "ok")
        self.assertEqual([a["codigo"] for a in doc.avisos], ["versao_nao_vigente"])
        self.assertIsNone(doc.avisos[0]["evidencia"])

    def test_nome_da_companhia_vem_do_zip_cp1252(self):
        self.manifesto_com()
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["Nome_Companhia", "Protocolo_Entrega", "Versao"])
        w.writerow(["CIA AÇÃO S.A.", "P1", "1"])
        with zipfile.ZipFile(self.tmp / "ipe_cia_aberta_2025.zip", "w") as z:
            z.writestr("ipe_cia_aberta_2025.csv", buf.getvalue().encode("cp1252"))
        self.assertEqual(self.carregar().nome_companhia, "CIA AÇÃO S.A.")

    def test_sem_zip_nome_fica_vazio(self):
        self.manifesto_com()
        self.assertIsNone(self.carregar().nome_companhia)


class ExtractTest(unittest.TestCase):
    def test_normalizar_linhas(self):
        self.assertEqual(extract.normalizar_linhas("  a  \r\n\n   \n b\n"), ["a", "b"])

    def test_texto_insuficiente_pela_media_por_pagina(self):
        self.assertTrue(extract.texto_insuficiente([]))
        self.assertTrue(extract.texto_insuficiente([["x" * 100]] * 6))  # ~Localiza/IPI: 817 chars em 6 páginas
        self.assertFalse(extract.texto_insuficiente([["x" * 300]]))

    def test_paginas_vazias(self):
        self.assertEqual(extract.paginas_vazias([["x" * 50], [], ["y" * 5]]), [2, 3])


class SegmentTest(unittest.TestCase):
    def test_cosan_bate_com_o_exemplo_do_contrato(self):
        segs = segment.segmentar(paginas_fixture("cosan"))
        ref = exemplo("cosan")["evidencias"]
        self.assertEqual([(s.segmento_id, s.pagina, s.char_inicio, s.char_fim, s.trecho) for s in segs],
                         [(e["segmento_id"], e["pagina"], e["char_inicio"], e["char_fim"], e["trecho"]) for e in ref])
        self.assertTrue(all(s.conferido() for s in segs))

    def test_pagina_em_ingles_fica_de_fora(self):
        self.assertEqual({s.pagina for s in segment.segmentar(paginas_fixture("mrv"))}, {1})

    def test_abreviacao_nao_corta_sentenca(self):
        pag = [["A Petro S.A. Brasil informa o mercado de que houve uma mudança.", "Outra frase de que sim."]]
        cortes = [s.trecho for s in segment.segmentar(pag)]
        self.assertEqual(cortes, ["A Petro S.A. Brasil informa o mercado de que houve uma mudança.", "Outra frase de que sim."])

    def test_sem_linha_titulo_corpo_e_a_pagina_inteira(self):
        pag = [["AVISO IMPORTANTE", "Texto de que trata o assunto em questão. Segunda frase de que fala."]]
        segs = segment.segmentar(pag)
        self.assertEqual(len(segs), 2)
        self.assertTrue(segs[0].trecho.startswith("AVISO IMPORTANTE"))  # caixa alta só é pulada após um título

    def test_cabecalho_e_rodape_ficam_de_fora(self):
        pag = [["FATO RELEVANTE", "ASSUNTO EM CAIXA ALTA", "A companhia informa que o fato de que trata ocorreu.",
                "São Paulo, 10 de fevereiro de 2025.", "Diretor de Relações com Investidores"]]
        segs = segment.segmentar(pag)
        self.assertEqual([s.trecho for s in segs], ["A companhia informa que o fato de que trata ocorreu."])

    def test_ids_por_pagina_e_deteccao_de_idioma(self):
        pt = ["A companhia informa que a assembleia de que trata o edital será realizada em data a definir."]
        en = ["The company informs that the meeting of the shareholders will be held in its own time and that."]
        segs = segment.segmentar([pt, en, pt])
        self.assertEqual([s.segmento_id for s in segs], ["p1.s1", "p3.s1"])

    def test_pagina_sem_corpo(self):
        self.assertEqual(segment.segmentar([[], ["FATO RELEVANTE"]]), [])

    # --- fronteira de sentença: abreviações, iniciais, siglas e numeração de lista (regras gerais) ---
    def trechos(self, texto):
        return [s.trecho for s in segment.segmentar([[texto]])]

    def test_inicial_sozinha_nao_corta_mas_letra_de_classe_corta(self):
        base = "reportagem no jornal O Estado de S. Paulo sobre a oferta de que trata o fato."
        self.assertEqual(len(self.trechos(base)), 1)
        self.assertEqual(len(self.trechos("Foram emitidas ações classe B. As ações serão listadas de que trata o edital.")), 2)
        self.assertEqual(len(self.trechos("Contratou a J. P. Morgan para assessorar de que trata o fato relevante.")), 1)

    def test_sigla_com_pontos_nao_corta_mas_url_corta(self):
        self.assertEqual(len(self.trechos("Registrada na U.S. Securities and Exchange Commission de que trata o fato.")), 1)
        self.assertEqual(len(self.trechos("Veja o site www.sec.gov. A Companhia informará de que trata o assunto.")), 2)

    def test_abreviacoes_comuns_nao_cortam(self):
        for texto in ("A Foo Ltda. Brasileira de que trata o fato informou.", "O Sr. Silva é o diretor de que trata o fato.",
                      "A Cia. Brasileira de Distribuição de que trata o fato informou.", "Conforme art. 157 da Lei de que trata."):
            with self.subTest(texto=texto):
                self.assertEqual(len(self.trechos(texto)), 1)

    def test_fim_de_frase_normal_continua_cortando(self):
        for texto in ("Pagará em 2025. A Companhia informa de que trata o fato.",
                      "Foi realizada a OPA Saída Nível 2. A Companhia manterá os acionistas de que trata o fato.",
                      "Operou o Boeing 737. As ações da Companhia de que trata o fato são negociadas.",
                      "Falou com a Cosan. A Companhia informa de que trata o fato relevante."):
            with self.subTest(texto=texto):
                self.assertEqual(len(self.trechos(texto)), 2)

    def test_numeracao_de_lista_abre_a_sentenca_seguinte(self):
        pag = [["O Banco comunica que:", "2.", "O Conselho aprovou o intervalo de que trata o item.", "3.",
                "O BB remunerará os acionistas de que trata o item.", "05/03/26", "4.", "Quando a distribuição ocorrer de que trata."]]
        self.assertEqual([s.trecho for s in segment.segmentar(pag)], [
            "O Banco comunica que:", "2. O Conselho aprovou o intervalo de que trata o item.",
            "3. O BB remunerará os acionistas de que trata o item. 05/03/26",
            "4. Quando a distribuição ocorrer de que trata."])

    def test_bb_real_marcadores_nao_ficam_no_fim_da_sentenca_anterior(self):
        segs = segment.segmentar(paginas_fixture("bb"))
        for s in segs:
            self.assertFalse(re.search(r"(:|\.|\d) \d\.$", s.trecho), s.trecho[-30:])
        self.assertEqual([s.trecho[:2] for s in segs if s.trecho[:1].isdigit()], ["2.", "3.", "4.", "5."])

    def test_azul_real_s_paulo_nao_parte_a_sentenca(self):
        s1 = segment.segmentar(paginas_fixture("azul"))[0].trecho
        self.assertIn("Jornal O Estado de S. Paulo", s1)
        self.assertTrue(s1.endswith("conforme alterada."))

    # --- aspas, marcadores romanos, siglas que terminam frase, rodapé, idioma por sentença ---
    def test_aspas_de_fechamento_e_abertura_nao_escondem_a_fronteira(self):
        texto = ("A empresa avança, afirmou Celso Ferrer, CEO da GOL. “Agradecemos esse voto de confiança de que "
                 "trata o fato.” Após a Assembleia Geral, os acionistas de que trata aprovaram.")
        self.assertEqual(self.trechos(texto), [
            "A empresa avança, afirmou Celso Ferrer, CEO da GOL.",
            "“Agradecemos esse voto de confiança de que trata o fato.”",   # o corte inclui a aspa de fechamento
            "Após a Assembleia Geral, os acionistas de que trata aprovaram."])

    def test_citacao_embutida_nao_corta(self):
        for texto in ("“Foi bom para a empresa de que trata o fato.” disse o diretor em nota.",
                      "Segundo ele, “a operação foi concluída de que trata o fato”, afirmou."):
            with self.subTest(texto=texto):
                self.assertEqual(len(self.trechos(texto)), 1)

    def test_marcadores_romanos_abrem_o_item(self):
        texto = ("O plano prevê: i. Intenção de direcionar até R$ 1 milhão de que trata. ii. Investimento estimado "
                 "de que trata o fato. iii. Destinação de recursos de que trata o plano.")
        self.assertEqual(self.trechos(texto), [
            "O plano prevê:", "i. Intenção de direcionar até R$ 1 milhão de que trata.",
            "ii. Investimento estimado de que trata o fato.", "iii. Destinação de recursos de que trata o plano."])

    def test_sigla_no_fim_da_frase_corta_se_a_proxima_palavra_abre_frase(self):
        self.assertEqual(len(self.trechos("Nos termos da Lei das S.A. O pagamento do reembolso de que trata ocorrerá.")), 2)
        self.assertEqual(len(self.trechos("A Lei das S.A. As ações de que trata o fato serão emitidas.")), 2)

    def test_sigla_no_meio_do_nome_nao_corta(self):
        for texto in ("O Banco do Brasil S.A. (BB) comunica de que trata o fato.",
                      "A Oi S.A. – Em Recuperação Judicial de que trata o fato informou.",
                      "A Marfrig S.A. Brasil de que trata o fato informou.",
                      "Falou o Mr. Daobiao Chen de que trata o fato em nota."):
            with self.subTest(texto=texto):
                self.assertEqual(len(self.trechos(texto)), 1)

    def test_rodape_com_barra_e_uf_fica_de_fora(self):
        for dateline in ("São Paulo/SP, 15 de dezembro de 2025.", "Brasília (DF), 19 de fevereiro de 2025."):
            with self.subTest(dateline=dateline):
                pag = [["FATO RELEVANTE", "A companhia informa que o fato de que trata ocorreu em data recente.",
                        dateline, "Fulano de Tal Diretor", "ri@empresa.com.br"]]
                self.assertEqual([s.trecho for s in segment.segmentar(pag)],
                                 ["A companhia informa que o fato de que trata ocorreu em data recente."])

    def test_idioma_por_sentenca(self):
        self.assertEqual(segment.idioma_do_texto("A companhia informa que o fato de que trata ocorreu em data recente."), "pt")
        self.assertEqual(segment.idioma_do_texto("The company informs that the meeting of the shareholders will be held."), "en")
        self.assertEqual(segment.idioma_do_texto("A Companhia agradece o Sr. Chen The Company would like to laud Mr. Chen "
                                                 "pelo seu comprometimento for his dedication"), "misto")
        self.assertIsNone(segment.idioma_do_texto("Meeting of 2027."))  # poucas palavras: indeterminado

    def test_pagina_com_paragrafos_pt_e_en_mantem_o_portugues(self):
        """CPFL: a página 1 tem PT e EN intercalados e o inglês domina a contagem; o filtro por página
        descartava a página inteira (a carta de renúncia sumia)."""
        segs = segment.segmentar(paginas_fixture("cpfl"))
        texto = " ".join(s.trecho for s in segs)
        self.assertIn("carta de renúncia do Sr. Daobiao Chen", texto)
        self.assertIn("a eleição do Sr. Sun Peng como seu substituto", texto)
        for en in ("pursuant to article 157", "hereby announces", "In view of the abovementioned"):
            self.assertNotIn(en, texto)
        self.assertFalse(any("Sr." == s.trecho[-3:] for s in segs))  # "Sr. Daobiao" não parte a sentença
        p1 = [int(s.segmento_id.split(".s")[1]) for s in segs if s.pagina == 1]
        self.assertEqual(p1, sorted(set(p1)))
        self.assertGreater(max(p1), len(p1))  # as sentenças em inglês consumiram ids: o id não depende do idioma

    def test_duas_colunas_intercaladas_ficam_mistas(self):
        misto = [s for s in segment.segmentar(paginas_fixture("cpfl")) if s.idioma == "misto"]
        self.assertEqual(len(misto), 1)
        self.assertIn("A Companhia agradece o Sr. Daobiao Chen The Company would like to laud Mr.", misto[0].trecho)

    def test_fragmento_sem_palavras_herda_o_idioma_da_sentenca_anterior(self):
        pag = [["The company informs that the meeting of the shareholders will be held in its own time and that the "
                "board approved it. Meeting of 2027."]]
        self.assertEqual(segment.segmentar(pag), [])  # frase em inglês + fragmento curto (indeterminado): ambos fora

    # --- A6 etapa 1: cabeçalho (Tenda e Azul usam "Fato Relevante" em caixa mista) ---
    def test_tenda_cabecalho_nao_vaza_para_s1(self):
        segs = segment.segmentar(paginas_fixture("tenda"))
        self.assertNotIn("CNPJ", segs[0].trecho)
        self.assertNotIn("NIRE", segs[0].trecho)
        self.assertNotIn("Fato Relevante Atualização", segs[0].trecho)
        self.assertTrue(segs[0].trecho.startswith("CONSTRUTORA TENDA S.A. (B3: TEND3)"))

    def test_azul_titulo_nao_vaza_para_s1(self):
        segs = segment.segmentar(paginas_fixture("azul"))
        self.assertNotIn("Março | 2025", segs[0].trecho)
        self.assertNotIn("Potencial Oferta Pública", segs[0].trecho[:20])
        self.assertTrue(segs[0].trecho.startswith("São Paulo, 24 de março de 2025"))

    def test_titulo_sem_distinguir_maiusculas_e_com_simbolo_solto(self):
        for linha in ("Fato Relevante", "FATO RELEVANTE", "‘Fato Relevante", "Fato Relevante Março | 2025",
                      "Comunicado ao Mercado", "Fato Relevante - Tenda"):
            with self.subTest(linha=linha):
                self.assertTrue(segment.eh_titulo(linha))

    def test_texto_que_comeca_com_o_titulo_nao_e_titulo(self):
        for linha in ("Fato Relevante divulgado em 16 de", "fato relevante de que trata", "Fato Relevantes anteriores",
                      "A Companhia comunica Fato Relevante"):
            with self.subTest(linha=linha):
                self.assertFalse(segment.eh_titulo(linha))

    def test_titulo_no_texto_nao_corta_o_corpo(self):
        pag = [["A Companhia informa o seguinte de que trata o assunto em questão, conforme o", 
                "Fato Relevante divulgado em 16 de dezembro de 2024. Segunda frase de que fala o texto."]]
        self.assertEqual(len(segment.segmentar(pag)), 2)

    def test_subtitulos_curtos_so_apos_o_titulo_e_ate_tres(self):
        longa = "Esta é a primeira linha do corpo e ela é bem comprida para ser considerada texto corrido normal do documento."
        pag = [["Fato Relevante", "Março | 2025", "Assunto curto em caixa mista", longa, "Segunda frase de que trata o corpo."]]
        self.assertTrue(segment.segmentar(pag)[0].trecho.startswith("Esta é a primeira linha"))
        sem_titulo = [["Linha curta de cabeçalho", longa]]
        self.assertTrue(segment.segmentar(sem_titulo)[0].trecho.startswith("Linha curta"))  # sem título: nada é pulado

    def test_primeira_linha_curta_com_pontuacao_e_corpo_nao_subtitulo(self):
        longa = "Esta é uma linha longa do corpo do documento que dá a largura de referência da página inteira aqui."
        pag = [["Fato Relevante", "Prezados acionistas,", longa]]
        self.assertTrue(segment.segmentar(pag)[0].trecho.startswith("Prezados acionistas,"))

    # --- A6 etapa 2: tabelas viram segmento próprio ---
    def test_tenda_tabela_nao_deveria_virar_sentenca(self):
        segs = segment.segmentar(paginas_fixture("tenda"))
        tabelas = [s for s in segs if "Anterior Atual Inferior Superior" in s.trecho]
        self.assertEqual(len(tabelas), 2)
        for s in tabelas:
            self.assertEqual(s.tipo, "tabela")
            self.assertTrue(s.conferido())
            self.assertNotIn("No que tange", s.trecho)      # não cola a prosa vizinha
            self.assertNotIn("máximo de 10,0%", s.trecho)
        self.assertTrue(tabelas[0].trecho.startswith("Limites de Margem Bruta Ajustada (%)"))
        self.assertTrue(tabelas[0].trecho.endswith("20,0 24,0 6,0 10,0 5,5"))
        self.assertEqual([s.tipo for s in segs].count("tabela"), 2)

    def test_prosa_e_tabela_dividem_a_numeracao_da_pagina(self):
        ids = [s.segmento_id for s in segment.segmentar(paginas_fixture("tenda"))]
        self.assertEqual(ids, [f"p1.s{n}" for n in range(1, len(ids) + 1)])

    def test_numeros_nus_de_tabela_nao_viram_valores(self):
        """Limite conhecido: sem moeda/unidade junto ao número não há `valores`, mesmo com '(R$ Milhões)' no título."""
        for s in segment.segmentar(paginas_fixture("tenda")):
            if s.tipo == "tabela":
                self.assertEqual(rules.extrair_valores(s.trecho), [], s.trecho)

    def test_ultima_linha_curta_de_paragrafo_nao_entra_na_tabela(self):
        celulas = ["Anterior", "Atual", "Tenda", "34,0", "36,0", "ALEA", "20,0", "24,0"]
        pag = [["Texto do parágrafo que termina com uma linha curta de que trata o exemplo", "máximo de 10,0%."]
               + ["Limites de Margem (%)"] + celulas + ["Texto seguinte comprido o bastante para ser prosa normal de que fala o corpo."]]
        segs = segment.segmentar(pag)
        tabela = [s for s in segs if s.tipo == "tabela"]
        self.assertEqual(len(tabela), 1)
        self.assertTrue(tabela[0].trecho.startswith("Limites de Margem (%) Anterior"))
        self.assertTrue(any("máximo de 10,0%." in s.trecho and s.tipo == "sentenca" for s in segs))

    def test_linhas_curtas_sem_numeros_nao_sao_tabela(self):
        contatos = ["Contatos", "RI", "Diretoria", "Financeiro", "Jurídico", "Relações", "Mercado", "Imprensa"]
        pag = [["Texto comprido o bastante para ser prosa normal de que fala o corpo do documento."] + contatos]
        self.assertTrue(all(s.tipo == "sentenca" for s in segment.segmentar(pag)))

    def test_prosa_normal_nao_vira_tabela(self):
        for nome in ("cosan", "mrv", "azul"):
            with self.subTest(caso=nome):
                self.assertTrue(all(s.tipo == "sentenca" for s in segment.segmentar(paginas_fixture(nome))))


class LayoutTabelaTest(unittest.TestCase):
    """Passo 0.5: tabelas lidas com o texto do `pdftotext -layout` (colunas alinhadas)."""

    def segs(self, nome, layout=None, paginas=None):
        return segment.segmentar(paginas or paginas_fixture(nome), paginas_layout=layout)

    def tabelas(self, segs):
        return [s for s in segs if s.tipo == "tabela"]

    def test_regioes_de_tabela_do_layout(self):
        self.assertEqual(len(segment.regioes_de_tabela(layout_fixture("tenda")[0])), 2)
        self.assertEqual(len(segment.regioes_de_tabela(layout_fixture("tenda_p2")[0])), 1)  # blocos Anterior/Atual*: 1 tabela
        self.assertEqual(len(segment.regioes_de_tabela(layout_fixture("bb")[0])), 1)
        prosa = "A companhia informa que o fato de que trata ocorreu em data recente e relevante.\nSegunda linha de prosa."
        self.assertEqual(segment.regioes_de_tabela(prosa), [])

    def test_tenda_p1_tabelas_com_layout_sem_a_ultima_linha_do_paragrafo(self):
        tabelas = self.tabelas(self.segs("tenda", layout_fixture("tenda")))
        self.assertEqual([s.segmento_id for s in tabelas], ["p1.s4", "p1.s7"])
        for s in tabelas:
            self.assertTrue(s.conferido())
            self.assertIsNotNone(s.layout)
            self.assertFalse(s.trecho.startswith("neste indicador"), s.trecho[:40])  # fim do parágrafo anterior fica fora
            self.assertNotIn("neste indicador", s.layout)
            self.assertTrue(set(s.trecho.split()) <= set(s.layout.split()))
        linha = next(l for l in tabelas[0].layout.split("\n") if l.strip().startswith("Tenda"))
        self.assertEqual(linha.split(), ["Tenda", "34,0", "36,0", "36,0", "37,0", "36,6"])  # linha inteira, na ordem

    def test_tenda_p2_o_layout_associa_consolidado_aos_numeros_certos(self):
        """Sem layout o texto sai '… 360,0 400,0 289,4 Atual* Consolidado' (rótulos DEPOIS dos números)."""
        tabela = self.tabelas(self.segs("tenda_p2", layout_fixture("tenda_p2")))[0]
        self.assertTrue(tabela.trecho.endswith("289,4 Atual* Consolidado"))  # trecho literal: ambíguo
        linhas = {l.split()[0]: l.split()[1:] for l in tabela.layout.split("\n") if l.split()[:1] and l.split()[0] in ("Tenda", "ALEA", "Consolidado")}
        self.assertEqual(linhas["Consolidado"], ["360,0", "400,0", "289,4"])
        self.assertEqual(linhas["ALEA"], ["0,0", "20,0", "-45,4"])
        self.assertIn("Atual*", tabela.layout)
        self.assertLess(tabela.layout.index("Anterior"), tabela.layout.index("Atual*"))

    def test_ordem_de_leitura_confiavel_por_tabela(self):
        p1 = self.tabelas(self.segs("tenda", layout_fixture("tenda")))
        self.assertEqual([s.ordem_confiavel for s in p1], [True, True])
        p2 = self.tabelas(self.segs("tenda_p2", layout_fixture("tenda_p2")))
        self.assertEqual([s.ordem_confiavel for s in p2], [False])  # rótulos depois dos números
        bb = self.tabelas(self.segs("bb", layout_fixture("bb")))
        self.assertEqual([s.ordem_confiavel for s in bb], [False])  # colunas embaralhadas
        sem = self.tabelas(self.segs("tenda", None))
        self.assertEqual([s.ordem_confiavel for s in sem], [None, None])  # sem layout: desconhecida

    def test_bb_tabela_de_datas_vira_segmento_e_nao_cola_na_prosa(self):
        segs = self.segs("bb", layout_fixture("bb"))
        tabelas = self.tabelas(segs)
        self.assertEqual(len(tabelas), 1)
        self.assertTrue(tabelas[0].conferido())
        linha = next(l for l in tabelas[0].layout.split("\n") if "1º TRIM/2025" in l)
        self.assertEqual(linha.split()[0:3], ["1º", "TRIM/2025", "26/02/25"])  # trimestre e datas na MESMA linha
        trechos = [s.trecho for s in segs if s.tipo == "sentenca"]
        self.assertTrue(any(t.endswith("conforme quadro abaixo:") for t in trechos))
        self.assertTrue(any(t.startswith("4. Quando a distribuição") for t in trechos))
        self.assertFalse(any("DATA BASE" in t for t in trechos))  # a tabela saiu da prosa

    def test_sem_layout_o_bb_continua_achatado_numa_sentenca(self):
        """Limite documentado: sem o -layout a tabela de datas da BB não é detectada."""
        segs = self.segs("bb", None)
        self.assertEqual(self.tabelas(segs), [])
        self.assertTrue(any("DATA BASE" in s.trecho for s in segs))

    def test_sem_layout_a_heuristica_antiga_ainda_acha_as_tabelas_da_tenda(self):
        tabelas = self.tabelas(self.segs("tenda", None))
        self.assertEqual([s.segmento_id for s in tabelas], ["p1.s4", "p1.s7"])
        self.assertTrue(all(s.layout is None for s in tabelas))

    def test_layout_de_outro_documento_nao_mapeia_nada(self):
        segs = self.segs("tenda", layout_fixture("bb"))
        self.assertTrue(all(s.layout is None for s in segs))
        self.assertEqual([s.segmento_id for s in self.tabelas(segs)], ["p1.s4", "p1.s7"])  # só a heurística

    def test_layout_curto_ou_ausente_para_algumas_paginas(self):
        segs = segment.segmentar(paginas_fixture("tenda") * 2, paginas_layout=layout_fixture("tenda"))  # layout só da 1ª
        self.assertEqual([s.pagina for s in segs if s.layout], [1, 1])

    def test_tabela_nao_altera_valores_nem_ids_da_prosa(self):
        com = {s.segmento_id: s.trecho for s in self.segs("tenda", layout_fixture("tenda")) if s.tipo == "sentenca"}
        sem = {s.segmento_id: s.trecho for s in self.segs("tenda", None) if s.tipo == "sentenca"}
        self.assertEqual(com, sem)


class RulesTest(unittest.TestCase):
    def valores(self, texto):
        return rules.extrair_valores(texto)

    def test_regressao_milhoes_nao_vira_mil(self):
        v = self.valores("redução de até US$ 144 milhões, que restará")
        self.assertEqual((v[0]["numero"], v[0]["moeda"], v[0]["texto"]), (144_000_000, "USD", "US$ 144 milhões"))

    def test_escalas_e_formatos_numericos(self):
        self.assertEqual(self.valores("R$ 1,5 bilhão")[0]["numero"], 1_500_000_000)
        self.assertEqual(self.valores("R$ 1.234,56")[0]["numero"], 1234.56)
        self.assertEqual(self.valores("R$ 12 mil")[0]["numero"], 12_000)
        self.assertEqual(self.valores("143 milhões de reais")[0]["moeda"], "BRL")

    def test_ponto_final_da_frase_nao_entra_no_valor(self):
        v = self.valores("custou R$ 500 milhões.")
        self.assertEqual(v[0]["texto"], "R$ 500 milhões")
        self.assertEqual(self.valores("pagou R$ 10.")[0]["texto"], "R$ 10")

    def test_qualificadores(self):
        casos = {"até US$ 5 milhões": "ate", "aproximadamente US$ 5 milhões": "aprox", "cerca de R$ 5 mil": "aprox",
                 "em torno de R$ 5 mil": "aprox", "mais de R$ 500 milhões": "mais_de", "superior a R$ 5 mil": "mais_de",
                 "menos de R$ 5 mil": "menos_de", "de R$ 5 mil": "exato"}
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(self.valores(texto)[0]["qualificador"], esperado)

    def test_percentual(self):
        v = self.valores("desconto de 100% dos juros, limitado a 70,5% do valor")
        self.assertEqual([(x["tipo"], x["numero"], x["moeda"]) for x in v],
                         [("percentual", 100, None), ("percentual", 70.5, None)])

    def test_faixa_monetaria_com_escala_so_no_segundo(self):
        v = self.valores("receita entre R$ 10 e R$ 20 milhões em 2025")
        self.assertEqual(len(v), 1)
        self.assertEqual((v[0]["qualificador"], v[0]["numero"], v[0]["numero_max"]), ("faixa", 10_000_000, 20_000_000))
        self.assertEqual(v[0]["texto"], "R$ 10 e R$ 20 milhões")

    def test_faixa_percentual_de_a(self):
        v = self.valores("margem de 34,0% a 36,0%")
        self.assertEqual((v[0]["qualificador"], v[0]["numero"], v[0]["numero_max"]), ("faixa", 34, 36))

    def test_faixa_minimo_e_maximo_com_extenso(self):
        v = self.valores("oscilação entre o mínimo de 34,0% (trinta e quatro por cento) e o máximo de 36,0% (trinta e seis por cento) para")
        self.assertEqual(len(v), 1)
        self.assertEqual((v[0]["qualificador"], v[0]["numero"], v[0]["numero_max"]), ("faixa", 34, 36))
        self.assertTrue(v[0]["texto"].startswith("34,0%") and v[0]["texto"].endswith("36,0%"))

    def test_faixa_monetaria_minimo_maximo(self):
        v = self.valores("entre o mínimo de R$ 3.800,0 milhões e o máximo de R$ 4.000,0 milhões, e para Alea")
        self.assertEqual((v[0]["qualificador"], v[0]["numero"], v[0]["numero_max"]), ("faixa", 3_800_000_000, 4_000_000_000))
        v = self.valores("estima o mínimo de R$ 700,0 milhões e máximo de R$ 800,0 milhões")
        self.assertEqual(v[0]["qualificador"], "faixa")

    def test_faixa_de_ate(self):
        v = self.valores("margem de 5% até 7%")
        self.assertEqual((v[0]["qualificador"], v[0]["numero"], v[0]["numero_max"]), ("faixa", 5, 7))

    def test_tenda_real_todas_as_faixas_minimo_maximo_da_prosa(self):
        faixas = [v for s in segment.segmentar(paginas_fixture("tenda")) if s.tipo == "sentenca"
                  for v in rules.extrair_valores(s.trecho) if v["qualificador"] == "faixa"]
        self.assertEqual([(f["numero"], f["numero_max"]) for f in faixas],
                         [(34, 36), (20, 24), (36, 37), (6, 10), (3_800_000_000, 4_000_000_000),
                          (700_000_000, 800_000_000), (4_100_000_000, 4_300_000_000),
                          (360_000_000, 380_000_000), (360_000_000, 400_000_000), (360_000_000, 400_000_000)])
        # não sobra nenhum % ou R$ solto "mínimo"/"máximo" fora de faixa nessas frases
        for s in segment.segmentar(paginas_fixture("tenda")):
            if s.tipo == "sentenca":
                for v in rules.extrair_valores(s.trecho):
                    if v["qualificador"] != "faixa":
                        self.assertNotIn("mínimo de " + v["texto"], s.trecho)

    def test_mistura_nao_vira_faixa(self):
        v = self.valores("mínimo de 5% e a empresa pagou 7%")
        self.assertEqual([x["qualificador"] for x in v], ["exato", "exato"])

    def test_e_entre_moedas_diferentes_nao_e_faixa(self):
        v = self.valores("entre US$ 5 milhões e R$ 7 milhões")
        self.assertEqual([x["qualificador"] for x in v], ["exato", "exato"])

    def test_erro_do_emissor_nao_e_corrigido(self):
        v = self.valores("de US$ 270 milhões em 2025, para R$ 493 milhões até o final de 2026")
        self.assertEqual([x["moeda"] for x in v], ["USD", "BRL"])

    def test_datas_posterior_ao_corte(self):
        d = rules.extrair_datas("divulgado em 5 de dezembro de 2025 e 30 de junho de 2025", "2025-07-11")
        self.assertEqual([(x["iso"], x["posterior_ao_corte"]) for x in d],
                         [("2025-12-05", True), ("2025-06-30", False)])

    def test_data_de_norma_e_ignorada(self):
        d = rules.extrair_datas("Lei nº 6.404, de 15 de dezembro de 1976, e Resolução CVM nº 44, de 23 de agosto de 2021, "
                                "em 08 de fevereiro de 2025", "2025-02-10")
        self.assertEqual([x["iso"] for x in d], ["2025-02-08"])

    def test_data_invalida_e_ordinal(self):
        self.assertEqual(rules.extrair_datas("31 de fevereiro de 2025", "2025-12-31"), [])
        self.assertEqual(rules.extrair_datas("1º de março de 2025", "2025-12-31")[0]["iso"], "2025-03-01")

    def test_lacunas_derivadas_dos_papeis(self):
        evs = [{"papeis": ["fato_evento"], "valores": []}]
        self.assertEqual(rules.derivar_lacunas(evs), rules.ORDEM_LACUNAS)  # tudo ausente, na ordem do contrato
        evs = [{"papeis": ["quantificacao", "prazo"], "valores": [{"tipo": "percentual"}]},
               {"papeis": ["impacto_declarado", "mitigacao", "condicao_ou_incerteza"], "valores": []}]
        self.assertEqual(rules.derivar_lacunas(evs), ["sem_valor_financeiro"])  # percentual não é valor monetário

    def test_sem_quantificacao_vem_do_papel_nao_dos_valores(self):
        evs = [{"papeis": ["fato_evento", "prazo", "impacto_declarado", "mitigacao", "condicao_ou_incerteza"],
                "valores": [{"tipo": "monetario"}]}]
        self.assertEqual(rules.derivar_lacunas(evs), ["sem_quantificacao"])

    def test_baseline_so_deriva_sem_valor_financeiro(self):
        evs = [{"papeis": ["fato_evento"], "valores": []}]
        self.assertEqual(rules.derivar_lacunas(evs, usar_papeis=False), ["sem_valor_financeiro"])
        evs[0]["valores"] = [{"tipo": "monetario"}]
        self.assertEqual(rules.derivar_lacunas(evs, usar_papeis=False), [])

    def test_oraculo_independente_concorda_com_a_regra(self):
        for nome in CASOS:
            ref = exemplo(nome)
            self.assertEqual(rules.derivar_lacunas(ref["evidencias"]), ref["lacunas"])


def sem_agente(saida: dict) -> dict:
    return {k: v for k, v in saida.items() if k != "agente"}


class PipelineTest(TmpDirMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.pdf = self.tmp / "doc.pdf"
        self.pdf.write_bytes(PDF_FALSO)

    def rodar(self, nome="cosan", paginas=None, rotulador=None, **kw):
        ref = exemplo(nome)
        paginas = paginas if paginas is not None else paginas_fixture(nome)
        args = dict(arquivo_local=self.pdf, metadados=metadados_de(ref), manifesto=self.tmp / "nao_existe.sqlite",
                    extrator=lambda _p: paginas)
        args.update(kw)
        caso = CASOS[nome]
        if rotulador is None:
            return pipeline.gerar_baseline(caso["protocolo"], 1, caso["corte"], **args)
        return pipeline.gerar_evidencias(caso["protocolo"], 1, caso["corte"], rotulador=rotulador,
                                         modelo="llm-falso", **args)

    def assertValida(self, saida, usar_papeis=True):
        self.assertEqual(contrato.erros_schema(saida), [])
        self.assertEqual(contrato.erros_semanticos(saida, usar_papeis=usar_papeis), [])

    def test_baseline_cosan_partes_de_codigo_iguais_a_referencia(self):
        saida = self.rodar("cosan")
        ref = exemplo("cosan")
        self.assertValida(saida, usar_papeis=False)
        self.assertEqual(saida["status"], "ok")
        self.assertEqual(saida["agente"]["modelo"], baseline.MODELO_BASELINE)
        for mine, theirs in zip(saida["evidencias"], ref["evidencias"]):
            for campo in ("segmento_id", "trecho", "pagina", "char_inicio", "char_fim", "valores", "datas",
                          "verificada_no_original"):
                self.assertEqual(mine[campo], theirs[campo], f"{theirs['segmento_id']}.{campo}")
            self.assertEqual(mine["papeis"], ["fato_evento"])
        self.assertEqual(len(saida["evidencias"]), len(ref["evidencias"]))
        self.assertEqual(saida["lacunas"], ["sem_valor_financeiro"])
        self.assertEqual(saida["documento"]["sha256"], hashlib.sha256(PDF_FALSO).hexdigest())

    def test_baseline_mrv_mantem_boilerplate_e_avisa_data_futura(self):
        saida = self.rodar("mrv")
        ref = exemplo("mrv")
        self.assertValida(saida, usar_papeis=False)
        self.assertEqual([e["segmento_id"] for e in saida["evidencias"]], ["p1.s1", "p1.s2", "p1.s3", "p1.s4", "p1.s5"])
        for mine, theirs in zip(saida["evidencias"], ref["evidencias"]):
            for campo in ("trecho", "char_inicio", "char_fim", "valores", "datas"):
                self.assertEqual(mine[campo], theirs[campo], f"{theirs['segmento_id']}.{campo}")
        self.assertEqual(saida["avisos"], ref["avisos"])
        self.assertEqual(saida["lacunas"], [])

    def test_com_rotulador_igual_a_referencia_a_saida_e_identica_ao_exemplo(self):
        """Código + papéis da referência = exemplo do contrato, campo a campo (menos o bloco `agente`)."""
        for nome in CASOS:
            with self.subTest(caso=nome):
                ref = exemplo(nome)
                papeis = {e["segmento_id"]: e["papeis"] for e in ref["evidencias"]}  # s5 da MRV ausente = descartada
                saida = self.rodar(nome, rotulador=lambda segs: papeis)
                self.assertValida(saida)
                # o PDF aqui é falso: o sha256 é o dele (o do PDF real é conferido em RealPdfTest)
                self.assertEqual(saida["documento"]["sha256"], hashlib.sha256(PDF_FALSO).hexdigest())
                saida["documento"]["sha256"] = ref["documento"]["sha256"]
                self.assertEqual(sem_agente(saida), sem_agente(ref))

    def test_rotulador_que_descarta_tudo(self):
        saida = self.rodar("cosan", rotulador=lambda segs: {})
        self.assertEqual(saida["status"], "evidencia_insuficiente")
        self.assertEqual(saida["evidencias"], [])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_texto_insuficiente(self):
        saida = self.rodar("cosan", paginas=[["Imagem escaneada"]] * 6)
        self.assertEqual(saida["status"], "texto_insuficiente")
        self.assertIn("OCR não aplicado", saida["motivo_status"])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_extracao_falha(self):
        def quebra(_p):
            raise extract.ExtracaoErro("pdftotext falhou")

        saida = self.rodar("cosan", extrator=quebra)
        self.assertEqual(saida["status"], "falha")
        self.assertIn("extração", saida["motivo_status"])
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_so_pagina_em_ingles(self):
        ingles = [["The company informs that the meeting of the shareholders will be held in its own time and that "
                   "the board of directors approved the terms of the transaction in the best interest of all."] * 3]
        saida = self.rodar("cosan", paginas=ingles)
        self.assertEqual(saida["status"], "evidencia_insuficiente")
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_pagina_vazia_gera_texto_parcial(self):
        saida = self.rodar("cosan", paginas=paginas_fixture("cosan") + [[]])
        self.assertEqual(saida["status"], "ok")
        self.assertEqual([a["codigo"] for a in saida["avisos"]], ["texto_parcial"])
        self.assertIsNone(saida["avisos"][0]["evidencia"])
        self.assertValida(saida, usar_papeis=False)

    def test_documento_fora_do_corpus_tem_documento_parcial_valido(self):
        saida = pipeline.gerar_baseline("INEXISTENTE", 1, "2025-01-01", manifesto=self.tmp / "nao_existe.sqlite",
                                        extrator=lambda _p: [])
        self.assertEqual(saida["status"], "falha")
        self.assertEqual(saida["documento"]["sha256"], None)
        self.assertEqual(contrato.erros_schema(saida), [])

    def test_versao_nao_vigente_vira_aviso_na_saida(self):
        manifesto = self.tmp / "m.sqlite"
        sha = hashlib.sha256(PDF_FALSO).hexdigest()
        criar_manifesto(manifesto, [{"protocol": "P1", "version": "1", "local_path": "doc.pdf", "sha256": sha},
                                    {"protocol": "P1", "version": "2", "status": "pending"}])
        saida = pipeline.gerar_baseline("P1", 1, "2025-02-10", manifesto=manifesto, raiz=self.tmp, dir_ipe=self.tmp,
                                        extrator=lambda _p: paginas_fixture("cosan"))
        self.assertEqual(saida["status"], "ok")
        self.assertEqual([a["codigo"] for a in saida["avisos"]], ["versao_nao_vigente"])
        self.assertValida(saida, usar_papeis=False)

    def test_data_corte_obrigatoria_e_iso(self):
        for corte in ("", "10/02/2025", None):
            with self.subTest(corte=corte), self.assertRaises(ValueError):
                pipeline.gerar_baseline("P1", 1, corte, extrator=lambda _p: [])

    def pipeline_tenda(self, paginas, layout):
        meta = {"categoria": "Fato Relevante", "assunto": "Guidance", "codigo_cvm": "21148", "data_entrega": "2025-08-07"}
        return pipeline.gerar_baseline("TENDA-P1", 1, "2025-08-07", arquivo_local=self.pdf, metadados=meta,
                                       manifesto=self.tmp / "nao_existe.sqlite",
                                       extrator=lambda _p: paginas, layout_extrator=lambda _p: layout)

    def test_tabela_e_evidencia_comum_sem_campos_novos(self):
        """Contrato congelado: tabela é uma evidência com os mesmos campos de qualquer sentença."""
        saida = self.pipeline_tenda(paginas_fixture("tenda"), layout_fixture("tenda"))
        self.assertValida(saida, usar_papeis=False)
        campos = {"segmento_id", "trecho", "pagina", "char_inicio", "char_fim", "papeis", "valores", "datas",
                  "verificada_no_original"}
        self.assertTrue(all(set(e) == campos for e in saida["evidencias"]))
        tabelas = [e for e in saida["evidencias"] if e["trecho"].startswith("Limites de")]
        self.assertEqual([e["segmento_id"] for e in tabelas], ["p1.s4", "p1.s7"])
        self.assertTrue(all(e["verificada_no_original"] and e["valores"] == [] for e in tabelas))  # número nu fora

    def test_tabela_com_ordem_confiavel_nao_gera_aviso(self):
        saida = self.pipeline_tenda(paginas_fixture("tenda"), layout_fixture("tenda"))
        self.assertEqual([a for a in saida["avisos"] if a["codigo"] == "texto_parcial"], [])

    def test_tabela_com_ordem_duvidosa_gera_aviso_apontando_o_segmento(self):
        saida = self.pipeline_tenda(paginas_fixture("tenda_p2"), layout_fixture("tenda_p2"))
        self.assertValida(saida, usar_papeis=False)
        avisos = [a for a in saida["avisos"] if a["codigo"] == "texto_parcial"]
        self.assertEqual(len(avisos), 1)
        self.assertEqual(avisos[0]["evidencia"], "p1.s1")
        self.assertIn("fora da ordem de leitura", avisos[0]["detalhe"])
        tabela = next(e for e in saida["evidencias"] if e["segmento_id"] == "p1.s1")
        self.assertTrue(tabela["trecho"].endswith("289,4 Atual* Consolidado"))  # o trecho segue literal, e ambíguo

    def test_sem_layout_nao_ha_aviso_de_ordem(self):
        saida = self.pipeline_tenda(paginas_fixture("tenda_p2"), None)
        self.assertEqual([a for a in saida["avisos"] if a["codigo"] == "texto_parcial"], [])

    def test_aviso_de_ordem_some_se_o_rotulador_descarta_a_tabela(self):
        papeis_vazio = lambda segs: {s.segmento_id: (["fato_evento"] if not s.trecho.startswith("Limites de") else []) for s in segs}
        meta = {"categoria": "Fato Relevante", "assunto": "x", "codigo_cvm": "1", "data_entrega": "2025-08-07"}
        saida = pipeline.gerar_evidencias("P", 1, "2025-08-07", rotulador=papeis_vazio, modelo="falso", usar_papeis=False,
                                          arquivo_local=self.pdf, metadados=meta, manifesto=self.tmp / "nao_existe.sqlite",
                                          extrator=lambda _p: paginas_fixture("tenda_p2") + [["Texto de que trata o fato relevante em questão."]],
                                          layout_extrator=lambda _p: layout_fixture("tenda_p2"))
        self.assertEqual([a for a in saida["avisos"] if a["codigo"] == "texto_parcial"], [])  # descartada: sem aviso órfão

    def test_layout_que_falha_nao_derruba_o_pipeline(self):
        def quebra(_p):
            raise extract.ExtracaoErro("pdftotext -layout falhou")

        saida = self.rodar("cosan", layout_extrator=quebra)
        self.assertEqual(saida["status"], "ok")
        self.assertEqual([a for a in saida["avisos"] if a["codigo"] == "texto_parcial"], [])

    def test_layout_desligado(self):
        self.assertEqual(self.rodar("cosan", layout_extrator=None)["status"], "ok")

    def test_idioma_misto_gera_aviso_texto_parcial(self):
        saida = pipeline.gerar_baseline("CPFL-P1", 1, "2025-10-16", arquivo_local=self.pdf,
                                        metadados={"categoria": "Fato Relevante", "assunto": "Renúncia",
                                                   "codigo_cvm": "18660", "data_entrega": "2025-10-16"},
                                        manifesto=self.tmp / "nao_existe.sqlite",
                                        extrator=lambda _p: paginas_fixture("cpfl"), layout_extrator=None)
        self.assertValida(saida, usar_papeis=False)
        misto = [a for a in saida["avisos"] if a["codigo"] == "texto_parcial"]
        self.assertEqual(len(misto), 1)
        self.assertIn("português e inglês", misto[0]["detalhe"])
        self.assertIn(misto[0]["evidencia"], {e["segmento_id"] for e in saida["evidencias"]})
        self.assertIn("carta de renúncia", " ".join(e["trecho"] for e in saida["evidencias"]))

    def test_sem_campos_cortados_e_duracao_preenchida(self):
        saida = self.rodar("cosan")
        self.assertEqual(set(saida["agente"]["duracao_ms"]), {"extracao", "llm", "verificacao"})
        self.assertEqual(saida["modo"], "completo")

    def test_cli_exige_baseline(self):
        from evidencias.__main__ import main

        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
            main(["--protocolo", "x", "--data-corte", "2025-01-01"])
        self.assertEqual(ctx.exception.code, 2)


@unittest.skipUnless(shutil.which("pdftotext"), "poppler (pdftotext) não instalado")
class RealPdfTest(unittest.TestCase):
    """Poppler de verdade em 2 PDFs de tmp/ (ignorado pelo Git). Pulado se os PDFs não existirem."""

    PDFS = {"cosan": RAIZ / "tmp/evidencias_proto/cases/cosan_incendio_moove.pdf",
            "mrv": RAIZ / "tmp/evidencias_proto/cases/mrv_impairment_resia.pdf"}

    def test_pdf_real_reproduz_o_exemplo_nas_partes_de_codigo(self):
        for nome, pdf in self.PDFS.items():
            with self.subTest(caso=nome):
                if not pdf.exists():
                    self.skipTest(f"{pdf.name} ausente")
                ref = exemplo(nome)
                saida = pipeline.gerar_baseline(CASOS[nome]["protocolo"], 1, CASOS[nome]["corte"], arquivo_local=pdf,
                                                metadados=metadados_de(ref), manifesto=Path("/nao/existe.sqlite"))
                self.assertEqual(saida["status"], "ok")
                self.assertEqual(saida["documento"], ref["documento"])  # inclui o sha256 do PDF real
                self.assertEqual(contrato.erros_schema(saida), [])
                mine = {e["segmento_id"]: e for e in saida["evidencias"]}
                for theirs in ref["evidencias"]:
                    for campo in ("trecho", "pagina", "char_inicio", "char_fim", "valores", "datas"):
                        self.assertEqual(mine[theirs["segmento_id"]][campo], theirs[campo])
                self.assertEqual(saida["avisos"], ref["avisos"])

    def test_pdf_real_tenda_e_bb_com_layout(self):
        casos = {"tenda": RAIZ / "tmp/evidencias_proto/cases2/tenda_guidance.pdf",
                 "bb": RAIZ / "tmp/evidencias_proto/cases/bb_payout.pdf"}
        for nome, pdf in casos.items():
            with self.subTest(caso=nome):
                if not pdf.exists():
                    self.skipTest(f"{pdf.name} ausente")
                saida = pipeline.gerar_baseline("P-" + nome, 1, "2025-12-31", arquivo_local=pdf,
                                                metadados={"categoria": "Fato Relevante", "assunto": nome,
                                                           "codigo_cvm": "1", "data_entrega": "2025-12-31"},
                                                manifesto=Path("/nao/existe.sqlite"))
                self.assertEqual(saida["status"], "ok")
                self.assertEqual(contrato.erros_schema(saida), [])
                self.assertEqual(contrato.erros_semanticos(saida, usar_papeis=False), [])
                self.assertTrue(all("tipo_segmento" not in e and "tabela_layout" not in e for e in saida["evidencias"]))
                ordem = [a for a in saida["avisos"] if "fora da ordem" in a["detalhe"]]
                # tenda: só a tabela da p2 (as da p1 estão em ordem); bb: a tabela de datas
                self.assertEqual(len(ordem), 1)
                self.assertEqual(ordem[0]["evidencia"], {"tenda": "p2.s1", "bb": "p1.s4"}[nome])


if __name__ == "__main__":
    unittest.main()
