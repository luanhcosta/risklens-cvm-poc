"""Cadeia completa para um ano: evidências -> análise -> validação/congelamento (T01) -> avaliação (T02) ->
entrega (T03) -> relatório anual (T04) -> simulação de carteira (T05).

  python -m lote --ano 2018 --endpoint http://127.0.0.1:18081/v1 --model qwen3.5-0.8b
  python -m lote --ano 2018 --limite 20 ...                    # amostra para testar
  python -m lote --ano 2018 --categoria "Fato Relevante" --categoria "Comunicado ao Mercado" ...
  python -m lote --ano 2018 --todas-categorias ...

Rodar de novo o mesmo comando retoma de onde parou: análises já gravadas são reaproveitadas (exceto as que
terminaram em falha) e o relatório anual é regerado no fim.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests

from agents.pipeline import MANIFEST, PROJECT_DIR, SECURITIES, build_llm
from decisao.__main__ import adicionar_opcoes_carteira, carteira, imprimir_relatorio
from decisao.precos import PRECOS_PADRAO
from decisao.registro import REGISTRO_PADRAO, Registro
from evidencias import llm as llm_config

from .anual import CATEGORIA_PADRAO, ConfigLote, executar


def endpoint_responde(base_url: str) -> str | None:
    """None se o endpoint responde; senão, a mensagem do erro."""
    try:
        requests.get(f"{base_url.rstrip('/')}/models", timeout=5).raise_for_status()
        return None
    except requests.RequestException as erro:
        return str(erro)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lote", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ano", type=int, required=True, help="ano de entrega dos documentos (data de corte)")
    ap.add_argument("--categoria", action="append", help=f"categoria do IPE; repetível (padrão: {CATEGORIA_PADRAO})")
    ap.add_argument("--todas-categorias", action="store_true", help="não filtra por categoria")
    ap.add_argument("--limite", type=int, help="processa só os N primeiros documentos do ano (amostra)")
    ap.add_argument("--workers", type=int, default=1,
                    help="documentos em paralelo; use até o número de slots do llama-server (-np)")
    ap.add_argument("--reprocessar", action="store_true", help="refaz a etapa de LLM mesmo com análise gravada")
    ap.add_argument("--saida", type=Path, help="pasta dos resultados por documento (padrão: outputs/lote/<ano>)")
    ap.add_argument("--registro", type=Path, default=REGISTRO_PADRAO, help="registro append-only do fluxo de decisão")
    ap.add_argument("--manifest", type=Path, default=MANIFEST)
    ap.add_argument("--securities", type=Path, default=SECURITIES)
    ap.add_argument("--precos", type=Path, default=PRECOS_PADRAO)
    ap.add_argument("--calibracao", type=int, nargs="*", help="anos de calibração dos baselines (padrão: ano anterior)")
    ap.add_argument("--min-amostra", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--config", type=Path, default=llm_config.CONFIG_PADRAO, help="config do endpoint do LLM")
    ap.add_argument("--endpoint", help="sobrescreve llm.base_url da config")
    ap.add_argument("--model", help="sobrescreve llm.modelo da config")
    ap.add_argument("--response-format", choices=("json_schema", "json_object", "none"))
    adicionar_opcoes_carteira(ap, com_seed=False)       # --seed já existe (serve ao relatório e à carteira)
    args = ap.parse_args(argv)

    llm = build_llm(args)
    erro = endpoint_responde(llm.config.base_url)
    if erro:
        print(f"o endpoint do LLM não responde em {llm.config.base_url}: {erro}", file=sys.stderr)
        return 2

    categorias = () if args.todas_categorias else tuple(args.categoria or (CATEGORIA_PADRAO,))
    config = ConfigLote(ano=args.ano, manifesto=args.manifest, universo=args.securities, precos=args.precos,
                        saida=args.saida or PROJECT_DIR / "outputs" / "lote" / str(args.ano), registro=args.registro,
                        categorias=categorias, limite=args.limite, workers=args.workers, reprocessar=args.reprocessar,
                        anos_calibracao=tuple(args.calibracao or ()), min_amostra=args.min_amostra, seed=args.seed)
    resumo = executar(config, llm)

    print(f"\nResumo do lote {resumo['ano']}: {resumo['documentos']} documentos em {resumo['duracao_min']} min")
    for chave in ("etapa_llm", "evidencias", "analise", "validacao", "avaliacao", "entrega", "erros_validacao"):
        if resumo[chave]:
            print(f"  {chave}: {resumo[chave]}")
    if resumo["erros"]:
        print(f"  erros de execução: {len(resumo['erros'])} (detalhes em {config.saida / 'resumo.json'})")
    print()
    registro = Registro(config.registro)
    for relatorio in resumo["relatorios_completos"]:
        imprimir_relatorio(relatorio, registro)
    print()
    carteira(args, registro)
    return 0 if resumo["documentos"] and not resumo["erros"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
