# T05 — Implementar o gerador de cenários

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T01, T03, T04

## Objetivo

Converter hipóteses financeiras em cenários estruturados, limitados e comparáveis com resultados de mercado.

## Trabalho

- [ ] Definir cenários favorável, base e adverso com probabilidades que somam um.
- [ ] Produzir direção, estimativa central e intervalo para 1, 5, 20 e 60 pregões.
- [ ] Vincular cada parâmetro à hipótese, método e evidência que o sustentam.
- [ ] Usar apenas distribuições históricas disponíveis antes de `as_of`.
- [ ] Aplicar limites por ativo, volatilidade, liquidez e tipo de evento.
- [ ] Rejeitar direção ambígua, faixa invertida, probabilidade inválida ou magnitude sem método.
- [ ] Registrar premissas, confiança e condição de abstenção.
- [ ] Criar baseline determinística para comparação.

## Entregáveis

- implementação do gerador;
- schema e regras de validação;
- configuração de limites;
- testes de consistência e casos extremos.

## Critérios de aceite

- Todos os cenários são calculáveis e comparáveis com retornos observados.
- Probabilidades, faixas, unidades e horizontes são válidos.
- Nenhum preço posterior ao evento participa da geração.
- Entradas insuficientes ou fora dos limites geram abstenção ou bloqueio explícito.
