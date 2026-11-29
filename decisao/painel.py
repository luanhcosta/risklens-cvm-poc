"""Painel HTML estático do fluxo de decisão: visualização de um ou mais casos (evidências + análise financeira)
e/ou do consolidado anual já gravado em `outputs/fluxo-decisao/` (decisões T01 + avaliações T02).

Não chama LLM nem rede: lê só o que já está em disco e gera um arquivo HTML autocontido (sem dependências
externas — nada de CDN, nada de build), aberto direto no navegador. Dois jeitos de gerar:

- automaticamente, ao fim de `python -m agents run` (visão de um caso) e de `python -m lote` (visão anual);
- a qualquer momento, a partir de dados já gravados, com `python -m decisao painel` (ver `--dir` e `--ano`).
"""

from __future__ import annotations

import json
from pathlib import Path

from .registro import Registro

DIRECOES_AVALIAVEIS = {"positivo", "negativo"}


# --------------------------------------------------------------------------------- dados: caso (evidências + análise)
def linha_caso(nome: str, entrada: dict, analise: dict) -> dict:
    """Um registro resumido por caso, no formato que a página consome (uma linha da visão "Caso individual")."""
    evento = analise.get("evento") or {}
    severidade_base = analise.get("severidade_base") or {}
    ativos = analise.get("ativos_afetados") or []
    documento = analise.get("documento_ref") or {}
    return {
        "id": nome,
        "caso": nome,
        "ticker": ativos[0]["ticker"] if ativos else None,
        "protocolo": documento.get("protocolo"),
        "versao": documento.get("versao"),
        "data_corte": analise.get("data_corte"),
        "classe": ", ".join(evento.get("classe") or []),
        "grupo_severidade": evento.get("grupo_severidade"),
        "grupos_secundarios": ", ".join(evento.get("grupos_secundarios") or []) or "—",
        "direcao": analise.get("direcao"),
        "severidade_sugerida": analise.get("severidade_sugerida"),
        "severidade_fonte": severidade_base.get("fonte"),
        "confianca": analise.get("confianca"),
        "horizonte_dias_sugerido": analise.get("horizonte_dias_sugerido"),
        "metodo_sugerido": analise.get("metodo_sugerido"),
        "resumo": evento.get("resumo"),
        "mecanismo": analise.get("mecanismo"),
        "qtd_afirmacoes": len(analise.get("afirmacoes") or []),
        "qtd_limites": len(analise.get("limites") or []),
        "qtd_incerteza": len(analise.get("incerteza") or []),
        "qtd_avisos_herdados": len(analise.get("avisos_herdados") or []),
        "qtd_evidencias": len(entrada.get("evidencias") or []),
        "status": analise.get("status"),
        "modelo": (analise.get("agente") or {}).get("modelo"),
    }


def linhas_evidencias(nome: str, caso: str, entrada: dict) -> list[dict]:
    return [
        {"caso_id": nome, "caso": caso, "evidencia_id": ev["id"], "papeis": ", ".join(ev.get("papeis") or []),
         "descricao": ev.get("descricao"), "verificada_no_original": ev.get("verificada_no_original")}
        for ev in entrada.get("evidencias") or []
    ]


def linhas_afirmacoes(nome: str, caso: str, analise: dict) -> list[dict]:
    return [
        {"caso_id": nome, "caso": caso, "texto": a["texto"], "evidencias": ", ".join(a.get("evidencias") or [])}
        for a in analise.get("afirmacoes") or []
    ]


def linhas_avisos(nome: str, caso: str, analise: dict) -> list[dict]:
    return [
        {"caso_id": nome, "caso": caso, "codigo": av.get("codigo"), "evidencia": av.get("evidencia"),
         "detalhe": av.get("detalhe")}
        for av in analise.get("avisos_herdados") or []
    ]


def linhas_limites(nome: str, caso: str, analise: dict) -> list[dict]:
    return [{"caso_id": nome, "caso": caso, "item": item} for item in analise.get("limites") or []]


def dados_casos(casos: list[tuple[str, dict, dict]]) -> dict:
    """`casos`: lista de (nome do caso, saída do agente de evidências, saída da análise financeira).

    Um nome repetido não é agregado: cada tupla vira uma linha própria, na ordem recebida.
    """
    linhas, evidencias, afirmacoes, avisos, limites = [], [], [], [], []
    for nome, entrada, analise in casos:
        linha = linha_caso(nome, entrada, analise)
        linhas.append(linha)
        evidencias += linhas_evidencias(nome, linha["caso"], entrada)
        afirmacoes += linhas_afirmacoes(nome, linha["caso"], analise)
        avisos += linhas_avisos(nome, linha["caso"], analise)
        limites += linhas_limites(nome, linha["caso"], analise)
    return {"casos": linhas, "evidencias": evidencias, "afirmacoes": afirmacoes, "avisos": avisos, "limites": limites}


def caso_do_diretorio(nome: str, diretorio: Path) -> tuple[str, dict, dict]:
    """Lê `evidencias.json` e `analise-financeira.json` de um diretório de `python -m agents run`."""
    ler = lambda caminho: json.loads(Path(caminho).read_text(encoding="utf-8"))
    return nome, ler(diretorio / "evidencias.json"), ler(diretorio / "analise-financeira.json")


