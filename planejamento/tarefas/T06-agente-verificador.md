# T06 — Implementar o agente verificador e as regras duras

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T01, T03, T04, T05

## Objetivo

Impedir a publicação de decisões inconsistentes e produzir uma trilha que permita reconstruir o resultado.

## Trabalho

- [ ] Separar verificações determinísticas de verificações semânticas.
- [ ] Validar schemas, tipos, datas, unidades, moedas, sinais e intervalos.
- [ ] Resolver cada referência de evidência e confirmar disponibilidade temporal.
- [ ] Conferir coerência entre evento, hipótese, direção e cenários.
- [ ] Recalcular amostras de indicadores e resultados sem usar a resposta do agente.
- [ ] Classificar achados como aviso ou bloqueio.
- [ ] Indicar a etapa responsável e motivo do retorno.
- [ ] Medir falhas detectadas, não detectadas e falsos bloqueios em casos injetados.

## Entregáveis

- agente verificador;
- conjunto de regras duras;
- contrato de verificação;
- biblioteca de falhas injetadas e relatório de desempenho.

## Critérios de aceite

- Evidência ausente, dado futuro, unidade incompatível ou cálculo adulterado bloqueiam a decisão.
- O verificador não corrige conteúdo substantivo de forma silenciosa.
- Cada bloqueio informa regra, evidência e etapa responsável.
- Uma decisão aprovada pode ser reconstruída sem consultar a conversa original dos agentes.
