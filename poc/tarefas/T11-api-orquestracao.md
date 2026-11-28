# T11 — Orquestrar o fluxo e expor uma API

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Augusto + Helena
- **Dependências:** T05, T06, T07, T08, T09, T10

## Objetivo

Integrar os componentes em um fluxo observável, com contratos estáveis e persistência dos resultados.

## Passos

- [ ] Definir estados do processamento: recebido, analisado, calculado, verificado e falhou.
- [ ] Expor endpoints para iniciar análise, consultar alerta e recalcular cenário.
- [ ] Orquestrar componentes sem esconder falhas.
- [ ] Persistir entradas, saídas, logs, duração e versões.
- [ ] Implementar idempotência e identificador único por execução.
- [ ] Criar teste de integração do caso demonstrativo.

## Critérios de aceite

- Uma chamada executa o caso da T00 até um alerta verificado.
- O recálculo altera somente a premissa escolhida.
- Falhas apresentam etapa, causa e dados suficientes para diagnóstico.