# --------------------------------------------------------------------------------- dados: consolidado anual
def linhas_ano(registro: Registro, ano: int) -> list[dict]:
    """Uma linha por decisão congelada x ticker, no horizonte primário, para `data_corte` no ano dado.

    Lê só o registro append-only (decisões do T01 e avaliações do T02) — não recalcula nada, não chama preços
    nem LLM. Quando uma decisão ainda não tem avaliação (preços posteriores insuficientes), a linha entra do
    mesmo jeito, com os campos de resultado vazios.
    """
    decisoes = [d for d in registro.listar("decisao") if (d.get("data_corte") or "").startswith(f"{ano}-")]
    avaliacao_mais_recente: dict[str, dict] = {}
    for avaliacao in registro.listar("avaliacao"):
        anterior = avaliacao_mais_recente.get(avaliacao["decision_id"])
        if anterior is None or avaliacao["evaluated_at"] > anterior["evaluated_at"]:
            avaliacao_mais_recente[avaliacao["decision_id"]] = avaliacao

    linhas = []
    for decisao in decisoes:
        avaliacao = avaliacao_mais_recente.get(decisao["decision_id"])
        primario = decisao["decision"]["horizonte_primario_dias"]
        resultado_por_ticker: dict[str, dict] = {}
        if avaliacao:
            for ativo in avaliacao["assets"]:
                for resultado in ativo["results"]:
                    if resultado["horizon_days"] == primario:
                        resultado_por_ticker[ativo["ticker"]] = resultado
        for ticker in decisao["ativos"]:
            resultado = resultado_por_ticker.get(ticker, {})
            operavel = resultado.get("operable") or {}
            linhas.append({
                "decision_id": decisao["decision_id"],
                "ticker": ticker,
                "data_corte": decisao["data_corte"],
                "mes": decisao["data_corte"][:7],
                "protocolo": decisao["documento_ref"].get("protocolo"),
                "versao": decisao["documento_ref"].get("versao"),
                "classe": ", ".join(decisao["evento"]["classe"]),
                "grupo_severidade": decisao["evento"]["grupo_severidade"],
                "direcao": decisao["decision"]["direcao"],
                "severidade": decisao["decision"]["severidade"],
                "confianca": decisao["decision"]["confianca"],
                "horizonte_primario_dias": primario,
                "avaliacao_status": resultado.get("status") or (avaliacao["status"] if avaliacao else "pending"),
                "abnormal_return": resultado.get("abnormal_return"),
                "direction_result": resultado.get("direction_result") or (
                    "not_applicable" if decisao["decision"]["direcao"] not in DIRECOES_AVALIAVEIS else None),
                "operable_abnormal_return": operavel.get("abnormal_return"),
                "operable_direction_result": operavel.get("direction_result"),
            })
    return sorted(linhas, key=lambda linha: (linha["data_corte"], linha["decision_id"], linha["ticker"]))


# --------------------------------------------------------------------------------- renderização HTML
_ESTILO = """
:root {
  color-scheme: light;
  --bg: #ffffff; --panel: #f6f6f8; --fg: #18181b; --fg-muted: #68686f; --border: #e3e3e8;
  --ok: #1a7f4e; --warn: #a66a00; --bad: #c0392b;
  --chart-grid: #e3e3e8; --chart-ref: #9a9aa2;
  --font-serif: Georgia, 'Times New Roman', serif;
  --font-sans: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
  --gap-xs: 6px; --gap-sm: 10px; --gap-md: 16px; --gap-lg: 24px; --gap-xl: 40px;
  --pad-sm: 8px; --pad-md: 12px; --pad-lg: 20px; --radius: 10px;
  --fs-caption: 12px; --fs-body: 15px; --fs-heading: 19px; --fs-title: 30px; --fw-medium: 600;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --bg: #121214; --panel: #1b1b1e; --fg: #ececee; --fg-muted: #9a9aa2; --border: #302f33;
    --ok: #3ddc84; --warn: #e3a53c; --bad: #ef5b52; --chart-grid: #302f33; --chart-ref: #6f6f76;
  }
}
* { box-sizing: border-box; }
body { background: var(--bg); color: var(--fg); font-family: var(--font-sans); margin: 0; -webkit-font-smoothing: antialiased; }
.wrap { max-width: 980px; margin: 0 auto; padding: var(--pad-lg) 16px calc(var(--pad-lg) * 2); }
.eyebrow { font-size: var(--fs-caption); font-weight: var(--fw-medium); letter-spacing: .06em; text-transform: uppercase; color: var(--fg-muted); margin: 0 0 var(--gap-xs); }
h1 { font-family: var(--font-serif); font-weight: 400; font-size: var(--fs-title); line-height: 1.15; margin: 0 0 var(--gap-sm); }
.finding { font-size: var(--fs-heading); line-height: 1.45; max-width: 62ch; margin: 0 0 var(--gap-lg); }
.finding b { font-weight: var(--fw-medium); }
h2 { font-size: var(--fs-heading); font-weight: var(--fw-medium); margin: var(--gap-xl) 0 var(--gap-xs); }
.section-note { color: var(--fg-muted); font-size: var(--fs-body); margin: 0 0 var(--gap-md); max-width: 68ch; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: var(--gap-md); margin-bottom: var(--gap-lg); }
.card { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: var(--pad-lg);
  cursor: pointer; text-align: left; font: inherit; color: inherit; display: flex; flex-direction: column; gap: var(--gap-xs);
  min-width: 0; transition: border-color .15s ease, box-shadow .15s ease; }
.card:hover { border-color: var(--fg-muted); }
.card[aria-pressed="true"] { border-color: var(--fg); box-shadow: 0 0 0 1px var(--fg); }
.card .ticker { font-size: var(--fs-caption); color: var(--fg-muted); }
.card .caso-nome { font-family: var(--font-serif); font-size: var(--fs-heading); margin: 0 0 var(--gap-xs); }
.card .badges { display: flex; flex-wrap: wrap; gap: var(--gap-xs); margin-top: var(--gap-xs); }
.pill { display: inline-flex; align-items: center; gap: .4em; font-size: var(--fs-caption); font-weight: var(--fw-medium);
  padding: .25em .7em; border-radius: 999px; border: 1px solid var(--border); white-space: nowrap; }
.pill::before { content: ""; width: .55em; height: .55em; border-radius: 50%; background: currentColor; flex: none; }
.pill-ok { color: var(--ok); } .pill-warn { color: var(--warn); } .pill-bad { color: var(--bad); } .pill-muted { color: var(--fg-muted); }
table { width: 100%; border-collapse: collapse; font-size: var(--fs-body); font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: var(--pad-sm) var(--gap-sm); border-bottom: 1px solid var(--border); vertical-align: top; }
th { color: var(--fg-muted); font-weight: var(--fw-medium); font-size: var(--fs-caption); white-space: nowrap; }
.tbl-wrap { overflow-x: auto; border: 1px solid var(--border); border-radius: var(--radius); margin-bottom: var(--gap-lg); }
.tbl-wrap table { margin: 0; } .tbl-wrap tr:last-child td { border-bottom: none; }
.chart-box { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: var(--pad-lg); margin-bottom: var(--gap-lg); position: relative; }
.chart-box svg { width: 100%; height: auto; display: block; }
text.tick { fill: var(--fg-muted); font-size: 11px; }
.bar-label { font-size: 12px; fill: var(--fg); font-variant-numeric: tabular-nums; }
.panel { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: var(--pad-lg); margin-bottom: var(--gap-lg); }
.panel h3 { font-family: var(--font-serif); font-weight: 400; font-size: var(--fs-heading); margin: 0 0 var(--gap-xs); }
.panel p { line-height: 1.6; max-width: 70ch; }
.meta-row { display: flex; flex-wrap: wrap; gap: var(--gap-sm) var(--gap-lg); margin: var(--gap-sm) 0 var(--gap-md); font-size: var(--fs-caption); color: var(--fg-muted); }
.meta-row b { color: var(--fg); font-weight: var(--fw-medium); }
.pill-list { display: flex; flex-wrap: wrap; gap: var(--gap-xs); }
details.foot { margin-top: var(--gap-xl); border-top: 1px solid var(--border); padding-top: var(--gap-md); color: var(--fg-muted); font-size: var(--fs-body); }
details.foot summary { cursor: pointer; color: var(--fg); font-weight: var(--fw-medium); }
details.foot li { margin-bottom: var(--gap-xs); }
.tabs { display: flex; gap: var(--gap-xs); margin-bottom: var(--gap-lg); border-bottom: 1px solid var(--border); }
.tab { font: inherit; font-size: var(--fs-body); font-weight: var(--fw-medium); color: var(--fg-muted); background: none;
  border: none; cursor: pointer; padding: var(--pad-sm) var(--pad-sm) calc(var(--pad-sm) + 2px); border-bottom: 2px solid transparent; margin-bottom: -1px; }
.tab[aria-selected="true"] { color: var(--fg); border-bottom-color: var(--fg); }
.stat-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: var(--gap-md); margin-bottom: var(--gap-lg); }
.stat { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: var(--pad-lg); }
.stat .valor { font-family: var(--font-serif); font-size: var(--fs-title); font-variant-numeric: tabular-nums; }
.stat .rotulo { font-size: var(--fs-caption); color: var(--fg-muted); }
.legenda { display: flex; flex-wrap: wrap; gap: var(--gap-md); margin: 0 0 var(--gap-sm); font-size: var(--fs-caption); color: var(--fg-muted); align-items: center; }
.legenda .pill { pointer-events: none; }
.tooltip-anual { position: absolute; pointer-events: none; background: var(--panel); border: 1px solid var(--border);
  border-radius: var(--radius); padding: var(--pad-sm) var(--pad-md); font-size: var(--fs-caption); max-width: 220px;
  opacity: 0; transition: opacity .1s ease; z-index: 5; box-shadow: 0 4px 16px rgba(0,0,0,.12); }
select.cor-select { font: inherit; font-size: var(--fs-caption); color: var(--fg); background: var(--bg);
  border: 1px solid var(--border); border-radius: 6px; padding: .3em .6em; }
"""

