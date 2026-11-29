"""CLI do fluxo de decisão (T01 + T02).

  python -m decisao executar --dir outputs/teste-somos         # congela e avalia a saída de `python -m agents run`
  python -m decisao congelar --analise A.json --evidencias E.json [--candidatos CSAN3 ...]
  python -m decisao avaliar --decisao dec_...

Os registros vão para outputs/fluxo-decisao/ (append-only): validacoes/, decisoes/ e avaliacoes/.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .avaliador import avaliar_e_gravar
from .precos import PRECOS_PADRAO, carregar
from .registro import REGISTRO_PADRAO, Registro
from .validador import UNIVERSO_PADRAO, carregar_universo, congelar


def _ler(caminho: Path) -> dict:
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


def _congelar(analise: dict, evidencias: dict, candidatos: list[str] | None, args, precos=None):
    tickers = {a["ticker"] for a in analise.get("ativos_afetados") or []}
    precos = precos or carregar(args.precos, tickers=tickers)
    relatorio, decisao = congelar(analise, evidencias, Registro(args.registro), universo=carregar_universo(args.universo),
                                  calendario=precos.calendario, candidatos=candidatos)
    print(f"Validação:  {relatorio['status']} ({relatorio['report_id']})")
    for erro in relatorio["erros"]:
        print(f"  erro  {erro['codigo']}: {erro['detalhe']}")
    for aviso in relatorio["avisos"]:
        print(f"  aviso {aviso['codigo']}: {aviso['detalhe']}")
    if decisao:
        d = decisao["decision"]
        print(f"Decisão:    {decisao['decision_id']} v{decisao['decision_version']} | {', '.join(decisao['ativos'])} | "
              f"direção={d['direcao']} severidade={d['severidade']} confiança={d['confianca']} | horizonte "
              f"{d['horizonte_sugerido_dias_corridos']} dias corridos ≈ {d['horizonte_sugerido_pregoes']} pregões "
              f"→ primário {d['horizonte_primario_dias']} pregões")
    return relatorio, decisao, precos


def _avaliar(decisao: dict, args, precos=None) -> dict:
    precos = precos or carregar(args.precos, tickers=set(decisao["ativos"]))
    avaliacao = avaliar_e_gravar(decisao, precos, Registro(args.registro))
    print(f"Avaliação:  {avaliacao['status']} ({avaliacao['evaluation_id']})")
    for ativo in avaliacao["assets"]:
        base = ativo["base"]
        print(f"  {ativo['ticker']}: base {base['date']} = {base['price']}")
        for r in ativo["results"]:
            if r["status"] == "complete":
                print(f"    D+{r['horizon_days']:<3} {r['date']}  ativo {r['asset_return']:+.2%}  "
                      f"benchmark {r['benchmark_return']:+.2%}  anormal {r['abnormal_return']:+.2%}  {r['direction_result']}")
            else:
                print(f"    D+{r['horizon_days']:<3} {r['date'] or '-':10}  {r['status']}")
    for aviso in avaliacao["data_quality"]["warnings"]:
        print(f"  aviso: {aviso}")
    return avaliacao


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m decisao", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--registro", type=Path, default=REGISTRO_PADRAO, help="pasta dos registros append-only")
    ap.add_argument("--precos", type=Path, default=PRECOS_PADRAO, help="CSV longo de preços (Adj Close)")
    ap.add_argument("--universo", type=Path, default=UNIVERSO_PADRAO, help="universo de ativos com vigência")
    sub = ap.add_subparsers(dest="comando", required=True)
    ex = sub.add_parser("executar", help="congela e avalia a saída de `python -m agents run`")
    ex.add_argument("--dir", type=Path, required=True)
    cg = sub.add_parser("congelar", help="valida a análise e congela a decisão (T01)")
    cg.add_argument("--analise", type=Path, required=True)
    cg.add_argument("--evidencias", type=Path, required=True)
    cg.add_argument("--candidatos", nargs="*", help="ativos_candidatos usados na análise")
    av = sub.add_parser("avaliar", help="avalia uma decisão congelada com os preços posteriores (T02)")
    av.add_argument("--decisao", required=True, help="decision_id ou caminho do JSON da decisão")
    args = ap.parse_args(argv)

    if args.comando == "avaliar":
        caminho = Path(args.decisao)
        decisao = _ler(caminho) if caminho.is_file() else Registro(args.registro).ler("decisao", args.decisao)
        if decisao is None:
            print(f"decisão não encontrada: {args.decisao}", file=sys.stderr)
            return 1
        avaliacao = _avaliar(decisao, args)
        return 0 if avaliacao["status"] in ("complete", "partial", "pending") else 1

    if args.comando == "congelar":
        _, decisao, _ = _congelar(_ler(args.analise), _ler(args.evidencias), args.candidatos, args)
        return 0 if decisao else 1

    entrada = args.dir / "input.json"
    candidatos = [a["ticker"] for a in _ler(entrada)["ativos_candidatos"]] if entrada.is_file() else None
    relatorio, decisao, precos = _congelar(_ler(args.dir / "analise-financeira.json"),
                                           _ler(args.dir / "evidencias.json"), candidatos, args)
    if decisao is None:
        return 0 if relatorio["status"] == "not_actionable" else 1
    avaliacao = _avaliar(decisao, args, precos)
    return 0 if avaliacao["status"] in ("complete", "partial", "pending") else 1


if __name__ == "__main__":
    raise SystemExit(main())
