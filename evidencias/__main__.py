"""CLI: python -m evidencias --protocolo P --versao 1 --data-corte AAAA-MM-DD --baseline [--arquivo-local PDF]

No B2 só o baseline sem LLM está disponível (o rotulador com LLM entra no B3).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import pipeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evidencias", description=__doc__)
    ap.add_argument("--protocolo", required=True)
    ap.add_argument("--versao", type=int, default=1)
    ap.add_argument("--data-corte", required=True, help="AAAA-MM-DD (obrigatório)")
    ap.add_argument("--baseline", action="store_true", help="rotulador sem LLM (único disponível por ora)")
    ap.add_argument("--arquivo-local", type=Path, help="PDF local (dispensa o caminho do manifesto)")
    ap.add_argument("--metadados", type=Path, help="JSON com categoria/assunto/data_entrega/codigo_cvm/nome")
    ap.add_argument("--manifesto", type=Path, help="manifesto SQLite do corpus (padrão: o do repo)")
    ap.add_argument("--saida", type=Path, help="arquivo de saída (padrão: stdout)")
    args = ap.parse_args(argv)
    if not args.baseline:
        ap.error("o rotulador com LLM ainda não existe; use --baseline")

    extra = {}
    if args.manifesto:
        extra["manifesto"] = args.manifesto
    metadados = json.loads(args.metadados.read_text(encoding="utf-8")) if args.metadados else None
    saida = pipeline.gerar_baseline(args.protocolo, args.versao, args.data_corte,
                                    arquivo_local=args.arquivo_local, metadados=metadados, **extra)
    texto = json.dumps(saida, ensure_ascii=False, indent=2) + "\n"
    if args.saida:
        parcial = args.saida.with_suffix(args.saida.suffix + ".part")
        parcial.write_text(texto, encoding="utf-8")
        parcial.replace(args.saida)
    else:
        sys.stdout.write(texto)
    return 0 if saida["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