_SCRIPT = r"""
const DADOS = __DADOS_JSON__;
const estado = { caso: (DADOS.casos[0] || {}).id, corDispersao: 'severidade' };

const RANK = { baixa: 1, media: 2, alta: 3 };
const SEV_TONE = { baixa: 'ok', media: 'warn', alta: 'bad' };
const CONF_TONE = { alta: 'ok', media: 'warn', baixa: 'bad' };
const DIR_TONE = { negativo: 'bad', positivo: 'ok', misto: 'warn', indeterminado: 'muted' };
const MES_LABEL = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
const ACERTO_LABEL = { correct: 'acertou', incorrect: 'errou', not_applicable: 'não avaliável' };
const SVGNS = 'http://www.w3.org/2000/svg';

function el(tag, atributos, texto) {
  const e = document.createElementNS(SVGNS, tag);
  for (const [chave, valor] of Object.entries(atributos || {})) if (valor != null) e.setAttribute(chave, valor);
  if (texto != null) e.textContent = texto;
  return e;
}
function pill(tone, texto) {
  const span = document.createElement('span');
  span.className = `pill pill-${tone || 'muted'}`;
  span.textContent = texto;
  return span;
}
function escalaLinear(dominio, alcance) {
  const [d0, d1] = dominio, [r0, r1] = alcance;
  return (v) => r0 + (v - d0) / (d1 - d0 || 1) * (r1 - r0);
}
function escalaBanda(dominio, alcance, padding) {
  const [r0, r1] = alcance, n = dominio.length || 1, passo = (r1 - r0) / n, largura = passo * (1 - (padding ?? 0.3));
  const mapa = new Map(dominio.map((d, i) => [d, r0 + i * passo + (passo - largura) / 2]));
  const f = (d) => mapa.get(d);
  f.bandwidth = () => largura;
  return f;
}
function ticksData(min, max, n) {
  if (min === max) return [new Date(min)];
  const passo = (max - min) / (n - 1);
  return Array.from({ length: n }, (_, i) => new Date(min + i * passo));
}
function rotuloMes(data) { return data.toLocaleDateString('pt-BR', { month: 'short', year: '2-digit' }); }

// ================= caso individual =================
function direcionaisDoAcerto() { return DADOS.casos.filter((r) => r.direcao === 'negativo' || r.direcao === 'positivo'); }

function desenharAchado() {
  const alvo = document.getElementById('achado');
  if (!alvo) return;
  alvo.textContent = '';
  const rows = DADOS.casos;
  if (!rows.length) return;
  const direcionais = direcionaisDoAcerto();
  if (!direcionais.length) {
    alvo.append(`Nos ${rows.length} caso(s) analisados, nenhum teve direção de impacto declarada com clareza `
      + 'suficiente — todos ficaram indeterminados ou mistos, o que o contrato trata como esperado quando falta '
      + 'evidência de impacto, não como falha.');
    return;
  }
  const destaque = direcionais.slice().sort((a, b) => (RANK[b.severidade_sugerida] ?? 0) - (RANK[a.severidade_sugerida] ?? 0))[0];
  const nome = document.createElement('b'); nome.textContent = destaque.caso;
  const dir = document.createElement('b'); dir.textContent = destaque.direcao;
  const sev = document.createElement('b'); sev.textContent = destaque.severidade_sugerida;
  alvo.append('De ', nome.cloneNode(true), ` dos ${rows.length} caso(s), o único com direção de impacto `, dir,
    ' declarada e severidade sugerida ', sev, ' é ', nome, '.');
}

function desenharGraficoSeveridade() {
  const svg = document.getElementById('grafico-severidade');
  if (!svg) return;
  svg.replaceChildren();
  const rows = DADOS.casos.map((r) => ({ ...r, rank: RANK[r.severidade_sugerida] ?? 0 }));
  if (!rows.length) return;
  const W = 640, H = 170, M = { top: 10, right: 100, bottom: 24, left: 140 };
  const innerW = W - M.left - M.right, innerH = H - M.top - M.bottom;
  const y = escalaBanda(rows.map((r) => r.caso), [0, innerH], 0.35);
  const x = escalaLinear([0, 3], [0, innerW]);
  const root = el('g', { transform: `translate(${M.left},${M.top})` });
  svg.appendChild(root);
  [1, 2, 3].forEach((v) => root.appendChild(el('line', { x1: x(v), x2: x(v), y1: 0, y2: innerH, stroke: 'var(--chart-grid)' })));
  ['baixa', 'media', 'alta'].forEach((label, i) => root.appendChild(
    el('text', { class: 'tick', x: x(i + 1), y: innerH + 16, 'text-anchor': 'middle' }, label)));
  const tonVar = { baixa: '--ok', media: '--warn', alta: '--bad' };
  rows.forEach((r) => {
    const g = el('g', { transform: `translate(0,${y(r.caso)})` });
    g.appendChild(el('text', { x: -10, y: y.bandwidth() / 2, dy: '0.32em', 'text-anchor': 'end', class: 'tick' }, r.caso));
    g.appendChild(el('rect', { x: x(0), y: 2, height: y.bandwidth() - 4, width: Math.max(2, x(r.rank) - x(0)),
      rx: 3, fill: `var(${tonVar[r.severidade_sugerida] || '--fg-muted'})` }));
    g.appendChild(el('text', { class: 'bar-label', x: x(r.rank) + 8, y: y.bandwidth() / 2, dy: '0.32em' }, r.severidade_sugerida));
    root.appendChild(g);
  });
}

function desenharCards() {
  const alvo = document.getElementById('cards');
  if (!alvo) return;
  alvo.replaceChildren();
  DADOS.casos.forEach((r) => {
    const card = document.createElement('button');
    card.type = 'button'; card.className = 'card';
    card.setAttribute('aria-pressed', String(r.id === estado.caso));
    card.onclick = () => selecionarCaso(r.id);
    const nome = document.createElement('p'); nome.className = 'caso-nome'; nome.textContent = r.caso;
    const classe = document.createElement('p'); classe.className = 'ticker'; classe.textContent = r.classe;
    const badges = document.createElement('div'); badges.className = 'badges';
    badges.append(
      pill(DIR_TONE[r.direcao], r.direcao),
      pill(SEV_TONE[r.severidade_sugerida], `severidade ${r.severidade_sugerida}`),
      pill(CONF_TONE[r.confianca], `confiança ${r.confianca}`),
    );
    card.append(nome, classe, badges);
    alvo.appendChild(card);
  });
}

function desenharTabelaCasos() {
  const corpo = document.getElementById('tabela-casos');
  if (!corpo) return;
  corpo.replaceChildren();
  DADOS.casos.forEach((r) => {
    const tr = document.createElement('tr');
    [r.caso, r.classe, r.grupo_severidade, r.direcao, r.severidade_sugerida, r.confianca,
      `${r.horizonte_dias_sugerido} dias`, String(r.qtd_evidencias), String(r.qtd_avisos_herdados)]
      .forEach((txt) => { const td = document.createElement('td'); td.textContent = txt; tr.appendChild(td); });
    corpo.appendChild(tr);
  });
}

function desenharDetalheCaso() {
  const alvo = document.getElementById('detalhe-caso');
  if (!alvo) return;
  alvo.replaceChildren();
  const r = DADOS.casos.find((row) => row.id === estado.caso) || DADOS.casos[0];
  if (!r) return;
  const h3 = document.createElement('h3'); h3.textContent = r.caso;
  const meta = document.createElement('div'); meta.className = 'meta-row';
  const item = (rotulo, valor) => {
    const span = document.createElement('span'); const b = document.createElement('b'); b.textContent = valor;
    span.append(`${rotulo}: `, b); return span;
  };
  meta.append(item('protocolo', r.protocolo), item('versão', r.versao), item('data de corte', r.data_corte),
    item('método sugerido', r.metodo_sugerido), item('modelo', r.modelo));
  const resumo = document.createElement('p');
  const resumoLabel = document.createElement('b'); resumoLabel.textContent = 'Resumo: ';
  resumo.append(resumoLabel, document.createTextNode(r.resumo || '—'));
  const mecanismo = document.createElement('p');
  const mecLabel = document.createElement('b'); mecLabel.textContent = 'Mecanismo: ';
  mecanismo.append(mecLabel, document.createTextNode(r.mecanismo || '—'));
  alvo.append(h3, meta, resumo, mecanismo);

  const afirmacoes = DADOS.afirmacoes.filter((a) => a.caso_id === r.id);
  if (afirmacoes.length) {
    const titulo = document.createElement('p'); titulo.textContent = 'Afirmações sustentadas por evidência:';
    titulo.style.fontWeight = 'var(--fw-medium)'; titulo.style.margin = 'var(--gap-md) 0 var(--gap-xs)';
    const ul = document.createElement('ul'); ul.style.margin = '0'; ul.style.paddingLeft = '1.2em';
    afirmacoes.forEach((a) => {
      const li = document.createElement('li'); li.style.marginBottom = 'var(--gap-xs)';
      const tag = document.createElement('span'); tag.className = 'pill pill-muted'; tag.style.marginLeft = '.4em';
      tag.textContent = a.evidencias;
      li.append(document.createTextNode(a.texto + ' '), tag);
      ul.appendChild(li);
    });
    alvo.append(titulo, ul);
  }

  const pillsRow = document.createElement('div'); pillsRow.className = 'pill-list'; pillsRow.style.marginTop = 'var(--gap-md)';
  DADOS.limites.filter((l) => l.caso_id === r.id).forEach((l) => pillsRow.appendChild(pill('muted', l.item)));
  DADOS.avisos.filter((a) => a.caso_id === r.id).forEach((a) => pillsRow.appendChild(pill('warn', `aviso: ${a.codigo}`)));
  if (pillsRow.childNodes.length) alvo.appendChild(pillsRow);
}

function desenharTabelaEvidencias() {
  const corpo = document.getElementById('tabela-evidencias');
  if (!corpo) return;
  corpo.replaceChildren();
  DADOS.evidencias.filter((e) => e.caso_id === estado.caso).forEach((r) => {
    const tr = document.createElement('tr');
    [r.evidencia_id, r.papeis, r.descricao].forEach((txt) => {
      const td = document.createElement('td'); td.textContent = txt; tr.appendChild(td);
    });
    corpo.appendChild(tr);
  });
}

function selecionarCaso(id) {
  estado.caso = id;
  desenharCards();
  desenharDetalheCaso();
  desenharTabelaEvidencias();
}

// ================= consolidado anual =================
function anoResumo() {
  const rows = DADOS.decisoes_ano;
  if (!rows.length) return null;
  const avaliaveis = rows.filter((r) => r.direction_result === 'correct' || r.direction_result === 'incorrect');
  const acertos = avaliaveis.filter((r) => r.direction_result === 'correct').length;
  return { ano: rows[0].mes.slice(0, 4), total: rows.length, avaliaveis: avaliaveis.length, acertos,
    taxa_acerto: avaliaveis.length ? acertos / avaliaveis.length : null,
    tickers: new Set(rows.map((r) => r.ticker)).size };
}

function anoMensal() {
  const porMes = new Map();
  DADOS.decisoes_ano.forEach((r) => {
    if (!porMes.has(r.mes)) porMes.set(r.mes, { mes: r.mes, n: 0, acertos: 0, avaliaveis: 0 });
    const m = porMes.get(r.mes);
    m.n += 1;
    if (r.direction_result === 'correct' || r.direction_result === 'incorrect') {
      m.avaliaveis += 1;
      if (r.direction_result === 'correct') m.acertos += 1;
    }
  });
  return [...porMes.values()].sort((a, b) => a.mes.localeCompare(b.mes))
    .map((m) => ({ ...m, taxa: m.avaliaveis ? m.acertos / m.avaliaveis : null }));
}

function anoPorClasse() {
  const porClasse = new Map();
  DADOS.decisoes_ano.forEach((r) => {
    const chave = r.grupo_severidade;
    if (!porClasse.has(chave)) porClasse.set(chave, { grupo: chave, n: 0, acertos: 0, avaliaveis: 0 });
    const g = porClasse.get(chave);
    g.n += 1;
    if (r.direction_result === 'correct' || r.direction_result === 'incorrect') {
      g.avaliaveis += 1;
      if (r.direction_result === 'correct') g.acertos += 1;
    }
  });
  return [...porClasse.values()].map((g) => ({ ...g, taxa: g.avaliaveis ? g.acertos / g.avaliaveis : null }))
    .sort((a, b) => (b.taxa ?? -1) - (a.taxa ?? -1));
}

function desenharAchadoAno() {
  const alvo = document.getElementById('achado-ano');
  if (!alvo) return;
  alvo.replaceChildren();
  const r = anoResumo();
  if (!r) return;
  if (r.avaliaveis === 0) { alvo.textContent = `Nenhuma das ${r.total} decisões do ano teve direção avaliável.`; return; }
  const pct = document.createElement('b'); pct.textContent = `${(r.taxa_acerto * 100).toFixed(0)}%`;
  const n = document.createElement('b'); n.textContent = `${r.avaliaveis} de ${r.total}`;
  alvo.append('O modelo acertou a direção em ', pct, ` das decisões avaliáveis em ${r.ano} (`, n,
    ` decisões tinham direção definida, sobre ${r.tickers} tickers).`);
}

function desenharStatsAno() {
  const alvo = document.getElementById('stats-ano');
  if (!alvo) return;
  alvo.replaceChildren();
  const r = anoResumo();
  if (!r) return;
  [['decisões no ano', String(r.total)], ['com direção avaliável', String(r.avaliaveis)],
    ['taxa de acerto', r.taxa_acerto != null ? `${(r.taxa_acerto * 100).toFixed(0)}%` : '—'],
    ['tickers distintos', String(r.tickers)]].forEach(([rotulo, valor]) => {
    const div = document.createElement('div'); div.className = 'stat';
    const v = document.createElement('div'); v.className = 'valor'; v.textContent = valor;
    const l = document.createElement('div'); l.className = 'rotulo'; l.textContent = rotulo;
    div.append(v, l); alvo.appendChild(div);
  });
}

function desenharGraficoMensal() {
  const svg = document.getElementById('grafico-mensal');
  if (!svg) return;
  svg.replaceChildren();
  const rows = anoMensal();
  if (!rows.length) return;
  const W = 640, H = 220, M = { top: 16, right: 20, bottom: 30, left: 40 };
  const innerW = W - M.left - M.right, innerH = H - M.top - M.bottom;
  svg.setAttribute('viewBox', `0 0 ${W} ${H + 12}`);
  const x = escalaBanda(rows.map((r) => r.mes), [0, innerW], 0.3);
  const y = escalaLinear([0, 1], [innerH, 0]);
  const root = el('g', { transform: `translate(${M.left},${M.top})` });
  svg.appendChild(root);
  [0, 0.25, 0.5, 0.75, 1].forEach((v) => {
    root.appendChild(el('line', { x1: 0, x2: innerW, y1: y(v), y2: y(v), stroke: 'var(--chart-grid)' }));
    root.appendChild(el('text', { class: 'tick', x: -8, y: y(v), dy: '0.32em', 'text-anchor': 'end' }, `${Math.round(v * 100)}%`));
  });
  root.appendChild(el('line', { x1: 0, x2: innerW, y1: y(0.5), y2: y(0.5), stroke: 'var(--chart-ref)', 'stroke-dasharray': '3,3' }));
  rows.forEach((r) => {
    const cx = x(r.mes) + x.bandwidth() / 2;
    root.appendChild(el('text', { class: 'tick', x: cx, y: innerH + 18, 'text-anchor': 'middle' }, MES_LABEL[+r.mes.slice(5, 7) - 1]));
    const g = el('g', { transform: `translate(${x(r.mes)},0)` });
    const altura = r.taxa == null ? 0 : innerH - y(r.taxa);
    g.appendChild(el('rect', { x: 0, width: x.bandwidth(), y: r.taxa == null ? innerH : y(r.taxa), height: altura, rx: 2,
      fill: r.taxa == null ? 'var(--border)' : (r.taxa >= 0.5 ? 'var(--ok)' : 'var(--bad)') }));
    if (r.taxa != null) g.appendChild(el('text', { class: 'bar-label', x: x.bandwidth() / 2, y: y(r.taxa) - 6, 'text-anchor': 'middle' }, `${Math.round(r.taxa * 100)}%`));
    const nLabel = el('text', { class: 'tick', x: x.bandwidth() / 2, y: innerH + 30, 'text-anchor': 'middle' }, `n=${r.avaliaveis}`);
    nLabel.style.fontSize = '9px';
    g.appendChild(nLabel);
    root.appendChild(g);
  });
}

function desenharGraficoClasse() {
  const svg = document.getElementById('grafico-classe');
  if (!svg) return;
  svg.replaceChildren();
  const rows = anoPorClasse();
  if (!rows.length) return;
  const W = 640, M = { top: 10, right: 110, bottom: 24, left: 180 };
  const rowH = 30, innerW = W - M.left - M.right, innerH = rows.length * rowH;
  svg.setAttribute('viewBox', `0 0 ${W} ${innerH + M.top + M.bottom}`);
  const y = escalaBanda(rows.map((r) => r.grupo), [0, innerH], 0.3);
  const x = escalaLinear([0, 1], [0, innerW]);
  const root = el('g', { transform: `translate(${M.left},${M.top})` });
  svg.appendChild(root);
  [0, 0.5, 1].forEach((v) => {
    root.appendChild(el('line', { x1: x(v), x2: x(v), y1: 0, y2: innerH,
      stroke: v === 0.5 ? 'var(--chart-ref)' : 'var(--chart-grid)', 'stroke-dasharray': v === 0.5 ? '3,3' : null }));
    root.appendChild(el('text', { class: 'tick', x: x(v), y: innerH + 16, 'text-anchor': 'middle' }, `${Math.round(v * 100)}%`));
  });
  rows.forEach((r) => {
    const g = el('g', { transform: `translate(0,${y(r.grupo)})` });
    g.appendChild(el('text', { x: -10, y: y.bandwidth() / 2, dy: '0.32em', 'text-anchor': 'end', class: 'tick' }, r.grupo.replace(/_/g, ' ')));
    g.appendChild(el('rect', { x: 0, y: 2, height: y.bandwidth() - 4, width: r.taxa == null ? 2 : Math.max(2, x(r.taxa)), rx: 3,
      fill: r.taxa == null ? 'var(--border)' : (r.taxa >= 0.5 ? 'var(--ok)' : 'var(--bad)') }));
    if (r.taxa != null) {
      g.appendChild(el('text', { class: 'bar-label', x: x(r.taxa) + 8, y: y.bandwidth() / 2, dy: '0.32em' },
        `${Math.round(r.taxa * 100)}% (n=${r.avaliaveis})`));
    } else {
      g.appendChild(el('text', { class: 'bar-label', x: 8, y: y.bandwidth() / 2, dy: '0.32em' }, 'sem direção avaliável'));
    }
    root.appendChild(g);
  });
}

function desenharLegendaDispersao() {
  const alvo = document.getElementById('legenda-dispersao');
  if (!alvo) return;
  alvo.replaceChildren();
  const itens = estado.corDispersao === 'severidade'
    ? [['ok', 'baixa'], ['warn', 'média'], ['bad', 'alta']]
    : [['ok', 'acertou'], ['bad', 'errou'], ['muted', 'não avaliável']];
  itens.forEach(([tone, label]) => alvo.appendChild(pill(tone, label)));
}

function desenharGraficoDispersao() {
  const svg = document.getElementById('grafico-dispersao');
  if (!svg) return;
  svg.replaceChildren();
  const rows = DADOS.decisoes_ano;
  if (!rows.length) return;
  const tooltip = svg.closest('.chart-box')?.querySelector('.tooltip-anual');
  const SEV_COLOR = { baixa: 'var(--ok)', media: 'var(--warn)', alta: 'var(--bad)' };
  const COR_COLOR = { correct: 'var(--ok)', incorrect: 'var(--bad)', not_applicable: 'var(--fg-muted)' };
  const cor = (r) => (estado.corDispersao === 'severidade' ? SEV_COLOR[r.severidade] : COR_COLOR[r.direction_result]);

  const W = 640, H = 320, M = { top: 12, right: 20, bottom: 30, left: 56 };
  const innerW = W - M.left - M.right, innerH = H - M.top - M.bottom;
  const tempo = (iso) => new Date(`${iso}T00:00:00Z`).getTime();
  const tempos = rows.map((r) => tempo(r.data_corte));
  const x = escalaLinear([Math.min(...tempos), Math.max(...tempos)], [0, innerW]);
  const maxAbs = Math.max(0.05, ...rows.map((r) => Math.abs(r.abnormal_return ?? 0)));
  const y = escalaLinear([-maxAbs, maxAbs], [innerH, 0]);
  const root = el('g', { transform: `translate(${M.left},${M.top})` });
  svg.appendChild(root);

  root.appendChild(el('line', { x1: 0, x2: innerW, y1: y(0), y2: y(0), stroke: 'var(--chart-ref)' }));
  [-maxAbs / 2, maxAbs / 2, maxAbs].forEach((v) => {
    root.appendChild(el('line', { x1: 0, x2: innerW, y1: y(v), y2: y(v), stroke: 'var(--chart-grid)' }));
    root.appendChild(el('text', { class: 'tick', x: -8, y: y(v), dy: '0.32em', 'text-anchor': 'end' }, `${(v * 100).toFixed(0)}%`));
  });
  ticksData(Math.min(...tempos), Math.max(...tempos), 6).forEach((data) => {
    root.appendChild(el('text', { class: 'tick', x: x(data.getTime()), y: innerH + 18, 'text-anchor': 'middle' }, rotuloMes(data)));
  });
  rows.forEach((r) => {
    if (r.abnormal_return == null) return;
    const ponto = el('circle', { cx: x(tempo(r.data_corte)), cy: y(r.abnormal_return), r: 4.5, fill: cor(r),
      'fill-opacity': 0.85, stroke: 'var(--bg)', 'stroke-width': 1 });
    ponto.style.cursor = 'pointer';
    ponto.addEventListener('mouseenter', (event) => {
      if (!tooltip) return;
      tooltip.hidden = false; tooltip.replaceChildren();
      [`${r.ticker} · ${r.data_corte}`, r.classe, `severidade ${r.severidade} · confiança ${r.confianca}`,
        `retorno anormal D+${r.horizonte_primario_dias}: ${(r.abnormal_return * 100).toFixed(2)}% (${ACERTO_LABEL[r.direction_result] || r.direction_result})`]
        .forEach((t) => { const p = document.createElement('div'); p.textContent = t; tooltip.appendChild(p); });
      const parentBox = svg.closest('.chart-box').getBoundingClientRect();
      tooltip.style.left = `${event.clientX - parentBox.left + 12}px`;
      tooltip.style.top = `${event.clientY - parentBox.top + 12}px`;
      tooltip.style.opacity = '1';
    });
    ponto.addEventListener('mouseleave', () => { if (tooltip) { tooltip.style.opacity = '0'; tooltip.hidden = true; } });
    root.appendChild(ponto);
  });
}

document.getElementById('cor-dispersao')?.addEventListener('change', (event) => {
  estado.corDispersao = event.target.value;
  desenharGraficoDispersao();
  desenharLegendaDispersao();
});

// ================= abas =================
function mostrarAba(alvo) {
  const individual = document.getElementById('view-individual');
  const anual = document.getElementById('view-anual');
  if (!individual || !anual) return;
  if (alvo !== 'individual' && alvo !== 'anual') alvo = individual ? 'individual' : 'anual';
  document.querySelectorAll('.tab').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === alvo)));
  individual.hidden = alvo !== 'individual';
  anual.hidden = alvo !== 'anual';
  history.replaceState(null, '', `#${alvo}`);
}
document.querySelectorAll('.tab').forEach((btn) => btn.addEventListener('click', () => mostrarAba(btn.dataset.tab)));

// ================= render inicial =================
desenharAchado();
desenharGraficoSeveridade();
desenharCards();
desenharTabelaCasos();
desenharDetalheCaso();
desenharTabelaEvidencias();
desenharAchadoAno();
desenharStatsAno();
desenharGraficoMensal();
desenharGraficoClasse();
desenharLegendaDispersao();
desenharGraficoDispersao();
mostrarAba(location.hash.replace('#', '') || 'individual');
"""


