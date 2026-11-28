# T13 — Validar cálculos, cobertura e ausência de vazamento temporal

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Equipe
- **Dependências:** T08, T09, T10, T11, T12

## Objetivo

Medir se a POC é rápida, quantitativamente correta, fundamentada e temporalmente válida.

## Passos

- [ ] Criar casos com resposta conhecida para exposição e impacto.
- [ ] Reexecutar evento passado usando somente dados disponíveis na data.
- [ ] Medir tempo entre entrada do documento e alerta completo.
- [ ] Medir erro dos cálculos e cobertura de fundos expostos.
- [ ] Medir percentual de afirmações sustentadas por evidência.
- [ ] Registrar avaliação humana de clareza e utilidade.
- [ ] Testar estabilidade em repetições idênticas.

## Critérios de aceite

- Cálculos determinísticos têm erro zero nos casos conhecidos.
- Nenhum teste temporal usa publicação ou preço futuro indevido.
- Métricas e limitações são apresentadas junto da demonstração.
