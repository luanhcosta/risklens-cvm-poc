# T00 — Completar e qualificar a fundação de dados temporais

- **Status:** EM ANDAMENTO
- **Prioridade:** P0
- **Dependências:** nenhuma

## Objetivo

Concluir a coleta em andamento e produzir uma fundação reiniciável, incremental e auditável para operação corrente e replay histórico sem vazamento temporal.

## Estado inicial

- O motor já descobre períodos de CVM, BCB e mercado sem manter os antigos cortes manuais da POC.
- O universo bruto observado possui 1.168 códigos; o Yahoo entrega histórico para 416 papéis ativos.
- Os ativos cobrem 99,8% do valor do CDA mais recente observado.
- O filtro `--active-only` reduz o conteúdo integral do IPE às companhias ativas.
- A série oficial da B3 e a cobertura de deslistados continuam pendentes.

## Trabalho

- [ ] Concluir a carga e registrar duração, volume, falhas e tentativas por fonte.
- [ ] Emitir manifesto e checksum para cada artefato usado.
- [ ] Materializar o universo `operacional_ativo`.
- [ ] Reconstruir o universo `avaliacao_historica` com validade por data.
- [ ] Obter a série oficial da B3 por canal autorizado ou registrar formalmente o bloqueio.
- [ ] Incluir mudanças de ticker, deslistagens, incorporações e demais sucessões conhecidas.
- [ ] Definir snapshots imutáveis de dados para cada rodada de avaliação.
- [ ] Implantar atualização incremental, métricas de cobertura e alertas de falha.

## Entregáveis

- relatório de cobertura e qualidade por fonte e período;
- manifests, hashes e logs de falha;
- tabelas dos dois universos com validade temporal;
- snapshot versionado da primeira avaliação;
- política de atualização e retenção.

## Critérios de aceite

- Toda ausência é distinguida entre indisponibilidade da fonte, falha de coleta e filtro deliberado.
- A reexecução não duplica nem corrompe arquivos existentes.
- Um evento histórico pode resolver o emissor e o papel válido naquela data.
- A cobertura de preços por ano e por tipo de evento está quantificada.
- Resultados baseados apenas em ativos sobreviventes são identificados explicitamente.
