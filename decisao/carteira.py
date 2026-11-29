"""T05: simulação de carteira que segue as decisões congeladas de um ano (docs/fluxo-decisao/T05).

Pergunta: se alguém confiasse nas previsões e operasse cada uma, quanto a carteira valeria no fim do ano? É uma
simulação de pesquisa sobre o valor econômico das previsões, não recomendação de investimento.

Regras (todas configuráveis em `ConfigCarteira`):
- começa com R$ 100.000 em caixa, que rende CDI;
- `positivo` compra; `negativo` vende a descoberto (só na versão compra e venda); `misto`/`indeterminado` não opera;
- entra na abertura do primeiro pregão depois de `data_corte` (o IPE não informa a hora: não se usa o fechamento
  anterior, que a T02 usa para medir o evento, mas que não seria operável);
- sai no fechamento do pregão do horizonte principal congelado (D+h) ou no último pregão do ano, o que vier antes;
- fatia em % do patrimônio no momento da entrada: igual para todos (6%) ou pela confiança (10/6/3%);
  exposição bruta limitada a 100% do patrimônio; compra limitada ao caixa; quantidade fracionária, porque os preços
  ajustados (proventos, desdobramentos e grupamentos) não são os preços negociados na época;
- mesmo evento com vários tickers: uma posição, no mais líquido nos 20 pregões até `data_corte`;
- novo sinal na mesma direção de uma posição aberta renova o prazo; na direção oposta, encerra e inverte;
- custo de 0,10% por operação e aluguel de 3% a.a. nas vendas a descoberto.

Preços: Adj Close (marcação e saída) e abertura ajustada (entrada), ambos na mesma escala, com proventos
incorporados. Determinístico: não usa LLM, GPU nem rede.
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import random
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import PORTFOLIO_SCHEMA_VERSION
from .precos import BasePrecos, n_esimo_pregao_apos, pregao_anterior
from .registro import Registro, sha256_json

SIMULATOR_VERSION = "1.0"
RAIZ = Path(__file__).resolve().parents[1]
CDI_PADRAO = RAIZ / "data" / "raw" / "bcb" / "sgs" / "12_cdi_diario.csv"
DIAS_UTEIS_ANO = 252
MINIMO_POR_OPERACAO = 1.0      # R$: abaixo disso a ordem não é enviada


@dataclass(frozen=True)
class ConfigCarteira:
    ano: int
    capital_inicial: float = 100_000.0
    custo_operacao: float = 0.001
    aluguel_anual: float = 0.03
    peso_igual: float = 0.06
    pesos_confianca: tuple[tuple[str, float], ...] = (("alta", 0.10), ("media", 0.06), ("baixa", 0.03))
    exposicao_maxima: float = 1.0
    janela_liquidez: int = 20
    seed: int = 42

    def peso(self, dimensionamento: str, confianca: str | None) -> float:
        if dimensionamento == "igual":
            return self.peso_igual
        return dict(self.pesos_confianca).get(confianca or "", 0.0)


# estratégia = (fonte do sinal, modo, dimensionamento)
ESTRATEGIAS = {
    "modelo_compra_peso_igual": ("modelo", "long_only", "igual"),
    "modelo_compra_peso_confianca": ("modelo", "long_only", "confianca"),
    "modelo_compra_venda_peso_igual": ("modelo", "long_short", "igual"),
    "modelo_compra_venda_peso_confianca": ("modelo", "long_short", "confianca"),
    "baseline_comprar_todo_evento": ("sempre_positivo", "long_only", "igual"),
    "baseline_sorteio": ("sorteio", "long_short", "igual"),
}


# ------------------------------------------------------------------------------------------------------ dados
def carregar_cdi(caminho: Path = CDI_PADRAO) -> tuple[dict[str, float], str]:
    """({data ISO: taxa diária em fração}, sha256). Fonte: BCB SGS 12 (% a.d., `dd/mm/aaaa;valor`)."""
    conteudo = Path(caminho).read_bytes()
    taxas = {}
    for linha in csv.DictReader(io.StringIO(conteudo.decode("utf-8")), delimiter=";"):
        dia, mes, ano = linha["data"].split("/")
        taxas[f"{ano}-{mes}-{dia}"] = float(linha["valor"].replace(",", ".")) / 100
    return taxas, hashlib.sha256(conteudo).hexdigest()


@dataclass
class Sinal:
    decision_id: str
    protocolo: str | None
    data_corte: str
    direcao: str
    confianca: str | None
    ativos: list[str]
    horizonte: int


@dataclass
class Posicao:
    ticker: str
    lado: int                    # +1 comprado, -1 vendido
    quantidade: float            # fracionária: preços ajustados não são os negociados na época
    preco_entrada: float
    data_entrada: str
    data_saida: str
    sinal: Sinal
    peso: float
    custos: float = 0.0
    aluguel: float = 0.0
    renovacoes: int = 0
    cortada_no_fim_do_ano: bool = False


def _sinais(decisoes: list[dict], fonte: str, seed: int) -> list[Sinal]:
    sinais = []
    for d in decisoes:
        direcao = d["decision"]["direcao"]
        if fonte == "sempre_positivo":
            direcao = "positivo"
        elif fonte == "sorteio":
            direcao = "positivo" if random.Random(f"{seed}|{d['decision_id']}").random() < 0.5 else "negativo"
        sinais.append(Sinal(d["decision_id"], d["documento_ref"].get("protocolo"), d["data_corte"], direcao,
                            d["decision"].get("confianca"), list(d["ativos"]), d["decision"]["horizonte_primario_dias"]))
    return sorted(sinais, key=lambda s: (s.data_corte, s.protocolo or "", s.decision_id))


def _mais_liquido(precos: BasePrecos, ativos: list[str], data_corte: str, janela: int) -> str | None:
    """Ticker com maior volume financeiro médio nos `janela` pregões até `data_corte` (só o que já era conhecido)."""
    candidatos = []
    for ticker in ativos:
        volumes = precos.volumes.get(ticker, {})
        datas = [d for d in sorted(volumes) if d <= data_corte][-janela:]
        candidatos.append((statistics.fmean(volumes[d] for d in datas) if datas else 0.0, ticker))
    candidatos.sort(key=lambda par: (-par[0], par[1]))
    return candidatos[0][1] if candidatos else None


# ------------------------------------------------------------------------------------------------- simulação
def simular(decisoes: list[dict], precos: BasePrecos, cdi: dict[str, float], config: ConfigCarteira,
            estrategia: str) -> dict:
    fonte, modo, dimensionamento = ESTRATEGIAS[estrategia]
    ano = str(config.ano)
    pregoes = [d for d in precos.calendario if d[:4] == ano]
    if not pregoes:
        raise ValueError(f"calendário de pregões sem datas em {ano}")
    ultimo_pregao = pregoes[-1]
    custo, aluguel_diario = config.custo_operacao, config.aluguel_anual / DIAS_UTEIS_ANO

    entradas = defaultdict(list)
    ignorados: Counter = Counter()
    for sinal in _sinais(decisoes, fonte, config.seed):
        if sinal.direcao not in ("positivo", "negativo"):
            ignorados["abstencao"] += 1
            continue
        if sinal.direcao == "negativo" and modo == "long_only":
            ignorados["negativo_em_carteira_so_compra"] += 1
            continue
        if config.peso(dimensionamento, sinal.confianca) <= 0:
            ignorados["peso_zero"] += 1
            continue
        dia_entrada = n_esimo_pregao_apos(precos.calendario, sinal.data_corte, 1)
        if dia_entrada is None or dia_entrada[:4] != ano:
            ignorados["entrada_fora_do_ano"] += 1
            continue
        entradas[dia_entrada].append(sinal)

    caixa, posicoes, ultimo = config.capital_inicial, {}, {}
    operacoes, serie, avisos, patrimonios = [], [], Counter(), [config.capital_inicial]
    executados = renovados = 0

    def marca(ticker: str, dia: str) -> float | None:
        preco = precos.preco(ticker, dia)
        if preco is not None:
            ultimo[ticker] = preco
        return ultimo.get(ticker)

    def patrimonio() -> float:
        return caixa + sum(p.quantidade * (ultimo[p.ticker] if p.lado > 0 else p.preco_entrada - ultimo[p.ticker])
                           for p in posicoes.values())

    def exposicao() -> float:
        return sum(p.quantidade * ultimo[p.ticker] for p in posicoes.values())

    def encerrar(posicao: Posicao, dia: str, preco: float, motivo: str) -> None:
        nonlocal caixa
        tarifa = posicao.quantidade * preco * custo
        if posicao.lado > 0:
            caixa += posicao.quantidade * preco - tarifa
            bruto = posicao.quantidade * (preco - posicao.preco_entrada)
        else:
            bruto = posicao.quantidade * (posicao.preco_entrada - preco)
            caixa += bruto - tarifa
        posicao.custos += tarifa
        resultado = bruto - posicao.custos - posicao.aluguel
        valor_entrada = posicao.quantidade * posicao.preco_entrada
        operacoes.append({
            "decision_id": posicao.sinal.decision_id, "protocolo": posicao.sinal.protocolo,
            "data_corte": posicao.sinal.data_corte, "ticker": posicao.ticker,
            "direcao": "compra" if posicao.lado > 0 else "venda_descoberto", "confianca": posicao.sinal.confianca,
            "peso": posicao.peso, "quantidade": round(posicao.quantidade, 6),
            "valor_entrada": round(posicao.quantidade * posicao.preco_entrada, 2),
            "entrada": {"data": posicao.data_entrada, "preco": round(posicao.preco_entrada, 6)},
            "saida": {"data": dia, "preco": round(preco, 6), "motivo": motivo},
            "renovacoes": posicao.renovacoes, "custos": round(posicao.custos, 2), "aluguel": round(posicao.aluguel, 2),
            "resultado": round(resultado, 2),
            "retorno": round(resultado / valor_entrada, 6) if valor_entrada else None,
        })
        del posicoes[posicao.ticker]

    dia_base = pregao_anterior(precos.calendario, pregoes[0])
    serie.append({"data": dia_base, "patrimonio": round(caixa, 2), "exposicao": 0.0, "posicoes": 0})
    for dia in pregoes:
        # 1. entradas na abertura, dimensionadas pelo patrimônio marcado no fechamento anterior
        for sinal in entradas.get(dia, []):
            ticker = _mais_liquido(precos, sinal.ativos, sinal.data_corte, config.janela_liquidez)
            abertura = precos.abertura(ticker, dia) if ticker else None
            if abertura is None:
                ignorados["sem_preco_de_abertura"] += 1
                continue
            lado = 1 if sinal.direcao == "positivo" else -1
            original = n_esimo_pregao_apos(precos.calendario, sinal.data_corte, sinal.horizonte)
            cortada = original is None or original > ultimo_pregao
            saida = ultimo_pregao if cortada else original
            aberta = posicoes.get(ticker)
            if aberta and aberta.lado == lado:
                if saida > aberta.data_saida or cortada:
                    aberta.data_saida, aberta.cortada_no_fim_do_ano = saida, cortada
                aberta.renovacoes += 1
                renovados += 1
                continue
            if aberta:
                encerrar(aberta, dia, abertura, "inversao")
            peso = config.peso(dimensionamento, sinal.confianca)
            nav = patrimonio()
            alocacao = min(peso * nav, max(0.0, config.exposicao_maxima * nav - exposicao()))
            if lado > 0:
                alocacao = min(alocacao, caixa / (1 + custo))
            quantidade = alocacao / abertura if alocacao >= MINIMO_POR_OPERACAO else 0.0
            if quantidade <= 0:
                ignorados["sem_capital_ou_limite_de_exposicao"] += 1
                continue
            tarifa = quantidade * abertura * custo
            caixa -= (quantidade * abertura if lado > 0 else 0) + tarifa
            posicoes[ticker] = Posicao(ticker, lado, quantidade, abertura, dia, saida, sinal, peso, custos=tarifa,
                                       cortada_no_fim_do_ano=cortada)
            ultimo.setdefault(ticker, abertura)
            executados += 1
        # 2. marcação no fechamento do dia (o último preço conhecido, se o ativo não negociou)
        for ticker in list(posicoes):
            marca(ticker, dia)
        # 3. aluguel das vendas a descoberto
        for p in posicoes.values():
            if p.lado < 0:
                taxa = p.quantidade * ultimo[p.ticker] * aluguel_diario
                p.aluguel += taxa
                caixa -= taxa
        # 4. saídas no fechamento
        for p in [p for p in posicoes.values() if p.data_saida <= dia]:
            preco = precos.preco(p.ticker, dia)
            if preco is None:
                avisos[f"{p.ticker} sem fechamento em {dia}: saída pelo último preço"] += 1
                preco = ultimo[p.ticker]
            encerrar(p, dia, preco, "fim_do_ano" if p.cortada_no_fim_do_ano else "horizonte")
        # 5. caixa rende CDI
        taxa_cdi = cdi.get(dia)
        if taxa_cdi is None:
            avisos["pregão sem taxa CDI (caixa não rendeu no dia)"] += 1
        else:
            caixa *= 1 + taxa_cdi
        nav = patrimonio()
        patrimonios.append(nav)
        serie.append({"data": dia, "patrimonio": round(nav, 2), "exposicao": round(exposicao() / nav, 6) if nav else 0.0,
                      "posicoes": len(posicoes)})

    return {
        "estrategia": estrategia, "fonte_sinal": fonte, "modo": modo, "dimensionamento": dimensionamento,
        "metricas": _metricas(serie, patrimonios, operacoes, cdi, config.capital_inicial),
        "sinais": {"decisoes": len(decisoes), "executados": executados, "renovados": renovados,
                   "ignorados": dict(sorted(ignorados.items()))},
        "operacoes": operacoes,
        "patrimonio_diario": serie,
        "avisos": [f"{texto} ({n}x)" if n > 1 else texto for texto, n in sorted(avisos.items())],
    }


def _metricas(serie: list[dict], valores: list[float], operacoes: list[dict], cdi: dict[str, float],
              capital: float) -> dict:
    """`valores`: patrimônio diário sem arredondamento (o de `serie` é arredondado a centavos para exibição)."""
    retornos = [valores[i] / valores[i - 1] - 1 for i in range(1, len(valores))]
    excessos = [r - cdi.get(serie[i + 1]["data"], 0.0) for i, r in enumerate(retornos)]
    pico, queda = valores[0], 0.0
    for v in valores:
        pico = max(pico, v)
        queda = min(queda, v / pico - 1)
    vol = statistics.stdev(retornos) * math.sqrt(DIAS_UTEIS_ANO) if len(retornos) > 1 else None
    desvio_excesso = statistics.stdev(excessos) if len(excessos) > 1 else 0.0
    # carteira que só rendeu CDI não tem excesso a medir: o Sharpe fica indefinido, não 0 nem ruído numérico
    sharpe = (statistics.fmean(excessos) / desvio_excesso * math.sqrt(DIAS_UTEIS_ANO)) if desvio_excesso > 1e-9 else None
    vencedoras = [o for o in operacoes if o["resultado"] > 0]
    por_contribuicao = sorted(operacoes, key=lambda o: o["resultado"])
    resumo_op = lambda o: {k: o[k] for k in ("ticker", "data_corte", "direcao", "resultado", "retorno")}
    return {
        "patrimonio_inicial": round(capital, 2),
        "patrimonio_final": round(valores[-1], 2),
        "retorno_total": round(valores[-1] / capital - 1, 6),
        "volatilidade_anual": round(vol, 6) if vol is not None else None,
        "sharpe_sobre_cdi": round(sharpe, 4) if sharpe is not None else None,
        "max_drawdown": round(queda, 6),
        "exposicao_media": round(statistics.fmean(p["exposicao"] for p in serie[1:]), 6) if len(serie) > 1 else 0.0,
        "dias_com_posicao": sum(1 for p in serie[1:] if p["posicoes"]),
        "operacoes": len(operacoes),
        "operacoes_vencedoras": len(vencedoras),
        "taxa_operacoes_vencedoras": round(len(vencedoras) / len(operacoes), 6) if operacoes else None,
        "resultado_operacoes": round(sum(o["resultado"] for o in operacoes), 2),
        "custos_totais": round(sum(o["custos"] + o["aluguel"] for o in operacoes), 2),
        "maiores_ganhos": [resumo_op(o) for o in reversed(por_contribuicao[-3:]) if o["resultado"] > 0],
        "maiores_perdas": [resumo_op(o) for o in por_contribuicao[:3] if o["resultado"] < 0],
    }


def referencias(precos: BasePrecos, cdi: dict[str, float], config: ConfigCarteira) -> dict:
    """Ibovespa comprado e mantido e CDI, do fechamento anterior ao primeiro pregão até o último pregão do ano."""
    pregoes = [d for d in precos.calendario if d[:4] == str(config.ano)]
    base = pregao_anterior(precos.calendario, pregoes[0])
    ibov = precos.preco(precos.benchmark, pregoes[-1]) / precos.preco(precos.benchmark, base) - 1
    fator_cdi = math.prod(1 + cdi.get(d, 0.0) for d in pregoes)
    return {
        "periodo": {"inicio": base, "fim": pregoes[-1], "pregoes": len(pregoes)},
        "ibovespa_compra_e_mantem": {"retorno_total": round(ibov, 6),
                                     "patrimonio_final": round(config.capital_inicial * (1 + ibov), 2)},
        "cdi": {"retorno_total": round(fator_cdi - 1, 6),
                "patrimonio_final": round(config.capital_inicial * fator_cdi, 2)},
    }


# ------------------------------------------------------------------------------------------------- relatório
def _decisoes_do_ano(registro: Registro, ano: int) -> dict[tuple, list[dict]]:
    """Decisões congeladas com data_corte no ano, a versão mais recente por documento, agrupadas por modelo e
    prompt (versões diferentes nunca se misturam numa mesma carteira)."""
    vigentes: dict[tuple, dict] = {}
    for d in registro.listar("decisao"):
        if d["data_corte"][:4] != str(ano):
            continue
        prov = d["provenance"]
        chave = (prov.get("modelo"), prov.get("prompt_hash"), d["decision_key"]["protocolo"],
                 d["decision_key"]["versao"], d["data_corte"])
        if chave not in vigentes or d["decision_version"] > vigentes[chave]["decision_version"]:
            vigentes[chave] = d
    grupos = defaultdict(list)
    for (modelo, prompt, *_), d in vigentes.items():
        grupos[(modelo, prompt)].append(d)
    return {k: sorted(v, key=lambda d: (d["data_corte"], d["decision_id"])) for k, v in grupos.items()}


def gerar(registro: Registro, precos: BasePrecos, cdi: dict[str, float], cdi_versao: str, config: ConfigCarteira,
          agora: datetime | None = None) -> list[dict]:
    inicio = time.monotonic()
    agora = agora or datetime.now(timezone.utc)
    simulacoes = []
    for (modelo, prompt), decisoes in sorted(_decisoes_do_ano(registro, config.ano).items(), key=str):
        estrategias = {nome: simular(decisoes, precos, cdi, config, nome) for nome in ESTRATEGIAS}
        ref = referencias(precos, cdi, config)
        config_dict = {**asdict(config), "pesos_confianca": dict(config.pesos_confianca)}
        proveniencia = {"decisions_sha256": sha256_json(sorted(d["decision_id"] for d in decisoes)),
                        "price_data_version": precos.versao, "cdi_sha256": cdi_versao,
                        "simulator_version": SIMULATOR_VERSION}
        simulation_id = "sim_" + sha256_json({"modelo": modelo, "prompt_hash": prompt, "config": config_dict,
                                               "provenance": proveniencia})[:24]
        simulacoes.append({
            "schema_version": PORTFOLIO_SCHEMA_VERSION,
            "simulation_id": simulation_id,
            "generated_at": agora.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "ano": config.ano,
            "model_version": {"modelo": modelo, "prompt_hash": prompt},
            "config": config_dict,
            "referencias": ref,
            "resumo": [{"estrategia": nome, **{k: e["metricas"][k] for k in (
                "patrimonio_final", "retorno_total", "max_drawdown", "sharpe_sobre_cdi", "operacoes",
                "taxa_operacoes_vencedoras", "exposicao_media")},
                "excesso_sobre_cdi": round(e["metricas"]["retorno_total"] - ref["cdi"]["retorno_total"], 6),
                "excesso_sobre_ibovespa": round(e["metricas"]["retorno_total"]
                                                - ref["ibovespa_compra_e_mantem"]["retorno_total"], 6)}
                for nome, e in estrategias.items()],
            "estrategias": estrategias,
            "provenance": proveniencia,
            "interpretacao": ("Simulação de pesquisa sobre o valor econômico das previsões, não recomendação de "
                              "investimento. O universo só tem empresas ativas hoje (viés de sobrevivência), a "
                              "liquidez histórica não é modelada além do custo fixo, e um único ano com poucas "
                              "operações é sensível a poucos resultados."),
            "runtime": {"duration_ms": int((time.monotonic() - inicio) * 1000), "gpu_used": False,
                        "network_used": False},
        })
    return simulacoes


def csv_operacoes(simulacao: dict) -> str:
    saida = io.StringIO()
    w = csv.writer(saida)
    w.writerow(["estrategia", "data_corte", "protocolo", "ticker", "direcao", "confianca", "peso", "quantidade",
                "entrada_data", "entrada_preco", "saida_data", "saida_preco", "motivo_saida", "custos", "aluguel",
                "resultado", "retorno"])
    for nome, e in simulacao["estrategias"].items():
        for o in e["operacoes"]:
            w.writerow([nome, o["data_corte"], o["protocolo"], o["ticker"], o["direcao"], o["confianca"], o["peso"],
                        o["quantidade"], o["entrada"]["data"], o["entrada"]["preco"], o["saida"]["data"],
                        o["saida"]["preco"], o["saida"]["motivo"], o["custos"], o["aluguel"], o["resultado"],
                        o["retorno"]])
    return saida.getvalue()


def csv_patrimonio(simulacao: dict) -> str:
    nomes = list(simulacao["estrategias"])
    series = {n: {p["data"]: p["patrimonio"] for p in simulacao["estrategias"][n]["patrimonio_diario"]} for n in nomes}
    datas = sorted(next(iter(series.values())))
    saida = io.StringIO()
    w = csv.writer(saida)
    w.writerow(["data", *nomes])
    for d in datas:
        w.writerow([d, *(series[n].get(d) for n in nomes)])
    return saida.getvalue()


def gerar_e_gravar(registro: Registro, precos: BasePrecos, cdi: dict[str, float], cdi_versao: str,
                   config: ConfigCarteira) -> list[dict]:
    gravadas = []
    for simulacao in gerar(registro, precos, cdi, cdi_versao, config):
        simulacao, novo = registro.gravar("simulacao", simulacao["simulation_id"], simulacao)
        base = registro.caminho("simulacao", simulacao["simulation_id"])
        for sufixo, conteudo in (("-operacoes.csv", csv_operacoes), ("-patrimonio.csv", csv_patrimonio)):
            caminho = base.with_name(base.stem + sufixo)
            if novo or not caminho.exists():
                caminho.write_text(conteudo(simulacao), encoding="utf-8")
        gravadas.append(simulacao)
    return gravadas


def tickers_do_ano(registro: Registro, ano: int) -> set[str]:
    return {t for decisoes in _decisoes_do_ano(registro, ano).values() for d in decisoes for t in d["ativos"]}
