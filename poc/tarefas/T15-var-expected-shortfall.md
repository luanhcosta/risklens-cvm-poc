# T15 — Adicionar VaR e Expected Shortfall

- **Status:** OPCIONAL
- **Prioridade:** P2
- **Responsável sugerido:** Luan
- **Dependências:** T02, T05, T09

## Objetivo

Complementar o impacto direto com métricas agregadas de perda histórica, sem bloquear a POC principal.

## Passos

- [ ] Definir horizonte, janela histórica e níveis de confiança.
- [ ] Construir retornos da carteira com tratamento de pesos e dados ausentes.
- [ ] Implementar VaR histórico e Expected Shortfall.
- [ ] Criar testes conhecidos e análise de sensibilidade.
- [ ] Documentar limitações, cobertura e exceções.

## Critérios de aceite

- Resultados são reproduzíveis e acompanhados de parâmetros.
- Casos sintéticos conhecidos passam nos testes.
- A interface deixa claro que as métricas são históricas e não previsões.

## Regra de escopo

Não iniciar esta tarefa enquanto o fluxo T00–T13 não estiver demonstrável.
