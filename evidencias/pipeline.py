"""Pipeline do agente: (protocolo, versão, data_corte) -> JSON do contrato v2.1.

O LLM lê o documento inteiro e escreve as evidências, só descrições (extrator.py). O código faz o resto: corpus,
extração de texto, tabelas, conferência da descrição, trechos de apoio (apoio.py), `valores`, `datas`, `lacunas`,
`avisos` e `status`.
O pipeline nunca levanta por problema de documento ou de LLM: devolve `status != ok` com `motivo_status`.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from . import SCHEMA_VERSION
from . import corpus, diagnostico as diag, extract, rules, segment, taxonomia as tax
from . import extrator as agente_llm
from .corpus import Documento
from .llm import ClienteLLM, LLMErro

_RE_DATA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# a chamada é única, com o documento inteiro: documento longo (livro, ITR/DFP) está fora da POC
MAX_CARACTERES_DOCUMENTO = 120_000

DETALHE_TABELA = ("a evidência usa uma tabela cujo trecho tem as células fora da ordem de leitura; a descrição foi "
                  "escrita a partir da leitura alinhada: não associe números a rótulos ou colunas só pela ordem do trecho")
DETALHE_MISTO = "trecho com português e inglês misturados (provável layout em duas colunas)"


def _bloco_documento(doc: Documento) -> dict:
    bloco: dict = {"protocolo": doc.protocolo, "versao": doc.versao, "sha256": doc.sha256,
                   "categoria": doc.categoria, "assunto_declarado": doc.assunto, "data_entrega": doc.data_entrega}
    if doc.codigo_cvm:
        companhia = {"codigo_cvm": str(doc.codigo_cvm)}
        if doc.nome_companhia:
            companhia["nome"] = doc.nome_companhia
        bloco["companhia"] = companhia
    return bloco


def _saida(doc: Documento, data_corte: str, modelo: str, *, status: str, motivo: str | None, evidencias: list[dict],
           lacunas: list[str], avisos: list[dict], duracao: dict, prompt_hash: str | None,
           evento_classe: dict | None) -> dict:
    saida = {
        "schema_version": SCHEMA_VERSION, "status": status, "motivo_status": motivo,
        "data_corte": data_corte, "modo": "completo",
        "agente": {"modelo": modelo, "prompt_hash": prompt_hash, "extracao": "poppler-pdftotext",
                   "ocr_aplicado": False, "duracao_ms": duracao},
        "documento": _bloco_documento(doc),
    }
    if evento_classe is not None:  # só com status = ok
        saida["evento_classe"] = evento_classe
    saida.update({"evidencias": evidencias, "lacunas": lacunas, "avisos": avisos})
    return saida


def gerar_evidencias(
    protocolo: str,
    versao: int,
    data_corte: str,
    *,
    llm: ClienteLLM,
    taxonomia: tax.Taxonomia | None = None,
    modelo: str | None = None,
    arquivo_local: Path | None = None,
    metadados: dict | None = None,
    manifesto: Path = corpus.MANIFESTO_PADRAO,
    raiz: Path = corpus.RAIZ,
    dir_ipe: Path = corpus.DIR_IPE_PADRAO,
    extrator_texto: Callable[[Path], list[list[str]]] = extract.extrair_paginas,
    extrator_layout: Callable[[Path], list[str]] | None = extract.extrair_layout,
    diagnostico: dict | None = None,
) -> dict:
    """`diagnostico` (opcional): dicionário que a função preenche com métricas de log (cobertura, rejeições,
    tentativas, origem da classe). Nada disso entra no contrato."""
    if not _RE_DATA_ISO.match(data_corte or ""):
        raise ValueError(f"data_corte deve ser AAAA-MM-DD, recebido: {data_corte!r}")
    taxonomia = taxonomia or tax.carregar()
    modelo = modelo or getattr(llm, "modelo", "desconhecido")
    hash_prompt = agente_llm.prompt_hash(taxonomia)
    duracao = {"extracao": 0, "llm": 0, "verificacao": 0}
    log = diagnostico if diagnostico is not None else {}

    def ms(inicio: float) -> int:
        return round((time.perf_counter() - inicio) * 1000)

    def encerrar(doc: Documento, status: str, motivo: str | None, avisos=()):
        return _saida(doc, data_corte, modelo, status=status, motivo=motivo, evidencias=[], lacunas=[],
                      avisos=list(avisos), duracao=duracao, prompt_hash=hash_prompt, evento_classe=None)

    inicio = time.perf_counter()
    doc = corpus.carregar(protocolo, versao, manifesto=manifesto, raiz=raiz, dir_ipe=dir_ipe,
                          arquivo_local=arquivo_local, metadados=metadados)
    if doc.status != corpus.OK:
        duracao["extracao"] = ms(inicio)
        return encerrar(doc, doc.status, doc.motivo, doc.avisos)

    try:
        paginas = extrator_texto(doc.caminho)
    except extract.ExtracaoErro as exc:
        duracao["extracao"] = ms(inicio)
        return encerrar(doc, "falha", f"extração de texto falhou: {exc}", doc.avisos)
    avisos = list(doc.avisos)
    if extract.texto_insuficiente(paginas):
        duracao["extracao"] = ms(inicio)
        total = extract.total_caracteres(paginas)
        return encerrar(doc, "texto_insuficiente",
                        f"{total} caracteres em {len(paginas)} páginas (média {total / max(len(paginas), 1):.0f} < "
                        f"{extract.LIMITE_CARACTERES_POR_PAGINA}); provável PDF-imagem, OCR não aplicado", avisos)
    vazias = extract.paginas_vazias(paginas)
    if vazias:
        avisos.append({"codigo": "texto_parcial", "evidencia": None, "detalhe": f"páginas sem texto extraível: {vazias}"})
    paginas_layout = None
    if extrator_layout is not None:
        try:
            paginas_layout = extrator_layout(doc.caminho)  # só apoio de leitura de tabelas: se falhar, segue sem
        except extract.ExtracaoErro:
            paginas_layout = None
    tabelas = segment.tabelas_detectadas(paginas, paginas_layout)
    textos_paginas = [extract.texto_pagina(p) for p in paginas]
    candidatos = segment.segmentar(paginas, paginas_layout=paginas_layout)   # frases e tabelas do corpo, em português
    total_caracteres = sum(len(t) for t in textos_paginas)
    max_tokens = agente_llm.max_tokens_para(total_caracteres)
    duracao["extracao"] = ms(inicio)
    if total_caracteres > MAX_CARACTERES_DOCUMENTO:
        return encerrar(doc, "falha", f"documento com mais de {MAX_CARACTERES_DOCUMENTO} caracteres: fora da chamada "
                                      "única da POC (documento longo)", avisos)

    mensagens = agente_llm.montar_mensagens(taxonomia, textos_paginas, doc.categoria, doc.assunto,
                                            [(t["pagina"], t["layout"]) for t in tabelas if t["layout"]])
    inicio = time.perf_counter()
    try:
        resultado = agente_llm.extrair(llm, mensagens, taxonomia, candidatos, textos_paginas=textos_paginas,
                                          max_tokens=max_tokens)
    except LLMErro as exc:
        duracao["llm"] = ms(inicio)
        return encerrar(doc, "falha", str(exc), avisos)
    except agente_llm.RespostaInvalida as exc:
        duracao["llm"] = ms(inicio)
        return encerrar(doc, "falha", str(exc), avisos)
    duracao["llm"] = ms(inicio)

    inicio = time.perf_counter()
    evidencias: list[dict] = []
    for k, ev in enumerate(resultado.evidencias, 1):
        textos = [s.trecho for s in ev.segmentos]
        evidencias.append({
            "id": f"ev{k}", "papeis": ev.papeis, "descricao": ev.descricao,
            "segmentos": [{"pagina": s.pagina, "char_inicio": s.char_inicio, "char_fim": s.char_fim, "trecho": s.trecho}
                          for s in ev.segmentos],
            "valores": rules.valores_da_evidencia(ev.descricao, textos),
            "datas": rules.datas_da_evidencia(ev.descricao, textos, data_corte),
            "verificada_no_original": all(
                textos_paginas[s.pagina - 1][s.char_inicio:s.char_fim] == s.trecho for s in ev.segmentos),
        })
    avisos += rules.derivar_avisos(evidencias, data_corte)
    for ev in evidencias:
        if any(t["ordem_confiavel"] is False and t["pagina"] == s["pagina"]
               and s["char_inicio"] < t["char_fim"] and t["char_inicio"] < s["char_fim"]
               for s in ev["segmentos"] for t in tabelas):
            avisos.append({"codigo": "texto_parcial", "evidencia": ev["id"], "detalhe": DETALHE_TABELA})
        if any(segment.idioma_do_texto(s["trecho"]) == "misto" for s in ev["segmentos"]):
            avisos.append({"codigo": "texto_parcial", "evidencia": ev["id"], "detalhe": DETALHE_MISTO})
    lacunas = rules.derivar_lacunas(evidencias, usar_papeis=True)
    duracao["verificacao"] = ms(inicio)

    log.update({"tentativas": resultado.tentativas, "reparos": resultado.reparos, "rejeitadas": resultado.rejeitadas,
                "respostas_cortadas": resultado.respostas_cortadas, "max_tokens_pedido": max_tokens,
                "classe_origem": resultado.classe_origem,
                "descricao_outro": resultado.descricao_outro,
                "cobertura": diag.cobertura(paginas, evidencias, data_corte), "duracao_ms": dict(duracao)})
    if not evidencias:
        return encerrar(doc, "evidencia_insuficiente",
                        f"o LLM não produziu nenhuma evidência válida ({len(resultado.rejeitadas)} rejeitadas)", avisos)
    return _saida(doc, data_corte, modelo, status="ok", motivo=None, evidencias=evidencias, lacunas=lacunas,
                  avisos=avisos, duracao=duracao, prompt_hash=hash_prompt,
                  evento_classe={"taxonomia": taxonomia.id, "codigos": resultado.evento_classe})
