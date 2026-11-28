# T08 — Implementar cálculo determinístico de impacto

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Luan
- **Dependências:** T05, T07

## Objetivo

Aplicar cenários às posições sem usar o modelo de linguagem para operações numéricas.

## Passos

- [ ] Implementar `impacto = valor da posição × choque` com convenção explícita de sinais.
- [ ] Calcular impacto em reais e percentual do patrimônio.
- [ ] Agregar por ativo, emissor, cenário e fundo.
- [ ] Preservar entradas, fórmulas, arredondamento e versão do cálculo.
- [ ] Tratar valores ausentes e moedas incompatíveis.
- [ ] Criar testes com resultados conhecidos e propriedades matemáticas simples.

## Critérios de aceite

- Todos os resultados da T00 podem ser recalculados a partir das entradas gravadas.
- Repetições com as mesmas entradas produzem exatamente o mesmo resultado.
- O motor não aceita texto livre como entrada financeira.