def _secao_individual() -> str:
    return """
  <section id="view-individual">
  <p class="eyebrow">RiskLens CVM &middot; saída do agente de análise financeira</p>
  <h1>Da evidência à análise</h1>
  <p class="finding" id="achado">—</p>

  <div class="chart-box">
    <h2 style="margin-top:0">Severidade sugerida (contextual) por caso</h2>
    <p class="section-note">Severidade é um julgamento qualitativo a partir do texto, não de um cálculo de impacto em reais — a metodologia quantitativa (fonte "quantitativa"/"mista") ainda não foi implementada.</p>
    <svg id="grafico-severidade" viewBox="0 0 640 170" role="img" aria-label="Severidade sugerida por caso"></svg>
  </div>

  <h2>Casos</h2>
  <p class="section-note">Clique num caso para ver os detalhes auditáveis abaixo.</p>
  <div class="cards" id="cards"></div>

  <h2>Comparativo</h2>
  <div class="tbl-wrap">
    <table>
      <thead>
        <tr>
          <th>Caso</th><th>Classe do evento (CVM)</th><th>Grupo</th><th>Direção</th><th>Severidade</th>
          <th>Confiança</th><th>Horizonte</th><th>Evidências</th><th>Avisos</th>
        </tr>
      </thead>
      <tbody id="tabela-casos"></tbody>
    </table>
  </div>

  <h2>Detalhe do caso selecionado</h2>
  <div class="panel" id="detalhe-caso"></div>

  <h2>Evidências citadas</h2>
  <p class="section-note">Cada afirmação da análise cita o id da evidência de onde veio — nenhum número ou data aqui foi inventado pelo modelo, só interpretado por ele.</p>
  <div class="tbl-wrap">
    <table>
      <thead><tr><th>id</th><th>Papel</th><th>Descrição (paráfrase do agente de evidências)</th></tr></thead>
      <tbody id="tabela-evidencias"></tbody>
    </table>
  </div>

  <details class="foot">
    <summary>Como este painel foi gerado</summary>
    <ul>
      <li>Cada caso vem da saída real do agente de evidências (contrato v2.1) e do agente de análise financeira (contrato v0.2 de <code>analise-financeira.md</code>), gravadas por <code>python -m agents run</code>.</li>
      <li>O campo "modelo" de cada caso é o analisador que de fato rodou — o LLM real (<code>agents/financial.py</code>) ou, na ausência de endpoint configurado, a heurística de teste (<code>analise/heuristica.py</code>, <code>heuristico-sem-llm</code>).</li>
      <li>O fluxo de decisão posterior (T01&ndash;T05: validação, avaliação contra preços históricos, entrega final, consolidado anual) é a aba "Consolidado anual" deste mesmo painel, quando gerada junto.</li>
    </ul>
  </details>
  </section>
"""


