# T10 — Verificar alerta e montar trilha de auditoria

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Helena + Luan
- **Dependências:** T03, T05, T07, T08

## Objetivo

Bloquear alertas inconsistentes e permitir reconstruir conclusões, premissas e cálculos.

## Passos

- [ ] Validar schema, tipos, unidades, moedas e intervalos.
- [ ] Confirmar que cada afirmação possui evidência válida.
- [ ] Conferir datas contra a data de corte e detectar vazamento temporal.
- [ ] Recalcular amostras do impacto independentemente.
- [ ] Conferir competência da carteira e patrimônio usado.
- [ ] Classificar falhas como bloqueantes ou avisos.
- [ ] Gerar pacote de auditoria com hashes e versões.

## Critérios de aceite

- Um alerta válido passa por todas as verificações do caso da T00.
- Evidência ausente, data futura ou cálculo adulterado bloqueiam a saída.
- O pacote permite reconstruir o alerta sem consultar a resposta original da IA.
