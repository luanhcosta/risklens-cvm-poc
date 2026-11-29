"""CLI do fluxo de decisão (T01 a T04).

  python -m decisao executar --dir outputs/teste-somos   # congela, avalia e consolida a saída de `python -m agents run`
  python -m decisao congelar --analise A.json --evidencias E.json [--candidatos CSAN3 ...]     # T01
  python -m decisao avaliar --decisao dec_...                                                  # T02
  python -m decisao entregar --decisao dec_... [--avaliacao eval_...]                          # T03
  python -m decisao relatorio --ano 2025 [--calibracao 2024] [--min-amostra 20] [--esperados protocolos.txt]  # T04
  python -m decisao carteira --ano 2025 [--capital 100000] [--custo 0.001] [--aluguel 0.03]                    # T05
  python -m decisao painel --dir outputs/teste-somos [--dir outputs/outro-caso] --ano 2025 [--saida painel.html]

Os registros vão para outputs/fluxo-decisao/ (append-only): validacoes/, decisoes/, avaliacoes/, entregas/,
relatorios/, simulacoes/ e entradas/.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import sys
from pathlib import Path

from . import carteira as ct
from . import painel as painel_html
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
    precos = precos or carregar(args.precos, tickers=tickers, detalhado=True)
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
    precos = precos or carregar(args.precos, tickers=set(decisao["ativos"]), detalhado=True)
    avaliacao = avaliar_e_gravar(decisao, precos, Registro(args.registro))
    print(f"Avaliação:  {avaliacao['status']} ({avaliacao['evaluation_id']})")
    for ativo in avaliacao["assets"]:
        base = ativo["base"]
        entrada = ativo.get("operable_entry") or {}
        print(f"  {ativo['ticker']}: evento desde o fechamento de {base['date']} = {base['price']} | "
              f"operável desde a abertura de {entrada.get('date')} = {entrada.get('price')}")
        for r in ativo["results"]:
            if r["status"] == "complete":
                op = r.get("operable") or {}
                operavel = (f"operável: anormal {op['abnormal_return']:+.2%} {op['direction_result']}"
                            if op.get("status") == "complete" else f"operável: {op.get('status', 'indisponível')}")
                print(f"    D+{r['horizon_days']:<3} {r['date']}  evento: ativo {r['asset_return']:+.2%} "
                      f"benchmark {r['benchmark_return']:+.2%} anormal {r['abnormal_return']:+.2%} "
                      f"{r['direction_result']}  |  {operavel}")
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
          f"final={c['final']} final operável={c.get('final_operable')}")
    pct = lambda x: f"{x:.0%}" if x is not None else "-"
    pp = lambda x: f"{x:+.2%}" if x is not None else "-"
    print(f"  {'':5} | {'EVENTO (desde o fechamento anterior)':<44} | {'OPERÁVEL (desde a abertura seguinte)':<44} "
          f"| {'PAREADO':<22}")
    print(f"  {'':5} | {'n':>4} {'acerto':>7} {'IC95':>15} {'assinado':>14} | {'n':>4} {'acerto':>7} {'IC95':>15} "
          f"{'assinado':>14} | {'n':>4} {'diferença':>16}")
    for h in r["horizons"]:
        op, par = h.get("operable"), h.get("event_vs_operable")
        ic = lambda m: f"[{pct(m['hit_rate_ci95']['low'])}, {pct(m['hit_rate_ci95']['high'])}]"
        linha = (f"  D+{h['horizon_days']:<3} | {h['sample_size']:>4} {pct(h['hit_rate']):>7} {ic(h):>15} "
                 f"{pp(h['signed_abnormal_return']['mean']):>14} | ")
        if op:
            diferenca = f"{par['difference'] * 100:+.0f} p.p." if par["difference"] is not None else "-"
            linha += (f"{op['sample_size']:>4} {pct(op['hit_rate']):>7} {ic(op):>15} "
                      f"{pp(op['signed_abnormal_return']['mean']):>14} | {par['n']:>4} {diferenca:>16}")
        print(linha)
    modelo_acerto = {(h["horizon_days"], "event"): h["hit_rate"] for h in r["horizons"]}
    modelo_acerto.update({(h["horizon_days"], "operable"): h["operable"]["hit_rate"]
                          for h in r["horizons"] if h.get("operable")})
    linhas_base = defaultdict(dict)
    for b in r["baselines"]:
        if b["status"] == "ok":
            linhas_base[(b["horizon_days"], b.get("measure", "event"))][b["baseline"]] = b["on_model_scored"]["hit_rate"]
    if linhas_base:
        print("  baselines, acerto nas mesmas observações pontuadas do modelo:")
        for (h, medida), taxas in sorted(linhas_base.items()):
            nome = "evento" if medida == "event" else "operável"
            print(f"    D+{h:<3} {nome:<9} modelo={pct(modelo_acerto.get((h, medida)))} "
                  + " ".join(f"{k}={pct(v)}" for k, v in sorted(taxas.items())))
    indisponiveis = {b["baseline"] for b in r["baselines"] if b["status"] != "ok"}
    if indisponiveis:
        print(f"  baselines indisponíveis (sem calibração): {', '.join(sorted(indisponiveis))}")
    for aviso in r["data_quality"]["warnings"]:
        print(f"  aviso: {aviso}")
    print(f"  arquivos: {registro.caminho('relatorio', r['report_id'])} (+ .csv)")


def _brl(valor: float) -> str:
    return f"R$ {valor:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def imprimir_simulacao(sim: dict, registro: Registro) -> None:
    ref = sim["referencias"]
    print(f"Carteira:   {sim['simulation_id']} | {sim['ano']} | modelo={sim['model_version']['modelo']} "
          f"| capital inicial {_brl(sim['config']['capital_inicial'])} | {ref['periodo']['inicio']} a {ref['periodo']['fim']}")
    print(f"  {'estratégia':<38} {'patrimônio final':>18} {'retorno':>9} {'vs CDI':>8} {'vs Ibov':>8} "
          f"{'drawdown':>9} {'Sharpe':>7} {'ops':>4} {'ganhos':>7} {'exposição':>9}")
    for nome, valor, retorno in (("Ibovespa (compra e mantém)", ref["ibovespa_compra_e_mantem"]["patrimonio_final"],
                                  ref["ibovespa_compra_e_mantem"]["retorno_total"]),
                                 ("CDI", ref["cdi"]["patrimonio_final"], ref["cdi"]["retorno_total"])):
        print(f"  {nome:<38} {_brl(valor):>18} {retorno:>+9.2%}")
    for linha in sim["resumo"]:
        taxa = linha["taxa_operacoes_vencedoras"]
        sharpe = linha["sharpe_sobre_cdi"]
        print(f"  {linha['estrategia']:<38} {_brl(linha['patrimonio_final']):>18} {linha['retorno_total']:>+9.2%} "
              f"{linha['excesso_sobre_cdi']:>+8.2%} {linha['excesso_sobre_ibovespa']:>+8.2%} {linha['max_drawdown']:>+9.2%} "
              f"{(f'{sharpe:.2f}' if sharpe is not None else '-'):>7} {linha['operacoes']:>4} "
              f"{(f'{taxa:.0%}' if taxa is not None else '-'):>7} {linha['exposicao_media']:>9.1%}")
    base = registro.caminho("simulacao", sim["simulation_id"])
    print(f"  arquivos: {base} (+ -operacoes.csv e -patrimonio.csv)")


def carteira(args, registro: Registro) -> list[dict]:
    config = ct.ConfigCarteira(ano=args.ano, capital_inicial=args.capital, custo_operacao=args.custo,
                               aluguel_anual=args.aluguel, seed=args.seed)
    tickers = ct.tickers_do_ano(registro, args.ano)
    if not tickers:
        print(f"nenhuma decisão congelada com data_corte em {args.ano}")
        return []
    precos = carregar(args.precos, tickers=tickers, detalhado=True)
    cdi, cdi_versao = ct.carregar_cdi(args.cdi)
    simulacoes = ct.gerar_e_gravar(registro, precos, cdi, cdi_versao, config)
    for sim in simulacoes:
        imprimir_simulacao(sim, registro)
    return simulacoes


def _painel(args, registro: Registro) -> int:
    casos_dados = None
    if args.dir:
        casos = [painel_html.caso_do_diretorio(diretorio.name, diretorio) for diretorio in args.dir]
        casos_dados = painel_html.dados_casos(casos)
    decisoes_ano = painel_html.linhas_ano(registro, args.ano) if args.ano else None
    if not (casos_dados and casos_dados["casos"]) and not decisoes_ano:
        fonte = f"ano {args.ano}" if args.ano else "os diretórios informados"
        print(f"nada para desenhar: nenhum dado encontrado para {fonte}; informe --dir e/ou --ano", file=sys.stderr)
        return 1
    saida = args.saida or (registro.raiz / "painel.html")
    caminho = painel_html.gravar(saida, painel_html.renderizar(casos=casos_dados, decisoes_ano=decisoes_ano))
    print(f"Painel:     {caminho}")
    return 0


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


def adicionar_opcoes_carteira(parser: argparse.ArgumentParser, com_seed: bool = True) -> None:
    parser.add_argument("--capital", type=float, default=100_000.0, help="patrimônio inicial em R$ (padrão: 100000)")
    parser.add_argument("--custo", type=float, default=0.001, help="custo por operação (padrão: 0.001 = 0,10%%)")
    parser.add_argument("--aluguel", type=float, default=0.03, help="aluguel anual das vendas a descoberto (0.03)")
    parser.add_argument("--cdi", type=Path, default=ct.CDI_PADRAO, help="série diária do CDI (BCB SGS 12)")
    if com_seed:
        parser.add_argument("--seed", type=int, default=42, help="semente do baseline de sorteio")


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
    cr = sub.add_parser("carteira", help="simula a carteira que segue as decisões do ano (T05)")
    cr.add_argument("--ano", type=int, required=True, help="ano de data_corte das decisões")
    adicionar_opcoes_carteira(cr)
    pn = sub.add_parser("painel", help="gera o painel HTML (caso e/ou consolidado anual) a partir de dados já gravados")
    pn.add_argument("--dir", type=Path, action="append", default=[],
                    help="diretório de `python -m agents run` (evidencias.json + analise-financeira.json); repetível")
    pn.add_argument("--ano", type=int, help="ano de data_corte para a aba de consolidado anual")
    pn.add_argument("--saida", type=Path, help="arquivo HTML de saída (padrão: <registro>/painel.html)")
    args = ap.parse_args(argv)

    if args.comando == "painel":
        return _painel(args, Registro(args.registro))

    if args.comando == "carteira":
        return 0 if carteira(args, Registro(args.registro)) else 1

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
