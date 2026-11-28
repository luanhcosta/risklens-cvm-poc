#!/usr/bin/env python3
"""Baixa o conteúdo integral referenciado nos metadados históricos do IPE.

O estado é persistido em SQLite para permitir retomada, auditoria de falhas e
execuções incrementais quando novos protocolos forem publicados.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import io
import mimetypes
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from ingest.universe import active_cnpjs, normalize_cnpj  # noqa: E402
DEFAULT_IPE_DIR = PROJECT_DIR / "data" / "raw" / "cvm" / "ipe"
USER_AGENT = "RiskLens-CVM/1.0 (+public-data-research; contact via repository)"


@dataclass(frozen=True)
class PendingDocument:
    url: str
    protocol: str
    version: str
    delivery_date: str


@dataclass
class DocumentResult:
    url: str
    status: str
    path: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    content_type: str | None = None
    error: str | None = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ipe-dir", type=Path, default=DEFAULT_IPE_DIR)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--max-documents", type=int, help="Somente para teste controlado; omitido significa todos.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--active-only", action="store_true",
        help="Só companhias com papel ativo (data/raw/yahoo/active_securities.csv, gerado pelo sync de preços).")
    parser.add_argument(
        "--exclude-category", action="append", default=[], metavar="CATEGORIA",
        help="Ignora documentos desta Categoria do IPE (texto exato). Repetível.")
    return parser.parse_args()


def connect(database: Path) -> sqlite3.Connection:
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            url TEXT PRIMARY KEY,
            protocol TEXT,
            version TEXT,
            delivery_date TEXT,
            reference_date TEXT,
            cvm_code TEXT,
            company_cnpj TEXT,
            category TEXT,
            document_type TEXT,
            subject TEXT,
            source_archive TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            local_path TEXT,
            content_type TEXT,
            size_bytes INTEGER,
            sha256 TEXT,
            error TEXT,
            updated_at_utc TEXT
        )
        """
    )
    connection.execute("CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status)")
    return connection


def discover_documents(connection: sqlite3.Connection, ipe_dir: Path) -> int:
    discovered = 0
    archives = sorted(ipe_dir.glob("ipe_cia_aberta_*.zip"))
    if not archives:
        raise FileNotFoundError(f"Nenhum ZIP IPE encontrado em {ipe_dir}")
    statement = """
        INSERT INTO documents (
            url, protocol, version, delivery_date, reference_date, cvm_code,
            company_cnpj, category, document_type, subject, source_archive
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(url) DO UPDATE SET
            protocol=excluded.protocol,
            version=excluded.version,
            delivery_date=excluded.delivery_date,
            reference_date=excluded.reference_date,
            cvm_code=excluded.cvm_code,
            company_cnpj=excluded.company_cnpj,
            category=excluded.category,
            document_type=excluded.document_type,
            subject=excluded.subject,
            source_archive=excluded.source_archive
    """
    for archive_path in archives:
        with zipfile.ZipFile(archive_path) as archive:
            csv_members = [name for name in archive.namelist() if name.lower().endswith(".csv")]
            if not csv_members:
                continue
            for member in csv_members:
                with archive.open(member) as raw:
                    text = io.TextIOWrapper(raw, encoding="cp1252", errors="replace", newline="")
                    for row in csv.DictReader(text, delimiter=";"):
                        url = (row.get("Link_Download") or "").strip()
                        if not url.startswith(("https://", "http://")):
                            continue
                        connection.execute(
                            statement,
                            (
                                url,
                                (row.get("Protocolo_Entrega") or "").strip(),
                                (row.get("Versao") or "").strip(),
                                (row.get("Data_Entrega") or "").strip(),
                                (row.get("Data_Referencia") or "").strip(),
                                (row.get("Codigo_CVM") or "").strip(),
                                (row.get("CNPJ_Companhia") or "").strip(),
                                (row.get("Categoria") or "").strip(),
                                (row.get("Tipo") or "").strip(),
                                (row.get("Assunto") or "").strip(),
                                archive_path.name,
                            ),
                        )
                        discovered += 1
        connection.commit()
        print(f"INDEXADO {archive_path.name}")
    return discovered


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")
    return cleaned[:120] or "document"


