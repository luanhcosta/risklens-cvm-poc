# T10 — Preparar e executar o fine-tuning

- **Status:** A FAZER
- **Prioridade:** P1
- **Dependências:** T08 concluída

## Objetivo

Ajustar o modelo local usando exemplos temporalmente válidos e feedback composto, preservando o teste histórico como referência externa imutável.

## Trabalho

- [ ] Definir qual comportamento precisa de ajuste a partir da taxonomia de erros da T08.
- [ ] Construir exemplos SFT de análise e cenários estruturados.
- [ ] Construir pares de preferência sem usar o conjunto de teste.
- [ ] Combinar qualidade factual, evidência, calibração, abstenção e resultado de mercado no feedback.
- [ ] Controlar eventos concorrentes e reduzir o peso de labels de preço causalmente ambíguos.
- [ ] Executar curva de aprendizado para definir o volume necessário de exemplos.
- [ ] Treinar adaptadores LoRA/QLoRA e registrar dataset, seed e configuração.
- [ ] Comparar modelo base e ajustado no teste congelado da T08.
- [ ] Executar revisão humana de uma amostra estratificada.

## Entregáveis

- dataset versionado e datasheet;
- pipeline de SFT e preferência;
- adaptadores e configurações reproduzíveis;
- comparação base versus ajustado;
- decisão de promoção ou descarte do modelo.

## Critérios de aceite

- Nenhum item do teste histórico aparece em treino, seleção ou ajuste de hiperparâmetro.
- O modelo ajustado melhora a métrica primária com incerteza reportada sem degradar os portões de segurança e rastreabilidade.
- A melhora não se limita a um emissor, período ou tipo de evento.
- Dataset, código, modelo base, adaptador e resultado possuem versões e hashes.
