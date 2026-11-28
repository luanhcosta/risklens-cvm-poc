# T07 — Definir contrato e gerar cenários limitados

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Helena + Luan
- **Dependências:** T06, T09

## Objetivo

Converter a hipótese de risco em parâmetros seguros e calculáveis, separados do texto gerado pela IA.

## Passos

- [ ] Definir schema: ativo, direção, horizonte, choque, severidade, método e evidências.
- [ ] Implementar cenários paramétricos de referência, como 3%, 7% e 12%.
- [ ] Permitir calibração histórica quando houver amostra válida.
- [ ] Limitar sugestões da IA a faixas configuradas.
- [ ] Rejeitar magnitude sem faixa ou sustentação histórica.
- [ ] Registrar versão das regras e premissas.

## Critérios de aceite

- Três cenários válidos são produzidos para o caso da T00.
- A mesma entrada e configuração geram os mesmos parâmetros.
- Campos ausentes, choques fora da faixa e direção ambígua são rejeitados.