def extension_from_headers(content_type: str, disposition: str, url: str) -> str:
    filename_match = re.search(r"filename\*?=(?:UTF-8''|\")?([^\";]+)", disposition, re.IGNORECASE)
    candidates = []
    if filename_match:
        candidates.append(urllib.parse.unquote(filename_match.group(1).strip('"')))
    candidates.append(Path(urllib.parse.urlparse(url).path).name)
    for candidate in candidates:
        suffix = Path(candidate).suffix.lower()
        if 1 < len(suffix) <= 8:
            return suffix
    content_type = content_type.split(";", 1)[0].strip().lower()
    explicit = {
        "application/pdf": ".pdf",
        "application/zip": ".zip",
        "application/msword": ".doc",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
        "application/vnd.ms-excel": ".xls",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
        "text/html": ".html",
        "text/plain": ".txt",
        "application/xml": ".xml",
        "text/xml": ".xml",
    }
    return explicit.get(content_type) or mimetypes.guess_extension(content_type) or ".bin"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_document(document: PendingDocument, output_dir: Path, retries: int) -> DocumentResult:
    year_match = re.match(r"(\d{4})", document.delivery_date)
    year = year_match.group(1) if year_match else "unknown"
    url_hash = hashlib.sha256(document.url.encode("utf-8")).hexdigest()
    stem = f"{safe_name(document.protocol)}_v{safe_name(document.version)}_{url_hash[:12]}"
    shard_dir = output_dir / year / url_hash[:2]
    shard_dir.mkdir(parents=True, exist_ok=True)
    partial = shard_dir / f"{stem}.part"
    last_error: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            offset = partial.stat().st_size if partial.exists() else 0
            headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            request = urllib.request.Request(document.url, headers=headers)
            with urllib.request.urlopen(request, timeout=180) as response:
                append = offset > 0 and getattr(response, "status", None) == 206
                content_type = response.headers.get("Content-Type", "application/octet-stream")
                disposition = response.headers.get("Content-Disposition", "")
                extension = extension_from_headers(content_type, disposition, document.url)
                destination = shard_dir / f"{stem}{extension}"
                with partial.open("ab" if append else "wb") as output:
                    shutil.copyfileobj(response, output, length=1024 * 1024)
            if partial.stat().st_size == 0:
                raise ValueError("documento vazio")
            os.replace(partial, destination)
            return DocumentResult(
                url=document.url,
                status="downloaded",
                path=str(destination.relative_to(PROJECT_DIR)),
                size_bytes=destination.stat().st_size,
                sha256=sha256_file(destination),
                content_type=content_type,
            )
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(min(2**attempt, 30))
    return DocumentResult(document.url, "failed", error=str(last_error))


def pending_documents(connection: sqlite3.Connection, refresh: bool, limit: int | None,
                      cnpjs: set[str] | None = None,
                      exclude_categories: frozenset[str] = frozenset()) -> list[PendingDocument]:
    """Pendentes em ordem de entrega. `cnpjs` (só dígitos) restringe às companhias informadas."""
    where = "1 = 1" if refresh else "status != 'downloaded'"
    query = (f"SELECT url, protocol, version, delivery_date, company_cnpj, category "
             f"FROM documents WHERE {where} ORDER BY delivery_date, url")
    out: list[PendingDocument] = []
    for url, protocol, version, delivery_date, cnpj, category in connection.execute(query):
        if cnpjs is not None and normalize_cnpj(cnpj) not in cnpjs:
            continue
        if (category or "") in exclude_categories:
            continue
        out.append(PendingDocument(url, protocol, version, delivery_date))
        if limit is not None and len(out) >= limit:
            break
    return out


def persist_result(connection: sqlite3.Connection, result: DocumentResult) -> None:
    connection.execute(
        """
        UPDATE documents SET
            status=?, local_path=?, content_type=?, size_bytes=?, sha256=?,
            error=?, updated_at_utc=?
        WHERE url=?
        """,
        (
            result.status,
            result.path,
            result.content_type,
            result.size_bytes,
            result.sha256,
            result.error,
            datetime.now(timezone.utc).isoformat(),
            result.url,
        ),
    )
    connection.commit()


def main() -> int:
    args = parse_args()
    if args.workers < 1 or args.workers > 16:
        raise SystemExit("--workers deve estar entre 1 e 16")
    database = args.ipe_dir / "documents_manifest.sqlite"
    connection = connect(database)
    rows_seen = discover_documents(connection, args.ipe_dir)
    total_unique = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    cnpjs = active_cnpjs(PROJECT_DIR / "data" / "raw") if args.active_only else None
    pending = pending_documents(connection, args.refresh, args.max_documents, cnpjs,
                                frozenset(args.exclude_category))
    print(f"Linhas IPE lidas: {rows_seen:,}")
    print(f"Documentos únicos: {total_unique:,}")
    if cnpjs is not None:
        print(f"Filtro: {len(cnpjs)} companhias com papel ativo")
    if args.exclude_category:
        print(f"Categorias excluídas: {', '.join(args.exclude_category)}")
    print(f"Documentos nesta execução: {len(pending):,}")
    if args.dry_run:
        for item in pending:
            print(f"{item.delivery_date}\t{item.protocol}\t{item.url}")
        return 0

    output_dir = args.ipe_dir / "documents"
    failures = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(download_document, item, output_dir, args.retries): item
            for item in pending
        }
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            persist_result(connection, result)
            print(f"{result.status.upper():10} {result.path or result.url}")
            failures += result.status == "failed"
    connection.close()
    print(f"Manifesto SQLite: {database}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
