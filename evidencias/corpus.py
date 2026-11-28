"""Carregador do corpus: (protocolo, versão) -> arquivo local validado + metadados do IPE.

Não baixa nada. Lê o manifesto SQLite do downloader (scripts/download_ipe_documents.py)
e valida a integridade do arquivo antes de entregá-lo à extração.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import hashlib

RAIZ = Path(__file__).resolve().parents[1]
MANIFESTO_PADRAO = RAIZ / "data" / "raw" / "cvm" / "ipe" / "documents_manifest.sqlite"
DIR_IPE_PADRAO = RAIZ / "data" / "raw" / "cvm" / "ipe"

# status devolvidos pelo carregador (subconjunto dos status do contrato)
OK = "ok"
FALHA = "falha"
FORMATO_NAO_SUPORTADO = "formato_nao_suportado"


@dataclass
class Documento:
    protocolo: str
    versao: int
    status: str = OK
    motivo: str | None = None
    caminho: Path | None = None
    sha256: str | None = None
    codigo_cvm: str | None = None
    nome_companhia: str | None = None
    categoria: str | None = None
    assunto: str | None = None
    data_entrega: str | None = None
    avisos: list[dict] = field(default_factory=list)


def _falha(doc: Documento, status: str, motivo: str) -> Documento:
    doc.status, doc.motivo = status, motivo
    return doc


def validar_pdf(conteudo: bytes) -> tuple[str, str | None]:
    """Valida integridade de um PDF em memória. Devolve (status, motivo)."""
    if not conteudo.startswith(b"%PDF"):
        return FORMATO_NAO_SUPORTADO, "arquivo não começa com %PDF (não é PDF)"
    if b"%%EOF" not in conteudo[-1024:]:
        return FALHA, "PDF truncado: sem %%EOF no final"
    return OK, None


def buscar_nome_companhia(dir_ipe: Path, protocolo: str, versao: int, data_entrega: str | None) -> str | None:
    """Nome da companhia na linha do IPE (ZIP anual, CSV ';' em cp1252). Opcional: None se não achar."""
    if not data_entrega or len(data_entrega) < 4:
        return None
    zip_path = dir_ipe / f"ipe_cia_aberta_{data_entrega[:4]}.zip"
    if not zip_path.exists():
        return None
    with zipfile.ZipFile(zip_path) as arquivo:
        for membro in (n for n in arquivo.namelist() if n.lower().endswith(".csv")):
            with arquivo.open(membro) as bruto:
                texto = io.TextIOWrapper(bruto, encoding="cp1252", errors="replace", newline="")
                for linha in csv.DictReader(texto, delimiter=";"):
                    if (linha.get("Protocolo_Entrega") or "").strip() == protocolo and (
                        linha.get("Versao") or ""
                    ).strip() == str(versao):
                        return (linha.get("Nome_Companhia") or "").strip() or None
    return None


def _linha_manifesto(manifesto: Path, protocolo: str, versao: int) -> tuple[sqlite3.Row | None, int | None]:
    """Linha preferida (baixada primeiro) e a maior versão conhecida do protocolo."""
    if not manifesto.exists():
        return None, None
    conexao = sqlite3.connect(f"file:{manifesto}?mode=ro", uri=True)
    conexao.row_factory = sqlite3.Row
    try:
        linha = conexao.execute(
            "SELECT * FROM documents WHERE protocol = ? AND version = ? "
            "ORDER BY (status = 'downloaded') DESC LIMIT 1",
            (protocolo, str(versao)),
        ).fetchone()
        versoes = [r[0] for r in conexao.execute("SELECT version FROM documents WHERE protocol = ?", (protocolo,))]
    finally:
        conexao.close()
    inteiras = [int(v) for v in versoes if str(v).isdigit()]
    return linha, (max(inteiras) if inteiras else None)


def carregar(
    protocolo: str,
    versao: int,
    *,
    manifesto: Path = MANIFESTO_PADRAO,
    raiz: Path = RAIZ,
    dir_ipe: Path = DIR_IPE_PADRAO,
    arquivo_local: Path | None = None,
    metadados: dict | None = None,
) -> Documento:
    """Localiza e valida o documento. Nunca levanta por problema de corpus: devolve status/motivo.

    `arquivo_local` dispensa o caminho do manifesto (mas o sha256 do manifesto, se houver, ainda é conferido).
    `metadados` (categoria, assunto, data_entrega, codigo_cvm, nome) completa o que o manifesto não tiver.
    """
    doc = Documento(protocolo=protocolo, versao=versao)
    linha, maior_versao = _linha_manifesto(manifesto, protocolo, versao)
    meta = dict(metadados or {})

    if linha is not None:
        doc.codigo_cvm = linha["cvm_code"] or None
        doc.categoria = linha["category"] or None
        doc.assunto = linha["subject"] or None
        doc.data_entrega = linha["delivery_date"] or None
    for chave, atributo in (("codigo_cvm", "codigo_cvm"), ("categoria", "categoria"), ("assunto", "assunto"),
                            ("data_entrega", "data_entrega"), ("nome", "nome_companhia")):
        if meta.get(chave) and not getattr(doc, atributo):
            setattr(doc, atributo, meta[chave])
    if linha is not None and not doc.nome_companhia:
        doc.nome_companhia = buscar_nome_companhia(dir_ipe, protocolo, versao, doc.data_entrega)

    if maior_versao is not None and versao < maior_versao:
        doc.avisos.append({"codigo": "versao_nao_vigente", "evidencia": None,
                           "detalhe": f"versão {versao} não é a vigente (existe a versão {maior_versao})"})

    # --- localizar o arquivo ---
    if arquivo_local is not None:
        caminho = Path(arquivo_local)
    elif linha is None:
        return _falha(doc, FALHA, f"documento {protocolo} v{versao} não está no manifesto do corpus")
    elif linha["status"] != "downloaded":
        return _falha(doc, FALHA, f"documento não baixado (status do manifesto: {linha['status']})")
    elif not linha["local_path"]:
        return _falha(doc, FALHA, "manifesto sem local_path")
    else:
        caminho = raiz / linha["local_path"]
    if not caminho.is_file():
        return _falha(doc, FALHA, f"arquivo não encontrado: {caminho}")

    # --- integridade ---
    conteudo = caminho.read_bytes()
    doc.caminho = caminho
    doc.sha256 = hashlib.sha256(conteudo).hexdigest()
    status, motivo = validar_pdf(conteudo)
    if status != OK:
        return _falha(doc, status, motivo or "")
    if linha is not None and linha["sha256"] and linha["sha256"] != doc.sha256:
        return _falha(doc, FALHA, "sha256 do arquivo difere do manifesto (arquivo alterado ou corrompido)")
    return doc
