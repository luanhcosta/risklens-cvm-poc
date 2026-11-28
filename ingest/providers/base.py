"""Tipos comuns e a decisão "este arquivo precisa ser baixado?"."""

from __future__ import annotations

import os
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from ingest.http import Http
from ingest.manifest import Manifest
from ingest.period import Effective, parse_bound


@dataclass
class Context:
    raw_dir: Path
    http: Http
    manifest: Manifest
    now: date
    dry_run: bool = False


@dataclass
class Task:
    label: str
    run: Callable[[Context], None]
    reason: str = ""
    est_bytes: int = 0


@dataclass
class Item:
    """Uma linha da tabela de plano: período pedido x efetivo de uma parte da fonte."""

    label: str
    effective: Effective
    tasks: list[Task] = field(default_factory=list)


@dataclass
class SourcePlan:
    source: str
    items: list[Item] = field(default_factory=list)
    note: str = ""
    # Executado depois que todas as tarefas da fonte terminaram sem erro.
    finalize: Callable[[Context], None] | None = None

    @property
    def tasks(self) -> list[Task]:
        return [task for item in self.items for task in item.tasks]


def since_last_start(ctx: Context, key: str, fallback: date, lookback: Callable[[date], date]) -> date:
    """Início para `--since-last`: último dia coberto, recuado pela janela mutável."""
    covered_to = ctx.manifest.meta_get(key)
    if not covered_to:
        return fallback
    return lookback(date.fromisoformat(covered_to))


def resolve_start(cfg: dict, cli_start: str | None, default_start: object, now: date) -> date:
    """Precedência: linha de comando > config da fonte > padrão global."""
    chosen = cli_start if cli_start is not None else cfg.get("start", default_start)
    return parse_bound(chosen, is_end=False, now=now)


def resolve_end(cfg: dict, cli_end: str | None, default_end: object, now: date) -> date:
    chosen = cli_end if cli_end is not None else cfg.get("end", default_end)
    return parse_bound(chosen, is_end=True, now=now)


def sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_part(part: Path, final_name: str) -> None:
    if part.stat().st_size == 0:
        raise ValueError(f"Arquivo vazio: {final_name}")
    if final_name.endswith(".zip"):
        with zipfile.ZipFile(part) as archive:
            bad = archive.testzip()
        if bad:
            raise ValueError(f"ZIP corrompido ({bad}): {final_name}")


def _archive_previous(ctx: Context, rel: str, dest: Path, previous: dict | None) -> None:
    """Move a versão anterior de um snapshot para raw/_versions/ antes de substituí-la."""
    fetched = (previous or {}).get("fetched_at") or datetime.now(timezone.utc).isoformat()
    stamp = fetched[:10].replace("-", "")
    target = ctx.raw_dir / "_versions" / Path(rel).parent / f"{dest.stem}.{stamp}{dest.suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(dest, target)


def plan_file(
    ctx: Context,
    *,
    source: str,
    url: str,
    rel: str,
    partition: str = "",
    listing_sig: str | None = None,
    size_hint: int = 0,
    versioned: bool = False,
    adopt_if_closed: bool = False,
) -> Task | None:
    """Devolve a tarefa de download, ou None se o arquivo local já está atualizado.

    - Com `listing_sig` (índice da CVM): compara data|tamanho, sem HEAD.
    - Sem ele (snapshots): compara ETag / Last-Modified por HEAD.
    - `adopt_if_closed`: arquivo antigo já existente, mas ausente do manifest
      (baixado pelo script legado), é registrado sem novo download.
    """
    dest = ctx.raw_dir / rel
    row = ctx.manifest.get(rel)
    exists = dest.exists() and dest.stat().st_size > 0

    reason = "novo"
    if exists and row and row.get("status") == "ok":
        if listing_sig is not None:
            if row.get("listing_sig") == listing_sig:
                return None
            reason = "alterado na origem"
        else:
            head = ctx.http.head(url)
            if head.status_code == 200:
                etag = head.headers.get("ETag")
                modified = head.headers.get("Last-Modified")
                if etag and etag == row.get("etag"):
                    return None
                if not etag and modified and modified == row.get("last_modified"):
                    return None
            reason = "alterado na origem"
    elif exists and adopt_if_closed and listing_sig is not None:
        def adopt(inner: Context) -> None:
            inner.manifest.record(
                rel, source=source, partition=partition, url=url, listing_sig=listing_sig,
                size=dest.stat().st_size, sha256=sha256_file(dest), status="ok",
            )

        return Task(f"adotar existente {rel}", adopt, "arquivo legado fora do manifest", 0)

    def run(inner: Context) -> None:
        part = Path(str(dest) + ".part")
        info = inner.http.download(url, part)
        try:
            _validate_part(part, dest.name)
        except Exception:
            part.unlink(missing_ok=True)
            raise
        if versioned and dest.exists():
            _archive_previous(inner, rel, dest, inner.manifest.get(rel))
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(part, dest)
        inner.manifest.record(
            rel, source=source, partition=partition, url=url, listing_sig=listing_sig,
            etag=info["etag"], last_modified=info["last_modified"],
            size=info["size"], sha256=info["sha256"], status="ok",
        )

    return Task(f"baixar {rel}", run, reason, size_hint)
