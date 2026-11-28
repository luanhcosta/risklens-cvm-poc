# T05 — Calcular exposição e concentração dos fundos

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Luan
- **Dependências:** T02

## Objetivo

Responder quais fundos estavam expostos ao emissor e qual parcela conhecida do patrimônio estava em risco na data escolhida.

## Passos

- [ ] Selecionar a última competência pública disponível até a data de corte.
- [ ] Agregar posições por ativo, emissor e fundo.
- [ ] Relacionar posição ao patrimônio válido do fundo.
- [ ] Calcular valor da posição, percentual do patrimônio e concentração.
- [ ] Ordenar os fundos mais expostos.
- [ ] Sinalizar posição defasada, patrimônio ausente e moeda diferente.
- [ ] Criar testes de reconciliação com o CDA bruto.

## Entregáveis

- Função ou serviço determinístico de exposição.
- Tabela de exposição do caso demonstrativo.
- Testes unitários e relatório de exceções.

## Critérios de aceite

- Os fundos esperados da T00 são identificados.
- Valor e percentual do patrimônio podem ser recalculados manualmente.
- A resposta sempre mostra competência e defasagem da carteira.
