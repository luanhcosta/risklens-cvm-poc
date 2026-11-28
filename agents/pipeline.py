"""CLI dos agentes de evidências e análise financeira."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import subprocess
from pathlib import Path

from agents.evidence import EvidenceAgent
from agents.financial import FinancialAnalysisAgent
from agents.llm import OpenAICompatibleClient


PROJECT_DIR = Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m agents", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    run = subparsers.add_parser("run", help="Executa evidências e análise financeira.")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, help="JSON com documento, texto, data_corte e ativos_candidatos.")
    source.add_argument("--document", type=Path, help="PDF já baixado e registrado no manifesto IPE.")
    run.add_argument("--ticker", action="append", default=[], help="Ticker afetado; repetível e opcional para --document.")
    run.add_argument("--data-corte", help="Sobrescreve a data de corte do manifesto para --document (AAAA-MM-DD).")
    run.add_argument(
        "--manifest",
        type=Path,
        default=PROJECT_DIR / "data" / "raw" / "cvm" / "ipe" / "documents_manifest.sqlite",
        help="Manifesto SQLite dos documentos IPE.",
    )
    run.add_argument(
        "--securities",
        type=Path,
        default=PROJECT_DIR / "data" / "raw" / "yahoo" / "active_securities.csv",
        help="Universo usado para relacionar CNPJ e ticker.",
    )
    run.add_argument("--output-dir", type=Path, default=PROJECT_DIR / "outputs" / "agents-demo")
    run.add_argument("--endpoint", default="http://127.0.0.1:18080/v1")
    run.add_argument("--model", default="qwen3.5-0.8b")
    run.add_argument("--taxonomy", type=Path, default=PROJECT_DIR / "agents" / "contracts" / "taxonomia_evento.json")
    return parser


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_cnpj(value: str | None) -> str:
    return "".join(character for character in (value or "") if character.isdigit())


def securities_for_company(path: Path, cnpj: str, event_date: str) -> tuple[list[str], str | None]:
    if not path.is_file() or not cnpj:
        return [], None
    tickers: list[str] = []
    company_name = None
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if normalize_cnpj(row.get("cnpj")) != normalize_cnpj(cnpj):
                continue
            company_name = company_name or row.get("company_name") or None
            first_date = row.get("first_date") or ""
            last_date = row.get("last_date") or ""
            if first_date and event_date and event_date < first_date:
                continue
            if last_date and event_date and event_date > last_date:
                continue
            ticker = (row.get("ticker_b3") or "").strip().upper()
            if ticker and ticker not in tickers:
                tickers.append(ticker)
    return tickers, company_name


def extract_pdf_text(path: Path) -> str:
    if path.suffix.lower() != ".pdf":
        raise ValueError(f"formato ainda não suportado: {path.suffix or 'sem extensão'}; use um PDF")
    try:
        result = subprocess.run(
            ["pdftotext", "-layout", str(path), "-"],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("pdftotext não está instalado na máquina") from exc
    if not result.stdout.strip():
        raise ValueError("o PDF não contém texto extraível; OCR ainda não está habilitado")
    return result.stdout


def build_document_request(
    document_path: Path,
    manifest_path: Path,
    securities_path: Path,
    explicit_tickers: list[str] | None = None,
    data_corte: str | None = None,
    project_dir: Path = PROJECT_DIR,
) -> dict:
    project_dir = project_dir.resolve()
    document_path = document_path if document_path.is_absolute() else project_dir / document_path
    document_path = document_path.resolve()
    if not document_path.is_file():
        raise FileNotFoundError(f"documento não encontrado: {document_path}")
    try:
        local_path = document_path.relative_to(project_dir).as_posix()
    except ValueError as exc:
        raise ValueError(f"o documento precisa estar dentro do repositório: {project_dir}") from exc
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifesto não encontrado: {manifest_path}")

    connection = sqlite3.connect(f"file:{manifest_path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            """
            SELECT protocol, version, delivery_date, reference_date, cvm_code,
                   company_cnpj, category, document_type, subject, sha256
            FROM documents WHERE local_path = ? AND status = 'downloaded'
            """,
            (local_path,),
        ).fetchone()
    finally:
        connection.close()
    if row is None:
        raise ValueError(f"documento não consta como downloaded no manifesto: {local_path}")

    actual_sha256 = file_sha256(document_path)
    if row["sha256"] and actual_sha256 != row["sha256"]:
        raise ValueError(f"SHA-256 do arquivo diverge do manifesto: {local_path}")
    event_date = data_corte or row["delivery_date"] or row["reference_date"]
    if not event_date:
        raise ValueError("data de corte ausente; informe --data-corte AAAA-MM-DD")

    inferred_tickers, company_name = securities_for_company(
        securities_path,
        row["company_cnpj"],
        event_date,
    )
    tickers = [ticker.strip().upper() for ticker in (explicit_tickers or []) if ticker.strip()]
    if not tickers:
        tickers = inferred_tickers
    tickers = list(dict.fromkeys(tickers))
    version = int(row["version"]) if str(row["version"] or "").isdigit() else row["version"]

    return {
        "data_corte": event_date,
        "documento": {
            "protocolo": row["protocol"],
            "versao": version,
            "sha256": actual_sha256,
            "companhia": {
                "nome": company_name,
                "codigo_cvm": row["cvm_code"],
                "cnpj": row["company_cnpj"],
            },
            "categoria": row["category"],
            "tipo": row["document_type"],
            "assunto_declarado": row["subject"],
            "data_entrega": row["delivery_date"],
            "arquivo_origem": local_path,
        },
        "ativos_candidatos": [
            {"ticker": ticker, "vigente_em": event_date}
            for ticker in tickers
        ],
        "texto": extract_pdf_text(document_path),
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "run":
        return 2
    if args.input:
        if args.ticker or args.data_corte:
            raise ValueError("--ticker e --data-corte só podem ser usados com --document")
        request = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        request = build_document_request(
            args.document,
            args.manifest,
            args.securities,
            explicit_tickers=args.ticker,
            data_corte=args.data_corte,
        )
        write_json(args.output_dir / "input.json", request)
        print(f"Documento:  {request['documento']['arquivo_origem']}")
        print(f"Protocolo:  {request['documento']['protocolo']}")
        print(f"Ativos:     {', '.join(row['ticker'] for row in request['ativos_candidatos']) or 'não identificados'}")
    document = request["documento"]
    document.setdefault("sha256", hashlib.sha256(request["texto"].encode("utf-8")).hexdigest())

    llm = OpenAICompatibleClient(base_url=args.endpoint, model=args.model)
    evidence = EvidenceAgent(llm, args.taxonomy).run(request)
    analysis = FinancialAnalysisAgent(llm, args.taxonomy).run(evidence, request.get("ativos_candidatos", []))

    evidence_path = args.output_dir / "evidencias.json"
    analysis_path = args.output_dir / "analise-financeira.json"
    write_json(evidence_path, evidence)
    write_json(analysis_path, analysis)
    print(f"Evidências: {evidence_path}")
    print(f"Análise:    {analysis_path}")
    print(f"Status:     evidências={evidence['status']} análise={analysis['status']}")
    print(f"Decisão:    direção={analysis['direcao']} confiança={analysis['confianca']}")
    return 0 if analysis["status"] == "ok" else 1
