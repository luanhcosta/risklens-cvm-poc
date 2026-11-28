"""CLI: python -m analise --entrada evidencias.json [--ativos CSAN3 CSAN4] [--saida saida.json]

Sem LLM configurado ainda (ver analise-financeira.md, seção 9): usa o analisador heurístico
(`analise/heuristica.py`), mesma régua de teste usada pelos testes do pacote.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import contrato, pipeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m analise", description=__doc__)
    ap.add_argument("--entrada", type=Path, required=True, help="JSON de saída do agente de evidências")
    ap.add_argument("--ativos", nargs="*", default=[], help="tickers vigentes do emissor (ativos_candidatos)")
    ap.add_argument("--saida", type=Path, help="arquivo de saída (padrão: stdout)")
    args = ap.parse_args(argv)

    evidencias_saida = json.loads(args.entrada.read_text(encoding="utf-8"))
    saida = pipeline.gerar_analise(evidencias_saida, ativos_candidatos=args.ativos)

    erros = contrato.validar(saida, evidencias_saida)
    if erros:
        sys.stderr.write("saída viola o contrato:\n" + "\n".join(f"- {e}" for e in erros) + "\n")
        return 1

    texto = json.dumps(saida, ensure_ascii=False, indent=2) + "\n"
    if args.saida:
        args.saida.write_text(texto, encoding="utf-8")
    else:
        sys.stdout.write(texto)
    return 0 if saida["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
