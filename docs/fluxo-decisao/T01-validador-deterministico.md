# T01 - Implementar validador determinístico e congelamento da decisão

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** agente de evidências, agente de análise financeira, taxonomia de eventos, universo ativo e indicadores T04 quando utilizados
- **Produz:** `ValidationReport` e `FrozenDecision`
- **Consumidor:** T02

## Objetivo

Validar a saída do agente de análise financeira contra os dados de origem e, quando válida e acionável, produzir uma decisão imutável para avaliação histórica.

## Entradas

- contrato vigente do agente de análise financeira ([`analise-financeira.md`](../../analise-financeira.md) e [`analise_financeira.schema.json`](../../poc/contratos/analise_financeira.schema.json)), conferido com `analise.contrato.validar`;
- saída do agente de evidências no contrato v2.0 ([`poc/contratos/evidencias.md`](../../poc/contratos/evidencias.md));
- `taxonomia_evento.json` na versão informada pelo evento;
- universo de ativos vigente em `data_corte`;
- indicadores T04 citados em `severidade_base`;
- configuração de benchmark e horizontes de avaliação.

## Implementação

- [ ] Validar schema, tipos, enums, datas e campos obrigatórios.
- [ ] Comparar `documento_ref` com o documento recebido do agente de evidências.
- [ ] Garantir que `evento.classe` seja pass-through de `evento_classe.codigos`.
- [ ] Recalcular `grupo_severidade` e `grupos_secundarios` com `analise.regras.grupo_severidade`.
- [ ] Confirmar que todas as referências `ev{n}` existem nas evidências e recuperar os `segmentos[].trecho` literais de cada evidência citada na saída do agente de evidências.
- [ ] Confirmar que os tickers pertencem a `ativos_candidatos` e estavam vigentes em `data_corte`.
- [ ] Validar a coerência de `severidade_base.fonte` e `severidade_base.razao`.
- [ ] Recalcular `severidade_base.razao.valor` quando a fonte for quantitativa ou mista.
- [ ] Conferir que `avisos_herdados` e limites derivados correspondem à entrada de evidências.
- [ ] Classificar ocorrências em erros bloqueantes e avisos.
- [ ] Gerar `analysis_sha256` sobre a análise normalizada.
- [ ] Gerar `decision_id` de forma idempotente.
- [ ] Persistir o registro como append-only.

## Regras de encaminhamento

| Condição | Resultado |
|---|---|
| `status = ok` e nenhuma falha bloqueante | Produz `FrozenDecision` |
| `status = evidencia_insuficiente` | Produz somente `ValidationReport` não acionável |
| `status = evento_nao_reconhecido` | Produz somente `ValidationReport` não acionável |
| Referência inexistente, classe divergente, ticker inválido ou razão incorreta | Produz `ValidationReport` inválido |
| `direcao = positivo` ou `negativo` | Decisão congelada avaliável direcionalmente |
| `direcao = misto` ou `indeterminado` | Decisão congelada sem pontuação direcional |

## Contrato mínimo de saída

```json
{
  "schema_version": "1.0",
  "decision_id": "dec_...",
  "status": "frozen",
  "frozen_at": "2026-11-28T15:00:00Z",
  "documento_ref": {
    "protocolo": "...",
    "versao": 1,
    "sha256": "..."
  },
  "data_corte": "2025-02-10",
  "ativos": ["CSAN3"],
  "evento": {
    "classe": ["outro"],
    "taxonomia": "cvm44_art2/1.0",
    "grupo_severidade": "outro"
  },
  "decision": {
    "direcao": "indeterminado",
    "severidade": "baixa",
    "confianca": "media",
    "horizonte_primario_dias": 5,
    "avaliavel_direcionalmente": false
  },
  "evidencias": ["ev1", "ev2"],
  "evaluation_plan": {
    "horizontes_dias": [1, 5, 20, 60],
    "horizonte_primario_dias": 5,
    "benchmark": "^BVSP",
    "tipo_preco": "adjusted_close"
  },
  "provenance": {
    "analysis_sha256": "...",
    "prompt_hash": "...",
    "modelo": "..."
  }
}
```

## Critérios de aceite

- Nenhuma evidência inexistente chega ao registro congelado.
- Nenhum ticker fora do universo ativo é aceito.
- Nenhuma razão quantitativa incorreta é aceita.
- Reprocessar a mesma entrada produz o mesmo `decision_id`.
- Uma decisão congelada não pode ser sobrescrita.
- Mudança legítima na análise cria nova versão e preserva a anterior.
- O `FrozenDecision` contém tudo que a T02 precisa sem consultar novamente o LLM.

