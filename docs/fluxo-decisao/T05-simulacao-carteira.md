# T05 - Simular a carteira que segue as decisões do ano

- **Status:** CONCLUÍDA (implementação inicial em [`decisao/carteira.py`](../../decisao/carteira.py))
- **Prioridade:** P1
- **Dependências:** T01, preços ajustados com abertura e volume, série diária do CDI
- **Consome:** `FrozenDecision`
- **Produz:** `PortfolioSimulation`
- **Consumidor:** API, interface e comparação de modelos

## Objetivo

Responder quanto valeria seguir as previsões na prática: partindo de R$ 100.000 em caixa, operar cada decisão direcional congelada e medir o patrimônio no fim do ano.

A T04 mede se a direção acertou; a T05 mede o valor econômico. É uma simulação de pesquisa, não recomendação de investimento.

## Regras

| Regra | Padrão |
|---|---|
| Patrimônio inicial | R$ 100.000 em caixa, rendendo CDI |
| `positivo` | compra |
| `negativo` | venda a descoberto (só nas carteiras de compra e venda) |
| `misto` / `indeterminado` | não opera |
| Entrada | abertura do primeiro pregão depois de `data_corte` |
| Saída | fechamento do pregão do horizonte principal congelado (D+h) ou último pregão do ano |
| Tamanho | % do patrimônio no momento da entrada: 6% (peso igual) ou 10/6/3% (confiança alta/média/baixa) |
| Limites | exposição bruta até 100% do patrimônio; compra limitada ao caixa |
| Quantidade | fracionária: os preços ajustados (proventos, desdobramentos e grupamentos) não são os negociados na época |
| Vários tickers no mesmo evento | uma posição, no mais líquido nos 20 pregões até `data_corte` |
| Novo sinal no mesmo ticker | mesma direção renova o prazo; direção oposta encerra e inverte |
| Custos | 0,10% por operação; aluguel de 3% a.a. nas vendas a descoberto |

**Entrada na abertura do dia seguinte:** a T02 mede o retorno desde o fechamento anterior a `data_corte`, o que é correto para avaliar a previsão, mas não é operável: ninguém compra no fechamento de ontem sabendo da notícia de hoje. Como o IPE não informa a hora, a simulação só entra depois. A diferença entre T02 e T05 mostra quanto do acerto estava na reação do próprio dia do evento.

**Pesos pela confiança:** a confiança é uma autoavaliação do LLM, ainda não calibrada. Os pesos (10/6/3%) foram fixados antes de rodar qualquer ano completo e não devem ser ajustados olhando o resultado do mesmo ano. A comparação entre peso igual e peso pela confiança mostra se a confiança agrega valor.

## Estratégias simuladas

| Estratégia | Sinal | Modo | Tamanho |
|---|---|---|---|
| `modelo_compra_peso_igual` | modelo | só compra | 6% |
| `modelo_compra_peso_confianca` | modelo | só compra | 10/6/3% |
| `modelo_compra_venda_peso_igual` | modelo | compra e venda | 6% |
| `modelo_compra_venda_peso_confianca` | modelo | compra e venda | 10/6/3% |
| `baseline_comprar_todo_evento` | compra toda decisão congelada, inclusive abstenções | só compra | 6% |
| `baseline_sorteio` | direção sorteada com semente fixa por decisão | compra e venda | 6% |

Referências: Ibovespa comprado e mantido e CDI, do fechamento anterior ao primeiro pregão até o último pregão do ano.

## Métricas

Patrimônio final, retorno no ano, excesso sobre CDI e Ibovespa, volatilidade anual, Sharpe sobre o CDI, maior perda do pico ao fundo, exposição média, dias com posição, número de operações, taxa de operações com lucro, custos totais, maiores ganhos e perdas, e sinais executados, renovados e ignorados (com o motivo).

## Execução

```bash
.venv/bin/python -m decisao carteira --ano 2016 [--capital 100000] [--custo 0.001] [--aluguel 0.03] [--seed 42]
```

O `python -m lote --ano <ano>` roda a simulação no fim, depois do relatório anual. Registros append-only em `outputs/fluxo-decisao/simulacoes/`: `<simulation_id>.json`, `-operacoes.csv` (uma linha por operação) e `-patrimonio.csv` (patrimônio diário de cada estratégia).

## Decisões de implementação

- **Decisões usadas:** congeladas com `data_corte` no ano, a versão mais recente por documento. Modelos ou prompts diferentes geram simulações separadas.
- **Preços:** marcação e saída pelo `Adj Close`; entrada pela abertura ajustada (`Open × Adj Close / Close`), na mesma escala e com proventos incorporados.
- **Ordem dentro do dia:** entradas na abertura (dimensionadas pelo patrimônio do fechamento anterior), marcação no fechamento, aluguel das vendas a descoberto, saídas no fechamento, rendimento do CDI sobre o caixa.
- **Venda a descoberto:** o valor da venda não entra no caixa nem rende CDI (conservador); o resultado é a diferença entre entrada e saída, menos custos e aluguel.
- **Ativo sem negociação no dia:** marcado pelo último preço conhecido; se faltar o fechamento na saída, sai pelo último preço e registra aviso.
- **Quantidade fracionária:** com preços ajustados, uma ação que passou por grupamentos aparece com preço histórico muito alto (PDGR3 em 2016: cerca de R$ 40 milhões ajustados), e a regra de quantidade inteira a excluiria. Só o valor alocado importa.
- **Sharpe:** calculado sobre o patrimônio sem arredondamento; indefinido quando a carteira só rendeu CDI.
- **Sinal sem entrada no ano** (por exemplo, `data_corte` no último pregão): ignorado com o motivo `entrada_fora_do_ano`.

## Limitações

- O universo só tem empresas ativas hoje (viés de sobrevivência), o que tende a inflar o resultado.
- Liquidez histórica e impacto de mercado não são modelados além do custo fixo; papéis pouco negociados teriam derrapagem maior.
- Um único ano com poucas operações é sensível a um ou dois resultados.
- O valor da venda a descoberto não rende juros, e a margem exigida pela B3 não é modelada.

## Critérios de aceite

- Nenhuma operação usa preço anterior à entrada ou posterior à saída declarada.
- Mesmas decisões, preços, CDI e configuração produzem o mesmo `simulation_id` e o mesmo conteúdo.
- Toda operação é rastreável até o `decision_id` e o protocolo de origem.
- O resultado é sempre apresentado ao lado do Ibovespa, do CDI e dos baselines.
- A simulação não usa LLM, GPU ou rede.
