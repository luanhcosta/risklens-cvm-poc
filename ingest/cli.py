"""Linha de comando: python -m ingest plan|sync|status."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from ingest.http import Http
from ingest.manifest import Manifest
from ingest.period import PeriodError, parse_bound, today
from ingest.providers import build_registry
from ingest.providers.base import Context
from ingest.runner import Result, make_plans, run_tasks, write_checksums

PROJECT_DIR = Path(__file__).resolve().parents[1]


def build_parser(sources: list[str]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ingest", description=__doc__)
    parser.add_argument("command", choices=["plan", "sync", "status"])
    parser.add_argument("--start", help="AAAA ou AAAA-MM; sobrescreve a config. Ajustado por fonte.")
    parser.add_argument("--end", help="AAAA, AAAA-MM ou today.")
    parser.add_argument("--source", action="append", choices=sources, help="Repetível. Padrão: todas.")
    parser.add_argument("--since-last", action="store_true", help="Parte da última cobertura registrada.")
    parser.add_argument("--dry-run", action="store_true", help="Só mostra o plano; não baixa dados.")
    parser.add_argument("--strict", action="store_true", help="Para na primeira fonte com falha.")
    parser.add_argument("--yes", action="store_true", help="Confirma planos acima do limite de volume.")
    parser.add_argument("--config", type=Path, default=PROJECT_DIR / "config" / "sources.yml")
    parser.add_argument("--data-dir", type=Path, default=PROJECT_DIR / "data")
    return parser


def human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def print_plan(results: list[Result]) -> int:
    """Tabela fonte x pedido x efetivo x tarefas. Devolve o volume estimado em bytes."""
    total = 0
    print(f"\n{'fonte':<34}{'pedido':<23}{'efetivo':<23}{'tarefas':>8}")
    for result in results:
        if result.plan is None:
            print(f"{result.source:<34}FALHOU: {result.detail}")
            continue
        for item in result.plan.items:
            eff = item.effective
            asked = f"{eff.requested_start:%Y-%m}..{eff.requested_end:%Y-%m}"
            got = "-" if eff.empty else f"{eff.start:%Y-%m}..{eff.end:%Y-%m}"
            print(f"{item.label:<34}{asked:<23}{got:<23}{len(item.tasks):>8}")
            for note in eff.notes:
                print(f"    aviso: {note}")
            total += sum(task.est_bytes for task in item.tasks)
        if result.plan.note:
            print(f"    nota: {result.plan.note}")
    print(f"\nVolume estimado a baixar: ~{human(total)}")
    return total


def main(argv: list[str] | None = None) -> int:
    registry = build_registry()
    args = build_parser(list(registry)).parse_args(argv)
    config = yaml.safe_load(args.config.read_text(encoding="utf-8")) or {}
    selected = args.source or list(registry)
    raw_dir = args.data_dir / "raw"

    try:
        for bound, is_end in ((args.start, False), (args.end, True)):
            if bound is not None:
                parse_bound(bound, is_end=is_end)  # valida cedo, com mensagem clara
        with Manifest(args.data_dir / "manifest.db") as manifest:
            if args.command == "status":
                return _status(manifest, selected)
            ctx = Context(raw_dir, Http(), manifest, today(), dry_run=args.dry_run or args.command == "plan")
            results = make_plans(ctx, registry, selected, config, args.start, args.end,
                                 args.since_last, args.strict)
            total = print_plan(results)
            if ctx.dry_run:
                return 1 if any(r.status == "failed" for r in results) else 0

            limit = float(config.get("defaults", {}).get("confirm_over_gb", 5)) * 1024**3
            if total > limit and not args.yes:
                print(f"\nPlano acima de {limit / 1024**3:.0f} GB. Reexecute com --yes para confirmar.")
                return 2

            print("\nExecutando...")
            run_tasks(ctx, results, args.strict)
            checksums = write_checksums(args.data_dir)
            _summary(results, checksums)
            return 1 if any(r.status == "failed" for r in results) else 0
    except PeriodError as error:
        print(f"Erro de período: {error}", file=sys.stderr)
        return 2


def _status(manifest: Manifest, selected: list[str]) -> int:
    rows = manifest._db.execute(
        "SELECT source, COUNT(*) n, SUM(size) bytes, MAX(fetched_at) last FROM files GROUP BY source"
    ).fetchall()
    print(f"{'fonte':<20}{'arquivos':>9}{'tamanho':>12}  ultima coleta")
    for row in rows:
        if row["source"] in selected:
            print(f"{row['source']:<20}{row['n']:>9}{human(row['bytes'] or 0):>12}  {row['last']}")
    return 0


def _summary(results: list[Result], checksums: Path) -> None:
    print("\nResumo:")
    for result in results:
        print(f"  {result.status.upper():<8}{result.source:<20}{result.downloads} tarefa(s) {result.detail}")
        for error in result.errors:
            print(f"      - {error}")
    print(f"Checksums: {checksums}")
