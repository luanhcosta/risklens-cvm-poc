"""CLI da cadeia de agentes: documento IPE -> agente de evidências (contrato v2.1) -> agente de análise financeira.

O agente de evidências é o pacote `evidencias/` (contrato em poc/contratos/evidencias.md). A análise segue o
contrato e as regras de `analise/` (analise-financeira.md), com a interpretação feita por LLM
(`agents/financial.py`). Este módulo só orquestra: resolve documento, data de corte e ativos candidatos, chama
as duas etapas com o mesmo endpoint OpenAI-compatible, valida a saída da análise e grava os JSONs auditáveis.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import sqlite3
from pathlib import Path

from decisao import painel as painel_html
from evidencias import llm as llm_config
from evidencias.pipeline import gerar_evidencias

from agents.financial import analisar_evidencias


PROJECT_DIR = Path(__file__).resolve().parents[1]
MANIFEST = PROJECT_DIR / "data" / "raw" / "cvm" / "ipe" / "documents_manifest.sqlite"
SECURITIES = PROJECT_DIR / "data" / "raw" / "yahoo" / "active_securities.csv"
UNCONFIGURED_MODEL = "CONFIGURAR"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m agents", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="Executa evidências e análise financeira.")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--document", type=Path, help="PDF já baixado e registrado no manifesto IPE.")
    source.add_argument("--protocolo", help="Protocolo IPE já baixado (use com --versao).")
    source.add_argument("--evidencias", type=Path, help="Saída pronta do agente de evidências (v2.1); roda só a análise.")
    run.add_argument("--versao", type=int, default=1, help="Versão do protocolo IPE (padrão: 1).")
    run.add_argument("--ticker", action="append", default=[], help="Ticker afetado; repetível. Obrigatório com --evidencias.")
    run.add_argument("--data-corte", help="Sobrescreve a data de corte do manifesto (AAAA-MM-DD).")
    run.add_argument("--manifest", type=Path, default=MANIFEST, help="Manifesto SQLite dos documentos IPE.")
    run.add_argument("--securities", type=Path, default=SECURITIES, help="Universo usado para relacionar CNPJ e ticker.")
    run.add_argument("--output-dir", type=Path, default=PROJECT_DIR / "outputs" / "agents-demo")
    run.add_argument("--config", type=Path, default=llm_config.CONFIG_PADRAO, help="Config do endpoint do LLM.")
    run.add_argument("--endpoint", help="Sobrescreve llm.base_url da config.")
    run.add_argument("--model", help="Sobrescreve llm.modelo da config.")
    run.add_argument("--response-format", choices=("json_schema", "json_object", "none"), help="Sobrescreve llm.response_format.")
    return parser


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalize_cnpj(value: str | None) -> str:
    return "".join(character for character in (value or "") if character.isdigit())


def securities_for_company(path: Path, cnpj: str, event_date: str) -> list[str]:
    """Tickers do emissor vigentes na data do evento, segundo o universo de papéis ativos."""
    if not path.is_file() or not cnpj:
        return []
    tickers: list[str] = []
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if normalize_cnpj(row.get("cnpj")) != normalize_cnpj(cnpj):
                continue
            first_date = row.get("first_date") or ""
            last_date = row.get("last_date") or ""
            if first_date and event_date and event_date < first_date:
                continue
            if last_date and event_date and event_date > last_date:
                continue
            ticker = (row.get("ticker_b3") or "").strip().upper()
            if ticker and ticker not in tickers:
                tickers.append(ticker)
    return tickers


def manifest_row(manifest_path: Path, *, local_path: str | None = None, protocol: str | None = None, version: int | None = None) -> sqlite3.Row:
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifesto não encontrado: {manifest_path}")
    connection = sqlite3.connect(f"file:{manifest_path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    columns = "protocol, version, delivery_date, reference_date, company_cnpj, local_path"
    try:
        if local_path is not None:
            row = connection.execute(
                f"SELECT {columns} FROM documents WHERE local_path = ? AND status = 'downloaded'", (local_path,)
            ).fetchone()
            missing = f"documento não consta como downloaded no manifesto: {local_path}"
        else:
            row = connection.execute(
                f"SELECT {columns} FROM documents WHERE protocol = ? AND version = ? AND status = 'downloaded'",
                (protocol, str(version)),
            ).fetchone()
            missing = f"protocolo {protocol} v{version} não consta como downloaded no manifesto"
    finally:
        connection.close()
    if row is None:
        raise ValueError(missing)
    return row


def resolve_document(
    *,
    manifest_path: Path,
    securities_path: Path,
    document_path: Path | None = None,
    protocol: str | None = None,
    version: int = 1,
    explicit_tickers: list[str] | None = None,
    data_corte: str | None = None,
    project_dir: Path = PROJECT_DIR,
) -> dict:
    """Protocolo, versão, data de corte e ativos candidatos de um documento já baixado.

    A integridade do arquivo (PDF, sha256 do manifesto) é conferida pelo agente de evidências.
    """
    if document_path is not None:
        project_dir = project_dir.resolve()
        document_path = document_path if document_path.is_absolute() else project_dir / document_path
        try:
            local_path = document_path.resolve().relative_to(project_dir).as_posix()
        except ValueError as exc:
            raise ValueError(f"o documento precisa estar dentro do repositório: {project_dir}") from exc
        row = manifest_row(manifest_path, local_path=local_path)
    else:
        row = manifest_row(manifest_path, protocol=protocol, version=version)

    event_date = data_corte or row["delivery_date"] or row["reference_date"]
    if not event_date:
        raise ValueError("data de corte ausente; informe --data-corte AAAA-MM-DD")
    tickers = [ticker.strip().upper() for ticker in (explicit_tickers or []) if ticker.strip()]
    tickers = list(dict.fromkeys(tickers or securities_for_company(securities_path, row["company_cnpj"], event_date)))
    return {
        "protocolo": row["protocol"],
        "versao": int(row["version"]),
        "data_corte": event_date,
        "arquivo": row["local_path"],
        "ativos_candidatos": [{"ticker": ticker, "vigente_em": event_date} for ticker in tickers],
    }


def build_llm(args: argparse.Namespace) -> llm_config.ClienteOpenAI:
    config = llm_config.carregar_config(args.config)
    overrides = {
        "base_url": args.endpoint,
        "modelo": args.model,
        "response_format": args.response_format,
    }
    config = dataclasses.replace(config, **{key: value for key, value in overrides.items() if value})
    if config.modelo == UNCONFIGURED_MODEL:
        raise ValueError(f"modelo não configurado em {args.config}: informe --model e --endpoint")
    return llm_config.ClienteOpenAI(config)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "run":
        return 2
    llm = build_llm(args)

    if args.evidencias:
        if not args.ticker:
            raise ValueError("--evidencias exige ao menos um --ticker")
        evidence = json.loads(args.evidencias.read_text(encoding="utf-8"))
        tickers = list(dict.fromkeys(ticker.strip().upper() for ticker in args.ticker if ticker.strip()))
    else:
        request = resolve_document(
            manifest_path=args.manifest,
            securities_path=args.securities,
            document_path=args.document,
            protocol=args.protocolo,
            version=args.versao,
            explicit_tickers=args.ticker,
            data_corte=args.data_corte,
        )
        write_json(args.output_dir / "input.json", request)
        print(f"Documento:  {request['arquivo']}")
        print(f"Protocolo:  {request['protocolo']} v{request['versao']} (corte {request['data_corte']})")
        print(f"Ativos:     {', '.join(row['ticker'] for row in request['ativos_candidatos']) or 'não identificados'}")
        diagnostic: dict = {}
        evidence = gerar_evidencias(
            request["protocolo"],
            request["versao"],
            request["data_corte"],
            llm=llm,
            manifesto=args.manifest,
            diagnostico=diagnostic,
        )
        write_json(args.output_dir / "evidencias-diagnostico.json", diagnostic)
        tickers = [row["ticker"] for row in request["ativos_candidatos"]]

    analysis, contract_errors = analisar_evidencias(evidence, tickers, llm)

    evidence_path = args.output_dir / "evidencias.json"
    analysis_path = args.output_dir / "analise-financeira.json"
    write_json(evidence_path, evidence)
    write_json(analysis_path, analysis)
    print(f"Evidências: {evidence_path}")
    print(f"Análise:    {analysis_path}")
    print(f"Status:     evidências={evidence.get('status')} análise={analysis['status']}")
    print(f"Decisão:    direção={analysis['direcao']} severidade={analysis['severidade_sugerida']} "
          f"confiança={analysis['confianca']} horizonte={analysis['horizonte_dias_sugerido']}d")

    documento_ref = analysis.get("documento_ref") or {}
    nome_caso = f"{documento_ref.get('protocolo') or args.output_dir.name} v{documento_ref.get('versao') or '?'}"
    painel_path = painel_html.gravar(
        args.output_dir / "painel.html",
        painel_html.renderizar(casos=painel_html.dados_casos([(nome_caso, evidence, analysis)])),
    )
    print(f"Painel:     {painel_path}")

    if contract_errors:
        print("Contrato:   a análise viola analise_financeira.schema.json:")
        for error in contract_errors:
            print(f"  - {error}")
        return 1
    return 0 if analysis["status"] == "ok" else 1
