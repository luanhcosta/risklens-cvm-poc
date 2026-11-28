#!/usr/bin/env python3
"""Coleta completa e reiniciável das fontes públicas estruturadas do RiskLens.

O coletor descobre os arquivos diretamente nos índices oficiais da CVM. Assim,
novos anos e competências entram no setup sem alteração manual do código.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable


PROJECT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_RAW_DIR = PROJECT_DIR / "data" / "raw"
USER_AGENT = "RiskLens-CVM/1.0 (+public-data-research; contact via repository)"


@dataclass(frozen=True)
class Artifact:
    dataset: str
    url: str
    destination: Path


@dataclass
class DownloadResult:
    dataset: str
    url: str
    path: str
    status: str
    size_bytes: int | None = None
    sha256: str | None = None
    error: str | None = None


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self.links.append(href)


CVM_INDEXES: dict[str, list[tuple[str, str, str]]] = {
    "ipe": [
        (
            "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/",
            r"ipe_cia_aberta_\d{4}\.zip",
            "cvm/ipe",
        )
    ],
    "dfp": [
        (
            "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/DADOS/",
            r"dfp_cia_aberta_\d{4}\.zip",
            "cvm/dfp",
        )
    ],
    "itr": [
        (
            "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/DADOS/",
            r"itr_cia_aberta_\d{4}\.zip",
            "cvm/itr",
        )
    ],
    "fca": [
        (
            "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/DADOS/",
            r"fca_cia_aberta_\d{4}\.zip",
            "cvm/fca",
        )
    ],
    "cda": [
        (
            "https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/HIST/",
            r"cda_fi_\d{4}\.zip",
            "cvm/cda",
        ),
        (
            "https://dados.cvm.gov.br/dados/FI/DOC/CDA/DADOS/",
            r"cda_fi_\d{6}\.zip",
            "cvm/cda",
        ),
    ],
    "inf_diario": [
        (
            "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/HIST/",
            r"inf_diario_fi_\d{4}\.zip",
            "cvm/inf_diario",
        ),
        (
            "https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS/",
            r"inf_diario_fi_\d{6}\.zip",
            "cvm/inf_diario",
        ),
    ],
}


STATIC_ARTIFACTS: dict[str, list[tuple[str, str]]] = {
    "ipe": [
        ("https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/META/meta_ipe_cia_aberta.txt", "cvm/ipe/meta/meta_ipe_cia_aberta.txt")
    ],
    "dfp": [
        ("https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/DFP/META/meta_dfp_cia_aberta_txt.zip", "cvm/dfp/meta/meta_dfp_cia_aberta_txt.zip")
    ],
    "itr": [
        ("https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/ITR/META/meta_itr_cia_aberta_txt.zip", "cvm/itr/meta/meta_itr_cia_aberta_txt.zip")
    ],
    "fca": [
        ("https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/FCA/META/fca_cia_aberta.zip", "cvm/fca/meta/fca_cia_aberta.zip")
    ],
    "cda": [
        ("https://dados.cvm.gov.br/dados/FI/DOC/CDA/META/meta_cda_fi_txt.zip", "cvm/cda/meta/meta_cda_fi_txt.zip")
    ],
    "inf_diario": [
        ("https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/META/meta_inf_diario_fi.txt", "cvm/inf_diario/meta/meta_inf_diario_fi.txt")
    ],
    "cad_cia_aberta": [
        ("https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/META/meta_cad_cia_aberta.txt", "cvm/cad_cia_aberta/meta/meta_cad_cia_aberta.txt"),
        ("https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv", "cvm/cad_cia_aberta/cad_cia_aberta.csv"),
    ],
    "cad_fundos": [
        ("https://dados.cvm.gov.br/dados/FI/CAD/META/meta_registro_fundo_classe.zip", "cvm/cad_fundos/meta/meta_registro_fundo_classe.zip"),
        ("https://dados.cvm.gov.br/dados/FI/CAD/DADOS/registro_fundo_classe.zip", "cvm/cad_fundos/registro_fundo_classe.zip"),
        ("https://dados.cvm.gov.br/dados/FI/CAD/META/meta_cad_fi.txt", "cvm/cad_fundos/meta/meta_cad_fi.txt"),
        ("https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi.csv", "cvm/cad_fundos/cad_fi.csv"),
        ("https://dados.cvm.gov.br/dados/FI/CAD/META/meta_cad_fi.zip", "cvm/cad_fundos/meta/meta_cad_fi.zip"),
        ("https://dados.cvm.gov.br/dados/FI/CAD/DADOS/cad_fi_hist.zip", "cvm/cad_fundos/cad_fi_hist.zip"),
    ],
}


# Data inicial conhecida de cada série. A coleta é dividida por ano para não
# depender do limite de janela da API SGS.
BCB_SERIES: dict[int, tuple[str, date]] = {
    1: ("usd_brl_venda", date(1984, 11, 28)),
    12: ("cdi_diario", date(1986, 3, 6)),
    432: ("selic_meta", date(1999, 3, 5)),
    433: ("ipca_mensal", date(1980, 1, 1)),
    1178: ("selic_anualizada_252", date(1999, 1, 4)),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        action="append",
        choices=[*CVM_INDEXES, "cad_cia_aberta", "cad_fundos", "bcb"],
        help="Fonte a coletar. Repita para várias; sem a opção, coleta todas.",
    )
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--retries", type=int, default=5)
    parser.add_argument("--refresh", action="store_true", help="Baixa novamente mesmo se o arquivo local já existir.")
    parser.add_argument("--dry-run", action="store_true", help="Descobre e lista os artefatos sem baixá-los.")
    parser.add_argument("--skip-checksums", action="store_true")
    return parser.parse_args()


def request(url: str, *, headers: dict[str, str] | None = None) -> urllib.request.Request:
    merged = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        merged.update(headers)
    return urllib.request.Request(url, headers=merged)


def discover_index(base_url: str, pattern: str) -> list[str]:
    with urllib.request.urlopen(request(base_url), timeout=60) as response:
        html = response.read().decode("utf-8", errors="replace")
    parser = LinkParser()
    parser.feed(html)
    regex = re.compile(pattern)
    names = sorted({Path(urllib.parse.urlparse(link).path).name for link in parser.links})
    return [urllib.parse.urljoin(base_url, name) for name in names if regex.fullmatch(name)]


def bcb_artifacts(raw_dir: Path) -> Iterable[Artifact]:
    today = date.today()
    base = "https://api.bcb.gov.br/dados/serie/bcdata.sgs"
    for series_id, (slug, first_date) in BCB_SERIES.items():
        for year in range(first_date.year, today.year + 1):
            start = first_date if year == first_date.year else date(year, 1, 1)
            end = today if year == today.year else date(year, 12, 31)
            query = urllib.parse.urlencode(
                {
                    "formato": "csv",
                    "dataInicial": start.strftime("%d/%m/%Y"),
                    "dataFinal": end.strftime("%d/%m/%Y"),
                }
            )
            yield Artifact(
                dataset="bcb",
                url=f"{base}.{series_id}/dados?{query}",
                destination=raw_dir / "bcb" / "sgs" / str(series_id) / f"{series_id}_{slug}_{year}.csv",
            )


def build_artifacts(selected: set[str], raw_dir: Path) -> list[Artifact]:
    artifacts: list[Artifact] = []
    for dataset, entries in CVM_INDEXES.items():
        if dataset not in selected:
            continue
        for index_url, pattern, relative_dir in entries:
            for url in discover_index(index_url, pattern):
                artifacts.append(Artifact(dataset, url, raw_dir / relative_dir / Path(urllib.parse.urlparse(url).path).name))
    for dataset, entries in STATIC_ARTIFACTS.items():
        if dataset not in selected:
            continue
        artifacts.extend(Artifact(dataset, url, raw_dir / relative) for url, relative in entries)
    if "bcb" in selected:
        artifacts.extend(bcb_artifacts(raw_dir))
    unique = {(item.url, item.destination): item for item in artifacts}
    return sorted(unique.values(), key=lambda item: (item.dataset, str(item.destination)))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate(path: Path, final_path: Path | None = None) -> None:
    expected = final_path or path
    if path.stat().st_size == 0:
        raise ValueError("arquivo vazio")
    if expected.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            bad = archive.testzip()
            if bad:
                raise ValueError(f"membro ZIP corrompido: {bad}")
    if expected.suffix.lower() == ".csv" and "/bcb/" in expected.as_posix():
        header = path.open("r", encoding="utf-8-sig", errors="replace").readline().strip()
        if header != '"data";"valor"':
            raise ValueError(f"resposta SGS inválida: {header[:120]}")


def download_one(artifact: Artifact, *, refresh: bool, retries: int, project_dir: Path) -> DownloadResult:
    path_label = str(artifact.destination.relative_to(project_dir)) if artifact.destination.is_relative_to(project_dir) else str(artifact.destination)
    if artifact.destination.is_file() and artifact.destination.stat().st_size > 0 and not refresh:
        try:
            validate(artifact.destination)
            return DownloadResult(artifact.dataset, artifact.url, path_label, "existing", artifact.destination.stat().st_size)
        except (OSError, ValueError, zipfile.BadZipFile):
            pass

    artifact.destination.parent.mkdir(parents=True, exist_ok=True)
    partial = artifact.destination.with_suffix(artifact.destination.suffix + ".part")
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            offset = partial.stat().st_size if partial.exists() else 0
            headers = {"Range": f"bytes={offset}-"} if offset else None
            with urllib.request.urlopen(request(artifact.url, headers=headers), timeout=120) as response:
                append = offset > 0 and getattr(response, "status", None) == 206
                mode = "ab" if append else "wb"
                with partial.open(mode) as output:
                    shutil.copyfileobj(response, output, length=1024 * 1024)
            validate(partial, artifact.destination)
            os.replace(partial, artifact.destination)
            return DownloadResult(artifact.dataset, artifact.url, path_label, "downloaded", artifact.destination.stat().st_size)
        except (ValueError, zipfile.BadZipFile) as exc:
            last_error = exc
            partial.unlink(missing_ok=True)
            if attempt < retries:
                time.sleep(min(2**attempt, 30))
        except (OSError, urllib.error.URLError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(min(2**attempt, 30))
    return DownloadResult(artifact.dataset, artifact.url, path_label, "failed", error=str(last_error))


def write_checksums(raw_dir: Path, destination: Path) -> None:
    lines: list[str] = []
    for path in sorted(raw_dir.rglob("*")):
        if not path.is_file() or path.name.endswith(".part"):
            continue
        if "documents" in path.parts or path.name.startswith("documents_manifest.sqlite"):
            # O corpus IPE já possui SHA-256 por documento no manifesto SQLite.
            continue
        relative = path.relative_to(PROJECT_DIR) if path.is_relative_to(PROJECT_DIR) else path
        lines.append(f"{sha256_file(path)}  {relative}")
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    selected = set(args.dataset or [*CVM_INDEXES, "cad_cia_aberta", "cad_fundos", "bcb"])
    if args.workers < 1 or args.workers > 16:
        raise SystemExit("--workers deve estar entre 1 e 16")
    artifacts = build_artifacts(selected, args.raw_dir)
    print(f"Artefatos descobertos: {len(artifacts)}")
    for dataset in sorted(selected):
        count = sum(item.dataset == dataset for item in artifacts)
        print(f"  {dataset}: {count}")
    if args.dry_run:
        for item in artifacts:
            print(f"{item.dataset}\t{item.url}\t{item.destination}")
        return 0

    results: list[DownloadResult] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        future_map = {
            executor.submit(
                download_one,
                item,
                refresh=args.refresh,
                retries=args.retries,
                project_dir=PROJECT_DIR,
            ): item
            for item in artifacts
        }
        for future in concurrent.futures.as_completed(future_map):
            result = future.result()
            results.append(result)
            print(f"{result.status.upper():10} {result.path}")
            if result.error:
                print(f"  {result.error}", file=sys.stderr)

    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "selected_datasets": sorted(selected),
        "artifact_count": len(results),
        "status_counts": {
            status: sum(item.status == status for item in results)
            for status in ("downloaded", "existing", "failed")
        },
        "artifacts": [asdict(item) for item in sorted(results, key=lambda item: item.path)],
    }
    manifest_path = PROJECT_DIR / "data" / "DOWNLOAD_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not args.skip_checksums:
        write_checksums(args.raw_dir, PROJECT_DIR / "data" / "SHA256SUMS")
    failed = manifest["status_counts"]["failed"]
    print(f"Manifesto: {manifest_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
