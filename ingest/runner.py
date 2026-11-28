"""Orquestra plano e execução das fontes."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from ingest.period import PeriodError
from ingest.providers.base import Context, SourcePlan


@dataclass
class Result:
    source: str
    status: str  # ok | skipped | failed
    detail: str = ""
    plan: SourcePlan | None = None
    downloads: int = 0
    errors: list[str] = field(default_factory=list)


def make_plans(ctx: Context, registry: dict, selected: list[str], cfg: dict, cli_start: str | None,
               cli_end: str | None, since_last: bool, strict: bool) -> list[Result]:
    results: list[Result] = []
    defaults = cfg.get("defaults", {})
    for name in selected:
        source_cfg = (cfg.get("sources") or {}).get(name) or {}
        try:
            plan = registry[name].plan(ctx, source_cfg, defaults, cli_start, cli_end, since_last)
        except PeriodError:
            raise  # erro do usuário: aborta tudo, com mensagem clara
        except Exception as error:
            results.append(Result(name, "failed", f"{type(error).__name__}: {error}"))
            if strict:
                break
            continue
        results.append(Result(name, "ok", plan.note, plan))
    return results


def run_tasks(ctx: Context, results: list[Result], strict: bool) -> None:
    for result in results:
        if result.status != "ok" or result.plan is None:
            continue
        for task in result.plan.tasks:
            try:
                task.run(ctx)
                result.downloads += 1
                print(f"  ok   {task.label}", flush=True)
            except Exception as error:
                message = f"{task.label}: {type(error).__name__}: {error}"
                result.errors.append(message)
                print(f"  ERRO {message}", flush=True)
        if not result.errors and result.plan.finalize:
            try:
                result.plan.finalize(ctx)
            except Exception as error:
                result.errors.append(f"finalização: {error}")
        if result.errors:
            result.status = "failed"
            result.detail = f"{len(result.errors)} erro(s)"
            if strict:
                return


def write_checksums(data_dir: Path) -> Path:
    """Regenera data/SHA256SUMS com o mesmo formato do script legado."""
    raw = data_dir / "raw"
    lines = []
    for path in sorted(p for p in raw.rglob("*") if p.is_file() and p.suffix != ".part"):
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        lines.append(f"{digest.hexdigest()}  data/raw/{path.relative_to(raw).as_posix()}")
    target = data_dir / "SHA256SUMS"
    target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return target
