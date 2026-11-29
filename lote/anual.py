"""Cadeia completa para um ano inteiro: documentos IPE já baixados -> evidências -> análise -> T01 -> T02 -> T03,
e no fim o relatório anual (T04).

Seleção: documentos `downloaded` do manifesto com `delivery_date` no ano e categoria escolhida (padrão: Fato
Relevante), na versão mais recente de cada protocolo, em ordem de data. A lista selecionada vira o conjunto de
saídas esperadas da T04, para que ausências apareçam no funil.

Retomada: cada documento tem uma pasta própria em `<saida>/<protocolo>_v<versao>/`. Se a análise já existe, a etapa
de LLM é pulada (a menos que `reprocessar`), exceto quando terminou em `falha` (LLM fora do ar, resposta inválida):
essa é refeita. As etapas T01 a T03 são idempotentes e sempre rodam de novo. Um erro num documento é registrado e
não interrompe o lote.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from agents.financial import analisar_evidencias
from agents.pipeline import resolve_document, write_json
from decisao import painel as painel_html
from decisao import precos as px
from decisao.avaliador import avaliar_e_gravar
from decisao.entrega import entregar
from decisao.registro import Registro
from decisao.relatorio import ConfigRelatorio, gerar_e_gravar
from decisao.validador import carregar_universo, congelar
from evidencias.pipeline import gerar_evidencias

CATEGORIA_PADRAO = "Fato Relevante"


@dataclass
class ConfigLote:
    ano: int
    manifesto: Path
    universo: Path
    precos: Path
    saida: Path
    registro: Path
    categorias: tuple[str, ...] = (CATEGORIA_PADRAO,)    # vazio = todas
    limite: int | None = None
    workers: int = 1
    reprocessar: bool = False
    anos_calibracao: tuple[int, ...] = ()
    min_amostra: int = 20
    seed: int = 42


@dataclass
class Documento:
    protocolo: str
    versao: int
    data_entrega: str
    categoria: str

    @property
    def pasta(self) -> str:
        return f"{self.protocolo}_v{self.versao}"


@dataclass
class Resultado:
    documento: Documento
    etapa_llm: str = "pendente"          # executada | reaproveitada | erro
    evidencias: str | None = None
    analise: str | None = None
    validacao: str | None = None
    decisao: str | None = None
    avaliacao: str | None = None
    entrega: str | None = None
    erro: str | None = None
    segundos_llm: float = 0.0
    erros_validacao: list[str] = field(default_factory=list)


def selecionar(config: ConfigLote) -> list[Documento]:
    """Versão mais recente de cada protocolo baixado no ano, em ordem de data de entrega e protocolo."""
    conexao = sqlite3.connect(f"file:{Path(config.manifesto).resolve()}?mode=ro", uri=True)
    try:
        linhas = conexao.execute(
            "SELECT protocol, version, delivery_date, category FROM documents "
            "WHERE status = 'downloaded' AND substr(delivery_date, 1, 4) = ?", (str(config.ano),)).fetchall()
    finally:
        conexao.close()
    vigentes: dict[str, Documento] = {}
    for protocolo, versao, entrega, categoria in linhas:
        if config.categorias and categoria not in config.categorias:
            continue
        if not str(versao).isdigit():
            continue
        doc = Documento(protocolo, int(versao), entrega, categoria)
        if protocolo not in vigentes or doc.versao > vigentes[protocolo].versao:
            vigentes[protocolo] = doc
    ordenados = sorted(vigentes.values(), key=lambda d: (d.data_entrega, d.protocolo))
    return ordenados[: config.limite] if config.limite else ordenados


def _etapa_llm(doc: Documento, config: ConfigLote, llm, pasta: Path) -> tuple[dict, dict, dict, str, float]:
    """(pedido, evidências, análise, origem, segundos). Reaproveita a análise gravada quando existe."""
    pedido_path, evid_path, anal_path = pasta / "input.json", pasta / "evidencias.json", pasta / "analise-financeira.json"
    if not config.reprocessar and anal_path.is_file() and evid_path.is_file() and pedido_path.is_file():
        ler = lambda p: json.loads(p.read_text(encoding="utf-8"))
        pedido, evidencias, analise = ler(pedido_path), ler(evid_path), ler(anal_path)
        if "falha" not in (evidencias.get("status"), analise.get("status")):
            return pedido, evidencias, analise, "reaproveitada", 0.0
    inicio = time.monotonic()
    pedido = resolve_document(manifest_path=config.manifesto, securities_path=config.universo,
                              protocol=doc.protocolo, version=doc.versao)
    write_json(pedido_path, pedido)
    diagnostico: dict = {}
    evidencias = gerar_evidencias(doc.protocolo, doc.versao, pedido["data_corte"], llm=llm, manifesto=config.manifesto,
                                  diagnostico=diagnostico)
    write_json(pasta / "evidencias-diagnostico.json", diagnostico)
    write_json(evid_path, evidencias)
    tickers = [row["ticker"] for row in pedido["ativos_candidatos"]]
    analise, erros_contrato = analisar_evidencias(evidencias, tickers, llm)
    write_json(anal_path, analise)
    if erros_contrato:
        write_json(pasta / "analise-erros-contrato.json", {"erros": erros_contrato})
    return pedido, evidencias, analise, "executada", time.monotonic() - inicio


def executar(config: ConfigLote, llm, saida_log: Callable[[str], None] = print) -> dict:
    """Roda o lote inteiro e devolve o resumo (também gravado em `<saida>/resumo.json`)."""
    inicio_lote = time.monotonic()
    documentos = selecionar(config)
    config.saida.mkdir(parents=True, exist_ok=True)
    registro = Registro(config.registro)
    universo = carregar_universo(config.universo)
    saida_log(f"Lote {config.ano}: {len(documentos)} documentos ({', '.join(config.categorias) or 'todas as categorias'})"
              f"{f', limite {config.limite}' if config.limite else ''}; workers={config.workers}")
    if not documentos:
        return _resumo(config, [], [], time.monotonic() - inicio_lote)

    saida_log(f"Carregando preços de {len(universo)} tickers do universo (uma única vez)…")
    precos = px.carregar(config.precos, tickers=set(universo), detalhado=True)   # aberturas: medida operável e T05

    resultados: list[Resultado] = []
    trava = threading.Lock()

    def processar_llm(doc: Documento):
        pasta = config.saida / doc.pasta
        pasta.mkdir(parents=True, exist_ok=True)
        return _etapa_llm(doc, config, llm, pasta)

    def processar_decisao(doc: Documento, saida_llm) -> Resultado:
        pedido, evidencias, analise, origem, segundos = saida_llm
        res = Resultado(doc, etapa_llm=origem, evidencias=evidencias.get("status"), analise=analise.get("status"),
                        segundos_llm=round(segundos, 1))
        candidatos = [row["ticker"] for row in pedido["ativos_candidatos"]]
        relatorio, decisao = congelar(analise, evidencias, registro, universo=universo, calendario=precos.calendario,
                                      candidatos=candidatos)
        res.validacao = relatorio["status"]
        res.erros_validacao = [e["codigo"] for e in relatorio["erros"]]
        if decisao is not None:
            res.decisao = decisao["decision_id"]
            avaliacao = avaliar_e_gravar(decisao, precos, registro)
            res.avaliacao = avaliacao["status"]
            res.entrega = entregar(registro, decisao["decision_id"], avaliacao["evaluation_id"])["status"]
        return res

    def registrar(res: Resultado, n: int) -> None:
        with trava:
            resultados.append(res)
            decorrido = time.monotonic() - inicio_lote
            restante = decorrido / n * (len(documentos) - n)
            detalhe = (f"ERRO {res.erro}" if res.erro else
                       f"evid={res.evidencias} análise={res.analise} T01={res.validacao}"
                       + (f" T02={res.avaliacao} T03={res.entrega}" if res.decisao else "")
                       + (f" [{','.join(res.erros_validacao)}]" if res.erros_validacao else ""))
            saida_log(f"[{n}/{len(documentos)}] {res.documento.data_entrega} {res.documento.protocolo} "
                      f"({res.etapa_llm}, {res.segundos_llm}s) {detalhe} | restante ~{restante / 60:.0f} min")

    with ThreadPoolExecutor(max_workers=max(1, config.workers)) as executor:
        futuros = {executor.submit(processar_llm, doc): doc for doc in documentos}
        for n, futuro in enumerate(as_completed(futuros), start=1):
            doc = futuros[futuro]
            try:
                res = processar_decisao(doc, futuro.result())
            except Exception as erro:          # um documento com problema não derruba o lote
                res = Resultado(doc, etapa_llm="erro", erro=f"{type(erro).__name__}: {erro}")
            registrar(res, n)

    saida_log("Gerando o relatório anual (T04)…")
    relatorio_config = ConfigRelatorio(ano=config.ano, min_sample_size=config.min_amostra, seed=config.seed,
                                       anos_calibracao=config.anos_calibracao,
                                       esperados=tuple(d.protocolo for d in documentos))
    relatorios = gerar_e_gravar(registro, relatorio_config)

    linhas_ano = painel_html.linhas_ano(registro, config.ano)
    if linhas_ano:
        painel_path = painel_html.gravar(config.saida / "painel.html",
                                         painel_html.renderizar(decisoes_ano=linhas_ano))
        saida_log(f"Painel:     {painel_path}")

    return _resumo(config, resultados, relatorios, time.monotonic() - inicio_lote)


def _resumo(config: ConfigLote, resultados: list[Resultado], relatorios: list[dict], segundos: float) -> dict:
    contar = lambda campo: dict(sorted(_contagem(getattr(r, campo) for r in resultados).items()))
    resumo = {
        "ano": config.ano,
        "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "categorias": list(config.categorias),
        "documentos": len(resultados),
        "duracao_min": round(segundos / 60, 1),
        "etapa_llm": contar("etapa_llm"),
        "evidencias": contar("evidencias"),
        "analise": contar("analise"),
        "validacao": contar("validacao"),
        "avaliacao": contar("avaliacao"),
        "entrega": contar("entrega"),
        "erros_validacao": dict(sorted(_contagem(c for r in resultados for c in r.erros_validacao).items())),
        "erros": [{"protocolo": r.documento.protocolo, "erro": r.erro} for r in resultados if r.erro],
        "relatorios": [r["report_id"] for r in relatorios],
        "registro": str(config.registro),
    }
    config.saida.mkdir(parents=True, exist_ok=True)
    (config.saida / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {**resumo, "relatorios_completos": relatorios}


def _contagem(valores) -> dict:
    contagem: dict = {}
    for valor in valores:
        chave = "—" if valor is None else valor
        contagem[chave] = contagem.get(chave, 0) + 1
    return contagem