def _secao_anual() -> str:
    return """
  <section id="view-anual">
  <p class="eyebrow">RiskLens CVM &middot; consolidado anual</p>
  <h1>Como o modelo foi ao longo do ano</h1>
  <p class="finding" id="achado-ano">—</p>

  <div class="stat-row" id="stats-ano"></div>

  <div class="chart-box">
    <h2 style="margin-top:0">Acerto de direção por mês</h2>
    <p class="section-note">Entre as decisões com direção avaliável (positivo/negativo); decisões indeterminadas ou mistas não entram nesta taxa. A linha pontilhada é o acaso (50%).</p>
    <svg id="grafico-mensal" viewBox="0 0 640 220" role="img" aria-label="Taxa de acerto de direção por mês"></svg>
  </div>

  <div class="chart-box">
    <h2 style="margin-top:0">Acerto de direção por classe de evento</h2>
    <p class="section-note">Mesma taxa de acerto do gráfico mensal, agora por grupo de severidade do evento — a classificação interna de 8 grupos derivada por código a partir dos 22 códigos da CVM (<code>analise/regras.py</code>).</p>
    <svg id="grafico-classe" viewBox="0 0 640 260" role="img" aria-label="Taxa de acerto de direção por classe de evento"></svg>
  </div>

  <div class="chart-box">
    <div style="display:flex; justify-content:space-between; align-items:baseline; flex-wrap:wrap; gap:var(--gap-sm)">
      <h2 style="margin-top:0">Retorno anormal previsto por decisão, ao longo do ano</h2>
      <label style="font-size:var(--fs-caption); color:var(--fg-muted); display:flex; align-items:center; gap:.5em">
        colorir por
        <select class="cor-select" id="cor-dispersao">
          <option value="severidade">severidade sugerida</option>
          <option value="direction_result">acerto da direção</option>
        </select>
      </label>
    </div>
    <p class="section-note">Um ponto por decisão/ticker: retorno anormal do ativo frente ao Ibovespa, do fechamento anterior à data de corte até o horizonte primário sugerido.</p>
    <div class="legenda" id="legenda-dispersao"></div>
    <svg id="grafico-dispersao" viewBox="0 0 640 320" role="img" aria-label="Retorno anormal previsto por decisão ao longo do ano"></svg>
    <div class="tooltip-anual" hidden></div>
  </div>

  <details class="foot">
    <summary>Sobre os dados desta visão</summary>
    <ul>
      <li>Uma linha por decisão congelada (T01) x ticker, no horizonte primário — lida direto de <code>outputs/fluxo-decisao/decisoes/</code> e <code>outputs/fluxo-decisao/avaliacoes/</code> (T02), sem recálculo.</li>
      <li><code>abnormal_return</code> e <code>direction_result</code> são exatamente os do T02 (<code>decisao/avaliador.py</code>); nenhum número aqui é inventado pelo LLM.</li>
      <li>Regenere esta aba a qualquer momento com <code>python -m decisao painel --ano &lt;ano&gt;</code>, sem precisar rodar o modelo de novo.</li>
    </ul>
  </details>
  </section>
"""


