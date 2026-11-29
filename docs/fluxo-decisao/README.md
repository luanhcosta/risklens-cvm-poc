# Fluxo de decisão e avaliação histórica

Este diretório descreve somente o fluxo posterior aos agentes de evidências e de análise financeira. Esses agentes são dependências externas a este plano e estão sendo implementados em paralelo.

O contrato vigente da análise financeira é a entrada do fluxo. A análise consome a saída do agente de evidências no contrato vigente, definido em [`poc/contratos/evidencias.md`](../../poc/contratos/evidencias.md) e implementado em [`evidencias/`](../../evidencias/); a metodologia de evidências segue esse contrato. As referências antigas da POC a gerador de cenários, motor de impacto e agente verificador não criam tarefas adicionais aqui.

## Escopo

```mermaid
flowchart TD
    E[Agente de evidências] --> A[Agente de análise financeira]
    A --> T01[T01 - Validador determinístico]
    T01 --> D[FrozenDecision]
    D --> T02[T02 - Avaliador histórico de preços]
    T02 --> R[EvaluationRecord]
    R --> T03[T03 - Entrega final]
    T03 --> F[FinalRecord]
    R --> T04[T04 - Avaliação anual do modelo]
    D --> T04
    T04 --> M[ModelEvaluationReport]
    D --> T05[T05 - Simulação de carteira]
    T05 --> P[PortfolioSimulation]
```

`FrozenDecision`, `EvaluationRecord`, `ModelEvaluationReport` e `PortfolioSimulation` são contratos produzidos pelas tasks, não novas tasks.

## Backlog

| ID | Tarefa | Prioridade | Status | Dependências | Entregável principal |
|---|---|---:|---|---|---|
| [T01](T01-validador-deterministico.md) | Validar e congelar a decisão | P0 | CONCLUÍDA | Agentes de evidências e análise financeira | `FrozenDecision` |
| [T02](T02-avaliador-historico-precos.md) | Avaliar a decisão com preços posteriores | P0 | CONCLUÍDA | T01 e séries históricas | `EvaluationRecord` |
| [T03](T03-entrega-final.md) | Consolidar a entrega auditável | P0 | CONCLUÍDA | T01 e T02 | `FinalRecord` |
| [T04](T04-avaliacao-anual-modelo.md) | Agregar métricas anuais do modelo | P0 | CONCLUÍDA | T01 e T02 | `ModelEvaluationReport` |
| [T05](T05-simulacao-carteira.md) | Simular a carteira que segue as decisões | P1 | CONCLUÍDA | T01, preços e CDI | `PortfolioSimulation` |

## Regras de integração

- `decision_id` é a chave de integração entre as três tasks.
- A decisão congelada é imutável; preços posteriores nunca podem alterar a previsão original.
- Toda saída é versionada e contém hashes de proveniência.
- `direcao = misto` ou `indeterminado` pode ser congelada, mas não recebe pontuação direcional.
- `status != ok` ou falha bloqueante no validador não produz `FrozenDecision`.
- A avaliação histórica é determinística e não utiliza LLM.
- A entrega final separa explicitamente o que era conhecido na data do evento do que foi observado depois.
- Métricas anuais sempre apresentam cobertura junto da taxa de acerto e nunca misturam versões de modelo, prompt ou política de preços.

## Como executar

### Um ano inteiro, de ponta a ponta

```bash
# evidências -> análise -> T01 -> T02 -> T03 para cada documento do ano; no fim, relatório anual (T04) e carteira (T05)
.venv/bin/python -m lote --ano 2018 --endpoint http://127.0.0.1:18081/v1 --model qwen3.5-0.8b

# amostra para testar antes do ano inteiro
.venv/bin/python -m lote --ano 2018 --limite 20 --endpoint http://127.0.0.1:18081/v1 --model qwen3.5-0.8b
```

- Seleciona os documentos `downloaded` do manifesto com data de entrega no ano, na versão mais recente de cada protocolo. Padrão: só Fato Relevante (`--categoria` repetível ou `--todas-categorias`).
- Resultados por documento em `outputs/lote/<ano>/<protocolo>_v<versao>/` e resumo em `outputs/lote/<ano>/resumo.json`.
- Rodar de novo retoma: análises gravadas são reaproveitadas, exceto as que terminaram em `falha` (`--reprocessar` refaz todas). Um erro num documento não interrompe o lote.
- Os documentos selecionados são as saídas esperadas da T04: o que não produziu saída aparece como ausente no funil.
- `--workers N` processa N documentos em paralelo; só ajuda se o `llama-server` tiver pelo menos N slots (`-np N`).
- O comando confere antes se o endpoint do LLM responde.

### Um documento por vez

```bash
# 1. cadeia de agentes: evidências -> análise
.venv/bin/python -m agents run --protocolo <PROTOCOLO> --versao 1 \
  --endpoint http://127.0.0.1:18081/v1 --model qwen3.5-0.8b --output-dir outputs/<caso>

# 2. fluxo de decisão: valida e congela (T01), avalia com os preços posteriores (T02) e consolida a entrega (T03)
.venv/bin/python -m decisao executar --dir outputs/<caso>

# 3. relatório anual agregado (T04), por ano de data_corte
.venv/bin/python -m decisao relatorio --ano 2025 [--calibracao 2024] [--esperados protocolos.txt]

# 4. simulação de carteira com R$ 100 mil seguindo as decisões do ano (T05)
.venv/bin/python -m decisao carteira --ano 2025
```

Registros append-only em `outputs/fluxo-decisao/`: `validacoes/`, `decisoes/`, `avaliacoes/`, `entregas/`, `relatorios/` (JSON + CSV), `simulacoes/` (JSON + CSVs) e `entradas/`. Implementação em [`decisao/`](../../decisao/).

## Ordem de execução

1. Implementar T01 e validar os contratos produzidos pelos agentes em construção.
2. Implementar T02 sobre os preços históricos já coletados.
3. Implementar T03 como composição dos registros anteriores, sem novos cálculos.
4. Implementar T04 como agregação determinística dos registros anuais, sem nova inferência.
