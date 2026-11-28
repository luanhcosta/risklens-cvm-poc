"""CLI: python -m evidencias --protocolo P --versao 1 --data-corte AAAA-MM-DD [--config config/evidencias.yml]

Precisa do endpoint do LLM no ar (config/evidencias.yml). Para testar sem endpoint, use LLMFalso nos testes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import llm, pipeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m evidencias", description=__doc__)
    ap.add_argument("--protocolo", required=True)
    ap.add_argument("--versao", type=int, default=1)
    ap.add_argument("--data-corte", required=True, help="AAAA-MM-DD (obrigatório)")
    ap.add_argument("--config", type=Path, default=llm.CONFIG_PADRAO, help="config do endpoint do LLM")
    ap.add_argument("--arquivo-local", type=Path, help="PDF local (dispensa o caminho do manifesto)")
    ap.add_argument("--metadados", type=Path, help="JSON com categoria/assunto/data_entrega/codigo_cvm/nome")
    ap.add_argument("--manifesto", type=Path, help="manifesto SQLite do corpus (padrão: o do repo)")
    ap.add_argument("--saida", type=Path, help="arquivo de saída (padrão: stdout)")
    ap.add_argument("--diagnostico", type=Path, help="grava o diagnóstico (cobertura, rejeições) neste JSON")
    args = ap.parse_args(argv)

    cliente = llm.ClienteOpenAI(llm.carregar_config(args.config))
    extra = {"manifesto": args.manifesto} if args.manifesto else {}
    metadados = json.loads(args.metadados.read_text(encoding="utf-8")) if args.metadados else None
    log: dict = {}
    saida = pipeline.gerar_evidencias(args.protocolo, args.versao, args.data_corte, llm=cliente,
                                      arquivo_local=args.arquivo_local, metadados=metadados, diagnostico=log, **extra)
    texto = json.dumps(saida, ensure_ascii=False, indent=2) + "\n"
    if args.saida:
        parcial = args.saida.with_suffix(args.saida.suffix + ".part")
        parcial.write_text(texto, encoding="utf-8")
        parcial.replace(args.saida)
    else:
        sys.stdout.write(texto)
    if args.diagnostico:
        args.diagnostico.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if saida["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
