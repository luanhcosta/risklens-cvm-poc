# T09 — Calibrar choques com histórico de mercado

- **Status:** A FAZER
- **Prioridade:** P1
- **Responsável sugerido:** Luan
- **Dependências:** T00, T01, T02

## Objetivo

Medir a reação histórica do ativo e do Ibovespa em torno de eventos comparáveis para informar, sem prever, as magnitudes dos cenários.

## Passos

- [ ] Definir janelas anteriores e posteriores ao evento.
- [ ] Calcular retornos do ativo e do Ibovespa.
- [ ] Calcular retorno anormal simples, volatilidade e pior retorno da janela.
- [ ] Calcular mediana e faixas quando houver eventos comparáveis suficientes.
- [ ] Ajustar datas sem pregão de forma documentada.
- [ ] Impedir o uso de preços posteriores no momento da geração histórica do cenário.
- [ ] Exibir tamanho da amostra e limitações.

## Critérios de aceite

- O estudo do caso da T00 é reproduzível a partir dos CSVs de mercado.
- Datas, benchmark, janela e método aparecem no resultado.
- Amostra insuficiente produz aviso e mantém o cenário paramétrico.
