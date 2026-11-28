"""Pipeline do agente: (protocolo, versão, data_corte) -> JSON do contrato.

O rotulador (`papeis` por segmento) é injetável: baseline sem LLM aqui; o LLM entra no B3.
O pipeline nunca levanta por problema de documento: devolve `status != ok` com `motivo_status`.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from . import SCHEMA_VERSION
from . import corpus, extract, rules, segment
from .corpus import Documento
from .segment import Segmento

# rotulador: segmentos -> {segmento_id: [papeis]}; lista vazia/ausente = sentença descartada
Rotulador = Callable[[list[Segmento]], dict[str, list[str]]]

_RE_DATA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _bloco_documento(doc: Documento) -> dict:
    bloco: dict = {"protocolo": doc.protocolo, "versao": doc.versao, "sha256": doc.sha256,
                   "categoria": doc.categoria, "assunto_declarado": doc.assunto, "data_entrega": doc.data_entrega}
    if doc.codigo_cvm:
        companhia = {"codigo_cvm": str(doc.codigo_cvm)}
        if doc.nome_companhia:
            companhia["nome"] = doc.nome_companhia
        bloco["companhia"] = companhia
    return bloco


def _saida(doc: Documento, data_corte: str, modelo: str, *, status: str, motivo: str | None,
           evidencias: list[dict], lacunas: list[str], avisos: list[dict], duracao: dict,
           prompt_hash: str | None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION, "status": status, "motivo_status": motivo,
        "data_corte": data_corte, "modo": "completo",
        "agente": {"modelo": modelo, "prompt_hash": prompt_hash, "extracao": "poppler-pdftotext",
                   "ocr_aplicado": False, "duracao_ms": duracao},
        "documento": _bloco_documento(doc), "evidencias": evidencias, "lacunas": lacunas, "avisos": avisos,
    }


def gerar_evidencias(
    protocolo: str,
    versao: int,
    data_corte: str,
    *,
    rotulador: Rotulador,
    modelo: str,
    usar_papeis: bool = True,
    prompt_hash: str | None = None,
    arquivo_local: Path | None = None,
    metadados: dict | None = None,
    manifesto: Path = corpus.MANIFESTO_PADRAO,
    raiz: Path = corpus.RAIZ,
    dir_ipe: Path = corpus.DIR_IPE_PADRAO,
    extrator: Callable[[Path], list[list[str]]] = extract.extrair_paginas,
    layout_extrator: Callable[[Path], list[str]] | None = extract.extrair_layout,
) -> dict:
    """`usar_papeis=False` (baseline) restringe as lacunas a `sem_valor_financeiro`."""
    if not _RE_DATA_ISO.match(data_corte or ""):
        raise ValueError(f"data_corte deve ser AAAA-MM-DD, recebido: {data_corte!r}")
    duracao = {"extracao": 0, "llm": 0, "verificacao": 0}

    def ms(inicio: float) -> int:
        return round((time.perf_counter() - inicio) * 1000)

    def encerrar(doc: Documento, status: str, motivo: str | None, evidencias=(), lacunas=(), avisos=()):
        return _saida(doc, data_corte, modelo, status=status, motivo=motivo, evidencias=list(evidencias),
                      lacunas=list(lacunas), avisos=list(avisos), duracao=duracao, prompt_hash=prompt_hash)

    inicio = time.perf_counter()
    doc = corpus.carregar(protocolo, versao, manifesto=manifesto, raiz=raiz, dir_ipe=dir_ipe,
                          arquivo_local=arquivo_local, metadados=metadados)
    if doc.status != corpus.OK:
        duracao["extracao"] = ms(inicio)
        return encerrar(doc, doc.status, doc.motivo, avisos=doc.avisos)

    try:
        paginas = extrator(doc.caminho)
    except extract.ExtracaoErro as exc:
        duracao["extracao"] = ms(inicio)
        return encerrar(doc, "falha", f"extração de texto falhou: {exc}", avisos=doc.avisos)
    avisos = list(doc.avisos)
    if extract.texto_insuficiente(paginas):
        duracao["extracao"] = ms(inicio)
        media = extract.total_caracteres(paginas) / max(len(paginas), 1)
        return encerrar(doc, "texto_insuficiente",
                        f"{extract.total_caracteres(paginas)} caracteres em {len(paginas)} páginas "
                        f"(média {media:.0f} < {extract.LIMITE_CARACTERES_POR_PAGINA}); provável PDF-imagem, OCR não aplicado",
                        avisos=avisos)
    vazias = extract.paginas_vazias(paginas)
    if vazias:
        avisos.append({"codigo": "texto_parcial", "evidencia": None,
                       "detalhe": f"páginas sem texto extraível: {vazias}"})
    paginas_layout = None
    if layout_extrator is not None:
        try:
            paginas_layout = layout_extrator(doc.caminho)  # só para ler tabelas; se falhar, segue sem layout
        except extract.ExtracaoErro:
            paginas_layout = None
    segmentos = segment.segmentar(paginas, paginas_layout=paginas_layout)
    duracao["extracao"] = ms(inicio)
    if not segmentos:
        return encerrar(doc, "evidencia_insuficiente", "nenhuma sentença de corpo em português encontrada",
                        avisos=avisos)

    inicio = time.perf_counter()
    papeis_por_id = rotulador(segmentos)
    duracao["llm"] = ms(inicio)

    inicio = time.perf_counter()
    evidencias: list[dict] = []
    for seg in segmentos:
        papeis = papeis_por_id.get(seg.segmento_id) or []
        if not papeis:
            continue  # sem papel = descartada
        evidencia = {
            "segmento_id": seg.segmento_id, "trecho": seg.trecho, "pagina": seg.pagina,
            "char_inicio": seg.char_inicio, "char_fim": seg.char_fim, "papeis": list(papeis),
            "valores": rules.extrair_valores(seg.trecho),
            "datas": rules.extrair_datas(seg.trecho, data_corte),
            "verificada_no_original": seg.conferido(),
        }
        # contrato congelado: tabela é uma evidência comum (sem campo próprio); só a ordem duvidosa é avisada
        if seg.ordem_confiavel is False:
            avisos.append({"codigo": "texto_parcial", "evidencia": seg.segmento_id,
                           "detalhe": "tabela com células fora da ordem de leitura (rótulos e números podem estar "
                                      "desalinhados): não associe números a rótulos ou colunas só pela ordem do trecho"})
        if seg.idioma == "misto":
            avisos.append({"codigo": "texto_parcial", "evidencia": seg.segmento_id,
                           "detalhe": "sentença com português e inglês misturados (provável layout em duas colunas)"})
        evidencias.append(evidencia)
    avisos += rules.derivar_avisos(evidencias, data_corte)
    lacunas = rules.derivar_lacunas(evidencias, usar_papeis=usar_papeis)
    duracao["verificacao"] = ms(inicio)
    if not evidencias:
        return encerrar(doc, "evidencia_insuficiente", "o rotulador não manteve nenhuma sentença", avisos=avisos)
    return encerrar(doc, "ok", None, evidencias, lacunas, avisos)


def gerar_baseline(protocolo: str, versao: int, data_corte: str, **kwargs) -> dict:
    """Baseline sem LLM (régua de teste local; não é a saída entregue à análise)."""
    from .baseline import MODELO_BASELINE, rotular_baseline

    return gerar_evidencias(protocolo, versao, data_corte, rotulador=rotular_baseline,
                            modelo=MODELO_BASELINE, usar_papeis=False, **kwargs)
