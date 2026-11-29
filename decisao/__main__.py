"""CLI do fluxo de decisão (T01 a T04).

  python -m decisao executar --dir outputs/teste-somos   # congela, avalia e consolida a saída de `python -m agents run`
  python -m decisao congelar --analise A.json --evidencias E.json [--candidatos CSAN3 ...]     # T01
  python -m decisao avaliar --decisao dec_...                                                  # T02
  python -m decisao entregar --decisao dec_... [--avaliacao eval_...]                          # T03
  python -m decisao relatorio --ano 2025 [--calibracao 2024] [--min-amostra 20] [--esperados protocolos.txt]  # T04

Os registros vão para outputs/fluxo-decisao/ (append-only): validacoes/, decisoes/, avaliacoes/, entregas/,
relatorios/ e entradas/.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .avaliador import avaliar_e_gravar
from .entrega import EntregaIncompleta, entregar
from .precos import PRECOS_PADRAO, carregar
from .registro import REGISTRO_PADRAO, Registro
from .relatorio import ConfigRelatorio, gerar_e_gravar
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


def _entregar(decision_id: str, args, evaluation_id: str | None = None) -> dict:
    final = entregar(Registro(args.registro), decision_id, evaluation_id)
    print(f"Entrega:    {final['status']} ({final['record_id']})")
    return final


def imprimir_relatorio(r: dict, registro: Registro) -> None:
    f, c, v = r["funnel"], r["coverage"], r["model_version"]
    print(f"Relatório:  {r['report_id']} ({r['status']}) | modelo={v['modelo']} prompt={str(v['prompt_hash'])[:12]} "
          f"preços={str(v['price_data_version'])[:12]}")
    print(f"  funil: saídas={f['inference_outputs']} válidas={f['valid_analyses']} inválidas={f['invalid_analyses']} "
          f"não acionáveis={f['not_actionable']} congeladas={f['frozen_decisions']} "
          f"direcionais={f['directional_decisions']} abstenções={f['abstentions']}"
          + (f" ausentes={f['missing_outputs']}" if f["missing_outputs"] is not None else ""))
    print(f"  cobertura: congelamento={c['freezing']} direcional={c['directional']} preços={c['prices']} "
          f"final={c['final']}")
    for h in r["horizons"]:
        ci = h["hit_rate_ci95"]
        print(f"  D+{h['horizon_days']:<3} pontuadas={h['sample_size']:<4} acerto={h['hit_rate']} "
              f"IC95=[{ci['low']}, {ci['high']}] anormal médio={h['abnormal_return']['mean']} "
              f"assinado médio={h['signed_abnormal_return']['mean']}")
    for b in r["baselines"]:
        if b["status"] == "ok":
            print(f"  baseline {b['baseline']:<18} D+{b['horizon_days']:<3} todas={b['on_all_complete']['hit_rate']} "
                  f"(n={b['on_all_complete']['sample_size']})")
    indisponiveis = {b["baseline"] for b in r["baselines"] if b["status"] != "ok"}
    if indisponiveis:
        print(f"  baselines indisponíveis (sem calibração): {', '.join(sorted(indisponiveis))}")
    for aviso in r["data_quality"]["warnings"]:
        print(f"  aviso: {aviso}")
    print(f"  arquivos: {registro.caminho('relatorio', r['report_id'])} (+ .csv)")


def _relatorio(args) -> int:
    esperados = ()
    if args.esperados:
        esperados = tuple(linha.strip() for linha in args.esperados.read_text(encoding="utf-8").splitlines() if linha.strip())
    config = ConfigRelatorio(ano=args.ano, min_sample_size=args.min_amostra, seed=args.seed,
                             anos_calibracao=tuple(args.calibracao or ()), esperados=esperados)
    registro = Registro(args.registro)
    relatorios = gerar_e_gravar(registro, config)
    if not relatorios:
        print(f"nenhuma saída de inferência com data_corte em {args.ano}")
        return 1
    for r in relatorios:
        imprimir_relatorio(r, registro)
    return 0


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
    en = sub.add_parser("entregar", help="consolida a entrega final auditável (T03)")
    en.add_argument("--decisao", required=True, help="decision_id")
    en.add_argument("--avaliacao", help="evaluation_id (padrão: a mais recente)")
    rl = sub.add_parser("relatorio", help="avaliação anual agregada do modelo (T04)")
    rl.add_argument("--ano", type=int, required=True, help="ano de data_corte avaliado")
    rl.add_argument("--calibracao", type=int, nargs="*", help="anos de calibração dos baselines (padrão: ano anterior)")
    rl.add_argument("--min-amostra", type=int, default=20)
    rl.add_argument("--seed", type=int, default=42)
    rl.add_argument("--esperados", type=Path, help="arquivo com um protocolo esperado por linha")
    args = ap.parse_args(argv)

    if args.comando == "relatorio":
        return _relatorio(args)
    if args.comando == "entregar":
        try:
            _entregar(args.decisao, args, args.avaliacao)
        except EntregaIncompleta as erro:
            print(f"entrega incompleta: {erro}", file=sys.stderr)
            return 1
        return 0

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
    _entregar(decisao["decision_id"], args, avaliacao["evaluation_id"])
    return 0 if avaliacao["status"] in ("complete", "partial", "pending") else 1


if __name__ == "__main__":
    raise SystemExit(main())