def renderizar(*, casos: dict | None = None, decisoes_ano: list[dict] | None = None,
               titulo: str = "RiskLens CVM — Painel") -> str:
    """HTML autocontido (sem CDN, sem build) com as visões disponíveis.

    `casos`: saída de `dados_casos(...)` (visão "Caso individual"); `decisoes_ano`: saída de
    `linhas_ano(...)` (visão "Consolidado anual"). Passe ao menos um dos dois; passar os dois produz as
    duas abas na mesma página.
    """
    casos = casos or {"casos": [], "evidencias": [], "afirmacoes": [], "avisos": [], "limites": []}
    decisoes_ano = decisoes_ano or []
    tem_casos, tem_ano = bool(casos.get("casos")), bool(decisoes_ano)
    if not tem_casos and not tem_ano:
        raise ValueError("renderizar() precisa de ao menos um caso ou uma decisão anual")

    dados = {**casos, "decisoes_ano": decisoes_ano}
    corpo = []
    if tem_casos and tem_ano:
        corpo.append(
            '<div class="tabs" role="tablist">'
            '<button class="tab" type="button" data-tab="individual" role="tab" aria-selected="true">Caso individual</button>'
            '<button class="tab" type="button" data-tab="anual" role="tab" aria-selected="false">Consolidado anual</button>'
            "</div>"
        )
    if tem_casos:
        corpo.append(_secao_individual())
    if tem_ano:
        corpo.append(_secao_anual())

    script = _SCRIPT.replace("__DADOS_JSON__", json.dumps(dados, ensure_ascii=False))
    return (
        f"<!doctype html>\n<html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
        f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        f"<title>{titulo}</title><style>{_ESTILO}</style></head><body>"
        f'<div class="wrap">{"".join(corpo)}</div>'
        f"<script>{script}</script></body></html>\n"
    )


def gravar(caminho: Path, html: str) -> Path:
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(html, encoding="utf-8")
    return caminho
