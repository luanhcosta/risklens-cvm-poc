# T08 — Validar a orquestração com preços históricos

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T00 a T07

## Objetivo

Medir, em replay temporal, a qualidade incremental da cadeia completa e preparar uma baseline imutável para comparação com o futuro fine-tuning.

## Trabalho

- [ ] Definir cortes cronológicos de desenvolvimento e teste sem sobreposição.
- [ ] Congelar eventos, snapshots, labels, métricas e regras de exclusão.
- [ ] Mapear o início da janela ao primeiro pregão elegível após a publicação.
- [ ] Calcular retornos absolutos e anormais em 1, 5, 20 e 60 pregões.
- [ ] Sinalizar eventos concorrentes, baixa liquidez e ações corporativas.
- [ ] Executar B0, B1, B2 e B3 descritos no plano central.
- [ ] Executar ablações de agente, evidência e ferramenta.
- [ ] Medir direção, calibração, magnitude, intervalos, abstenção e rastreabilidade.
- [ ] Estimar incerteza por bootstrap ou método equivalente, respeitando dependência por emissor/data.
- [ ] Publicar relatório por período, evento, setor, liquidez e cobertura.

## Entregáveis

- harness de replay histórico;
- conjunto de teste congelado;
- resultados por execução e métricas agregadas;
- relatório de baseline, ablações, erros e limitações;
- decisão formal de entrada ou não na etapa de fine-tuning.

## Critérios de aceite

- Não existe vazamento temporal detectável.
- Os resultados são reproduzíveis a partir do snapshot e das versões registradas.
- B3 é comparado com B0, B1 e B2 no mesmo conjunto e com incerteza reportada.
- Métricas distinguem ativos sobreviventes da cobertura histórica completa.
- O relatório inclui análise dos casos em que o preço não é um bom proxy causal.
