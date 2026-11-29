"""Harness de avaliação do agente de evidências: roda `pipeline.gerar_evidencias` sobre alguns documentos locais e
agrega métricas. Padrão: LLM FALSO heurístico (`dev.LLMFalsoHeuristico`), sem endpoint e sem rede.

    python -m evidencias.eval --indice tmp/eval/indice_local.json            # os documentos do índice
    python -m evidencias.eval doc1.pdf doc2.pdf --data-corte-padrao 2025-01-31  # sem índice

Limites de segurança (decisão do projeto: escala mínima): **teto duro de 20 documentos distintos** (duplicatas por
sha256 são ignoradas antes de contar); o agente NUNCA baixa nada; o cliente real só roda com `--real` e um
`config/evidencias.yml` com o modelo configurado (não use sem endpoint no ar).

Saída em `tmp/eval/` (ignorado pelo Git): `eval.json` (tudo), `eval.md` (tabela e problemas), `classes.jsonl`
(uma linha por documento: classe, origem da classe, `descricao_outro`) e `saidas/*.json` (a saída de cada documento).

Índice (`--indice`): lista JSON de `{"arquivo", "protocolo", "versao", "data_corte", "metadados": {categoria,
assunto, data_entrega, codigo_cvm, nome}}`; `arquivo` relativo ao diretório de trabalho ou absoluto.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Callable

from . import contrato, dev, extract, llm as modulo_llm, pipeline
from .corpus import RAIZ

TETO_DOCUMENTOS = 20
SAIDA_PADRAO = RAIZ / "tmp" / "eval"
META_COBERTURA = 0.90        # provisória (sem base empírica): só sinaliza no relatório
MAX_FRASES_NAO_COBERTAS = 10  # por documento, no eval.json
MAX_FRASES_NO_RELATORIO = 3


class TetoExcedido(ValueError):
    """Mais documentos distintos do que o teto duro permite."""


# ------------------------------------------------------------------------------------------------ entrada
def montar_entradas(arquivos: list[Path], indice: Path | None, data_corte_padrao: str | None) -> list[dict]:
    """Lista de entradas {arquivo, protocolo, versao, data_corte, metadados}. Sem índice, o protocolo é o nome do
    arquivo e a data de corte vem de `--data-corte-padrao` (obrigatória nesse caso)."""
    entradas: list[dict] = []
    if indice is not None:
        brutas = json.loads(Path(indice).read_text(encoding="utf-8"))
        for k, e in enumerate(brutas, 1):
            for chave in ("arquivo", "protocolo", "data_corte"):
                if not e.get(chave):
                    raise ValueError(f"índice {indice}: item {k} sem '{chave}'")
            entradas.append({"arquivo": Path(e["arquivo"]), "protocolo": e["protocolo"], "versao": int(e.get("versao", 1)),
                             "data_corte": e["data_corte"], "metadados": e.get("metadados") or {}})
    for caminho in arquivos:
        caminho = Path(caminho)
        pdfs = sorted(caminho.glob("*.pdf")) if caminho.is_dir() else [caminho]
        for pdf in pdfs:
            if not data_corte_padrao:
                raise ValueError("sem índice, informe --data-corte-padrao AAAA-MM-DD")
            entradas.append({"arquivo": pdf, "protocolo": pdf.stem, "versao": 1,
                             "data_corte": data_corte_padrao, "metadados": {}})
    if not entradas:
        raise ValueError("nenhum documento: informe PDFs/diretórios ou --indice")
    return entradas


def sem_duplicatas(entradas: list[dict]) -> tuple[list[dict], list[dict]]:
    """(distintas, duplicadas) por sha256 do arquivo; arquivo ilegível passa adiante (o pipeline o reporta)."""
    vistos: dict[str, dict] = {}
    distintas, duplicadas = [], []
    for e in entradas:
        try:
            sha = hashlib.sha256(Path(e["arquivo"]).read_bytes()).hexdigest()
        except OSError:
            distintas.append(e)
            continue
        if sha in vistos:
            duplicadas.append({"arquivo": str(e["arquivo"]), "igual_a": str(vistos[sha]["arquivo"]), "sha256": sha})
        else:
            vistos[sha] = e
            distintas.append(e)
    return distintas, duplicadas


def conferir_teto(distintas: list[dict]) -> None:
    if len(distintas) > TETO_DOCUMENTOS:
        raise TetoExcedido(f"{len(distintas)} documentos distintos; o teto duro é {TETO_DOCUMENTOS} "
                           "(escala mínima: só aumente com autorização de quem responde pelo agente, mudando TETO_DOCUMENTOS)")


# ------------------------------------------------------------------------------------------------ medição
class Medidor:
    """Embrulha um cliente LLM e mede chamadas e tamanhos (em caracteres; estimativa grosseira de custo)."""

    def __init__(self, interno):
        self.interno = interno
        self.modelo = getattr(interno, "modelo", "desconhecido")
        self.chamadas = 0
        self.prompt_chars = None   # tamanho do prompt da 1ª chamada (o documento inteiro)
        self.max_tokens_pedido = None  # limite de saída pedido na 1ª chamada
        self.entrada_chars = 0     # soma de todas as chamadas (inclui reparos e retentativas)
        self.saida_chars = 0

    @property
    def ultimo_finish_reason(self):
        return getattr(self.interno, "ultimo_finish_reason", None)

    def completar(self, mensagens: list[dict], schema: dict | None = None, max_tokens: int | None = None) -> str:
        tam = sum(len(m["content"]) for m in mensagens)
        self.chamadas += 1
        self.prompt_chars = tam if self.prompt_chars is None else self.prompt_chars
        self.max_tokens_pedido = max_tokens if self.chamadas == 1 else self.max_tokens_pedido
        self.entrada_chars += tam
        resposta = self.interno.completar(mensagens, schema, **({"max_tokens": max_tokens} if max_tokens else {}))
        self.saida_chars += len(resposta)
        return resposta


def categoria_do_erro(erro: str) -> str:
    for trecho, categoria in (("da descrição não aparece", "descricao_numero_ou_data"),
                              ("o reparo veio inválido", "reparo_invalido")):
        if trecho in erro:
            return categoria
    return "outro"


def _contar(itens) -> dict:
    contagem: dict = {}
    for i in itens:
        contagem[i] = contagem.get(i, 0) + 1
    return dict(sorted(contagem.items()))


# ------------------------------------------------------------------------------------------------ um documento
def avaliar_documento(entrada: dict, fabrica_llm: Callable[[], object], **extra) -> tuple[dict, dict | None]:
    """(registro de métricas, saída do contrato ou None se o harness falhou)."""
    medidor = Medidor(fabrica_llm())
    log: dict = {}
    paginas_vistas: list[list[list[str]]] = []
    base_extrator = extra.pop("extrator_texto", extract.extrair_paginas)  # injetável (testes sem PDF)

    def extrair_e_guardar(caminho):
        paginas = base_extrator(caminho)
        paginas_vistas.append(paginas)
        return paginas

    inicio = time.perf_counter()
    registro: dict = {"arquivo": str(entrada["arquivo"]), "protocolo": entrada["protocolo"], "versao": entrada["versao"],
                      "data_corte": entrada["data_corte"]}
    try:
        saida = pipeline.gerar_evidencias(
            entrada["protocolo"], entrada["versao"], entrada["data_corte"], llm=medidor,
            arquivo_local=Path(entrada["arquivo"]), metadados=entrada["metadados"] or None, diagnostico=log,
            extrator_texto=extrair_e_guardar, **extra)
    except Exception as exc:  # o harness continua nos demais documentos; o erro aparece no relatório
        registro.update({"status": "erro_harness", "motivo_status": f"{type(exc).__name__}: {exc}"})
        return registro, None
    total_ms = round((time.perf_counter() - inicio) * 1000)

    erros_contrato = contrato.erros_schema(saida)
    if saida["status"] == "ok" and paginas_vistas:
        erros_contrato += contrato.erros_semanticos(saida)
        erros_contrato += contrato.erros_contra_paginas(saida, [extract.texto_pagina(p) for p in paginas_vistas[0]])
    sem_metadados = not entrada["metadados"]
    if sem_metadados:  # sem categoria/assunto/companhia o bloco `documento` fica incompleto: é do insumo, não do código
        erros_contrato = [e for e in erros_contrato if not e.startswith("documento")]
    rejeitadas = log.get("rejeitadas", [])
    cob = log.get("cobertura") or {}
    registro.update({
        "status": saida["status"], "motivo_status": saida["motivo_status"],
        "sha256": saida["documento"].get("sha256"),
        "n_evidencias": len(saida["evidencias"]),
        "tentativas": log.get("tentativas"), "reparos": log.get("reparos"),
        "respostas_cortadas": log.get("respostas_cortadas"), "max_tokens_pedido": medidor.max_tokens_pedido,
        "n_rejeitadas": len(rejeitadas),
        "motivos_rejeicao": _contar(categoria_do_erro(e) for r in rejeitadas for e in r["erros"]),
        "rejeitadas": rejeitadas,
        "cobertura": ({**{k: cob.get(k) for k in ("frases", "frases_com_valor_ou_data", "cobertas", "nao_cobertas",
                                                  "taxa", "caracteres_cobertos_pct")},
                       "frases_nao_cobertas": cob.get("frases_nao_cobertas", [])[:MAX_FRASES_NAO_COBERTAS]}
                      if cob else None),
        "classe_origem": log.get("classe_origem"),
        "codigos": (saida.get("evento_classe") or {}).get("codigos"),
        "descricao_outro": log.get("descricao_outro"),
        "duracao_ms": {**saida["agente"]["duracao_ms"], "total": total_ms},
        "chamadas_llm": medidor.chamadas, "prompt_chars": medidor.prompt_chars,
        "entrada_chars_total": medidor.entrada_chars, "saida_chars": medidor.saida_chars,
        "avisos": _contar(a["codigo"] for a in saida["avisos"]),
        "lacunas": saida["lacunas"], "erros_contrato": erros_contrato, "sem_metadados": sem_metadados,
    })
    return registro, saida


# ------------------------------------------------------------------------------------------------ agregação
def _estat(valores: list) -> dict | None:
    valores = [v for v in valores if v is not None]
    if not valores:
        return None
    return {"n": len(valores), "min": min(valores), "media": round(statistics.mean(valores), 2),
            "mediana": statistics.median(valores), "max": max(valores)}


def agregar(docs: list[dict]) -> dict:
    ok = [d for d in docs if d["status"] == "ok"]
    com_llm = [d for d in docs if d.get("chamadas_llm")]
    finais = sum(d.get("n_evidencias", 0) for d in docs)
    rejeitadas = sum(d.get("n_rejeitadas", 0) for d in docs)
    com_cob = [d for d in docs if d.get("cobertura") and d["cobertura"].get("taxa") is not None]
    relevantes = sum(d["cobertura"]["frases_com_valor_ou_data"] for d in com_cob)
    cobertas = sum(d["cobertura"]["cobertas"] for d in com_cob)
    outro = [d for d in ok if d.get("codigos") == ["outro"]]
    motivos: dict = {}
    for d in docs:
        for k, n in d.get("motivos_rejeicao", {}).items():
            motivos[k] = motivos.get(k, 0) + n
    avisos: dict = {}
    for d in docs:
        for k, n in d.get("avisos", {}).items():
            avisos[k] = avisos.get(k, 0) + n
    return {
        "documentos": len(docs),
        "por_status": _contar(d["status"] for d in docs),
        "evidencias_por_documento_ok": _estat([d["n_evidencias"] for d in ok]),
        "llm": {"documentos_com_chamada": len(com_llm), "chamadas": sum(d["chamadas_llm"] for d in com_llm),
                "tentativas_formato": sum(d["tentativas"] or 0 for d in com_llm),
                "reparos": sum(d["reparos"] or 0 for d in com_llm),
                "respostas_cortadas": sum(d.get("respostas_cortadas") or 0 for d in com_llm),
                "documentos_com_reparo": sum(1 for d in com_llm if d["reparos"]),
                "evidencias_rejeitadas": rejeitadas,
                "taxa_rejeicao": round(rejeitadas / (rejeitadas + finais), 4) if rejeitadas + finais else None,
                "motivos_rejeicao": dict(sorted(motivos.items()))},
        "cobertura": {"documentos_medidos": len(com_cob),
                      "taxa_media_por_documento": round(statistics.mean(d["cobertura"]["taxa"] for d in com_cob), 4)
                      if com_cob else None,
                      "taxa_global": round(cobertas / relevantes, 4) if relevantes else None,
                      "frases_com_valor_ou_data": relevantes, "nao_cobertas": relevantes - cobertas,
                      "documentos_abaixo_da_meta": sum(1 for d in com_cob if d["cobertura"]["taxa"] < META_COBERTURA),
                      "meta_provisoria": META_COBERTURA},
        "classe": {"documentos_ok": len(ok), "outro": len(outro),
                   "frequencia_outro": round(len(outro) / len(ok), 4) if ok else None,
                   "origem": _contar(d["classe_origem"] for d in ok if d.get("classe_origem"))},
        "duracao_ms": {etapa: _estat([d["duracao_ms"][etapa] for d in com_llm])
                       for etapa in ("extracao", "llm", "verificacao", "total")},
        "prompt_chars": _estat([d["prompt_chars"] for d in com_llm]),
        "avisos": dict(sorted(avisos.items())),
        "contrato_invalido": [d["protocolo"] for d in docs if d.get("erros_contrato")],
    }


def problemas(docs: list[dict]) -> list[str]:
    """Lista legível do que merece olhar, derivada dos registros (sem julgamento sobre o LLM real)."""
    p = []
    for d in docs:
        nome = f"`{Path(d['arquivo']).name}`"
        if d["status"] != "ok":
            p.append(f"{nome}: status `{d['status']}`: {d.get('motivo_status')}")
            continue
        if d["n_rejeitadas"]:
            p.append(f"{nome}: {d['n_rejeitadas']} evidência(s) rejeitada(s) após o reparo: {d['motivos_rejeicao']}")
        if d["reparos"]:
            p.append(f"{nome}: precisou de {d['reparos']} reparo(s)")
        if d["tentativas"] and d["tentativas"] > 1:
            p.append(f"{nome}: {d['tentativas']} tentativas de formato")
        if d["classe_origem"] != "llm":
            p.append(f"{nome}: classe com origem `{d['classe_origem']}`")
        cob = d.get("cobertura")
        if cob and cob["taxa"] is not None and cob["taxa"] < META_COBERTURA:
            exemplos = "; ".join(f["trecho"][:80] for f in cob["frases_nao_cobertas"][:MAX_FRASES_NO_RELATORIO])
            p.append(f"{nome}: cobertura {cob['taxa']:.0%} ({cob['nao_cobertas']} frase(s) com valor ou data sem "
                     f"evidência), ex.: {exemplos}")
        if d.get("sem_metadados"):
            p.append(f"{nome}: sem metadados (índice): o bloco `documento` não foi conferido contra o contrato")
        if d["erros_contrato"]:
            p.append(f"{nome}: **violação do contrato**: {d['erros_contrato'][:3]}")
        parcial = d["avisos"].get("texto_parcial")
        if parcial:
            p.append(f"{nome}: {parcial} aviso(s) `texto_parcial` (tabela de ordem duvidosa ou duas colunas)")
    return p


# ------------------------------------------------------------------------------------------------ relatório
def _pct(x) -> str:
    return "-" if x is None else f"{x:.0%}"


def renderizar_md(resultado: dict) -> str:
    docs, ag = resultado["documentos"], resultado["agregado"]
    cfg = resultado["configuracao"]
    linhas = [f"# Avaliação do agente de evidências ({cfg['llm']})", "",
              f"- documentos distintos: **{ag['documentos']}** (teto {TETO_DOCUMENTOS}); duplicatas ignoradas: "
              f"{len(resultado['duplicados_ignorados'])}",
              f"- LLM: `{cfg['llm']}`, falhas injetadas: `{cfg['falhas'] or {}}`",
              "- **LLM falso**: mede o pipeline (código), não a qualidade de um modelo."
              if cfg["llm"] != "real" else "- **LLM real**: ver o modelo no `eval.json`.", "",
              "## Por documento", "",
              "| arquivo | status | ev | tent | rep | rej | cobertura | classe (origem) | prompt (chars) | ms total |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for d in docs:
        cob = d.get("cobertura") or {}
        classe = f"{','.join(d['codigos'])} ({d['classe_origem']})" if d.get("codigos") else "-"
        linhas.append(f"| {Path(d['arquivo']).name} | {d['status']} | {d.get('n_evidencias', '-')} | "
                      f"{d.get('tentativas') or '-'} | {d.get('reparos') if d.get('reparos') is not None else '-'} | "
                      f"{d.get('n_rejeitadas', '-')} | {_pct(cob.get('taxa'))} | {classe} | "
                      f"{d.get('prompt_chars') or '-'} | {(d.get('duracao_ms') or {}).get('total', '-')} |")
    c, ll, cl = ag["cobertura"], ag["llm"], ag["classe"]
    linhas += ["", "## Agregado", "", "| métrica | valor |", "|---|---|",
               f"| status | {ag['por_status']} |",
               f"| evidências por documento ok | {ag['evidencias_por_documento_ok']} |",
               f"| chamadas / tentativas de formato / reparos / respostas cortadas | {ll['chamadas']} / {ll['tentativas_formato']} / "
               f"{ll['reparos']} / {ll['respostas_cortadas']} |",
               f"| evidências rejeitadas (taxa) | {ll['evidencias_rejeitadas']} ({_pct(ll['taxa_rejeicao'])}) |",
               f"| motivos de rejeição | {ll['motivos_rejeicao']} |",
               f"| cobertura (média por doc / global) | {_pct(c['taxa_media_por_documento'])} / {_pct(c['taxa_global'])} "
               f"({c['nao_cobertas']} de {c['frases_com_valor_ou_data']} frases sem evidência) |",
               f"| documentos abaixo da meta provisória de {c['meta_provisoria']:.0%} | {c['documentos_abaixo_da_meta']} |",
               f"| frequência de `outro` | {cl['outro']} de {cl['documentos_ok']} ({_pct(cl['frequencia_outro'])}); "
               f"origem {cl['origem']} |",
               f"| duração (ms) | {ag['duracao_ms']} |",
               f"| prompt (chars; ~ tokens = chars / 3 a 4, estimativa) | {ag['prompt_chars']} |",
               f"| avisos | {ag['avisos']} |",
               f"| documentos que violam o contrato | {ag['contrato_invalido'] or 'nenhum'} |"]
    linhas += ["", "## Problemas encontrados", ""]
    linhas += [f"- {p}" for p in resultado["problemas"]] or ["- nenhum"]
    return "\n".join(linhas) + "\n"


def _gravar(caminho: Path, texto: str) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    parcial = caminho.with_suffix(caminho.suffix + ".part")
    parcial.write_text(texto, encoding="utf-8")
    parcial.replace(caminho)


def gravar(resultado: dict, saidas: dict[str, dict], destino: Path) -> list[Path]:
    destino = Path(destino)
    arquivos = []
    for nome, texto in (("eval.json", json.dumps(resultado, ensure_ascii=False, indent=2) + "\n"),
                        ("eval.md", renderizar_md(resultado)),
                        ("classes.jsonl", "".join(json.dumps(
                            {k: d.get(k) for k in ("arquivo", "protocolo", "status", "classe_origem", "codigos",
                                                   "descricao_outro")}, ensure_ascii=False) + "\n"
                            for d in resultado["documentos"]))):
        _gravar(destino / nome, texto)
        arquivos.append(destino / nome)
    for chave, saida in saidas.items():
        _gravar(destino / "saidas" / f"{chave}.json", json.dumps(saida, ensure_ascii=False, indent=2) + "\n")
    return arquivos


# ------------------------------------------------------------------------------------------------ orquestração
def avaliar(entradas: list[dict], fabrica_llm: Callable[[], object], *, rotulo_llm: str, falhas: dict | None = None,
            **extra) -> tuple[dict, dict[str, dict]]:
    """Aplica duplicatas e teto, roda cada documento e agrega. Levanta TetoExcedido (antes de rodar qualquer um)."""
    distintas, duplicadas = sem_duplicatas(entradas)
    conferir_teto(distintas)
    docs, saidas = [], {}
    for k, e in enumerate(distintas, 1):
        registro, saida = avaliar_documento(e, fabrica_llm, **extra)
        docs.append(registro)
        if saida is not None:
            saidas[f"{k:02d}_{Path(e['arquivo']).stem}"] = saida
    resultado = {"configuracao": {"llm": rotulo_llm, "falhas": falhas, "teto_documentos": TETO_DOCUMENTOS},
                 "duplicados_ignorados": duplicadas, "documentos": docs, "agregado": agregar(docs),
                 "problemas": problemas(docs)}
    return resultado, saidas


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evidencias.eval", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("arquivos", nargs="*", type=Path, help="PDFs ou diretórios com PDFs")
    ap.add_argument("--indice", type=Path, help="JSON com arquivo, protocolo, versao, data_corte e metadados")
    ap.add_argument("--data-corte-padrao", help="AAAA-MM-DD, para PDFs fora do índice")
    ap.add_argument("--saida", type=Path, default=SAIDA_PADRAO, help="diretório de saída (padrão: tmp/eval)")
    ap.add_argument("--falhas", help='JSON de falhas a injetar no LLM falso, ex.: \'{"numero_inventado": 1}\'')
    ap.add_argument("--real", action="store_true",
                    help="usa o cliente real do config (SÓ com o endpoint no ar e combinado com quem responde pelo agente)")
    ap.add_argument("--config", type=Path, default=modulo_llm.CONFIG_PADRAO, help="config do endpoint (com --real)")
    args = ap.parse_args(argv)

    try:
        entradas = montar_entradas(args.arquivos, args.indice, args.data_corte_padrao)
        if args.real:
            if args.falhas:
                raise ValueError("--falhas só vale com o LLM falso")
            config = modulo_llm.carregar_config(args.config)
            if config.modelo == "CONFIGURAR":
                raise ValueError(f"{args.config}: o modelo ainda é 'CONFIGURAR'; configure o endpoint antes de usar --real")
            fabrica, rotulo, falhas = (lambda: modulo_llm.ClienteOpenAI(config)), "real", None
        else:
            falhas = json.loads(args.falhas) if args.falhas else None
            fabrica, rotulo = (lambda: dev.LLMFalsoHeuristico(falhas=falhas)), "falso-heuristico"
        resultado, saidas = avaliar(entradas, fabrica, rotulo_llm=rotulo, falhas=falhas)
    except (ValueError, OSError) as exc:  # inclui TetoExcedido
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    gravar(resultado, saidas, args.saida)
    ag = resultado["agregado"]
    print(f"{ag['documentos']} documentos | status {ag['por_status']} | cobertura global "
          f"{_pct(ag['cobertura']['taxa_global'])} | `outro` {_pct(ag['classe']['frequencia_outro'])} | "
          f"{len(resultado['problemas'])} problema(s) | saída em {args.saida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
