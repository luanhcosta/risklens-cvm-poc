# RiskLens CVM — planejamento do projeto

Este é o arquivo centralizador do projeto. Ele registra a arquitetura decidida, o backlog, o estado atual, as dependências, os critérios de validação e as próximas tarefas. Os detalhes executáveis ficam em [`tarefas/`](tarefas/).

## Objetivo

Construir um fluxo auditável que analise um evento publicado pela CVM usando apenas a informação disponível naquele instante, produza cenários estruturados e verificáveis e, posteriormente, compare a decisão registrada com o comportamento do preço do ativo.

A primeira entrega é uma **baseline da orquestração**, sem fine-tuning. O fine-tuning só começa depois que o replay histórico, as métricas e o conjunto de teste temporal estiverem congelados.

## Decisão sobre os agentes

Os três agentes definidos são suficientes para a primeira versão. Não será criado outro agente até que a avaliação mostre uma lacuna que não possa ser resolvida por contrato, ferramenta ou regra determinística.

| Componente | Responsabilidade | Saída principal |
|---|---|---|
| Agente de análise financeira | Interpretar o evento, relacionar evidências e formular hipóteses causais | Hipóteses, ativos/fatores afetados, direção, horizonte, confiança, incertezas e evidências |
| Gerador de cenários | Converter hipóteses aprovadas em parâmetros comparáveis e calculáveis | Cenários por ativo e horizonte, faixas de retorno, probabilidades, premissas e método |
| Agente verificador | Conferir fontes, datas, unidades, premissas, consistência e cálculos | Aprovação, avisos, bloqueios e etapa que deve ser refeita |

O agente verificador não reescreve silenciosamente a análise. Quando houver uma falha, ele devolve um diagnóstico estruturado ao orquestrador, que encaminha a execução para a etapa responsável e limita o número de tentativas.

## Componentes que não são agentes

- **Camada temporal de dados e evidências:** entrega somente dados publicados até `as_of`.
- **Ferramentas determinísticas:** calculam indicadores, exposição, retornos, benchmarks e resultados financeiros.
- **Orquestrador:** controla estados, contratos, tentativas, persistência e falhas.
- **Avaliador histórico:** abre os preços posteriores somente depois de a decisão estar congelada.
- **Registro de execução:** preserva entradas, saídas, versões, configuração, duração, hashes e custos.

Coleta, cálculos e controle do fluxo não devem depender do comportamento probabilístico de um modelo de linguagem.

## Fluxo alvo

```mermaid
flowchart LR
    E[Evento e data de corte] --> D[Dados e evidências point-in-time]
    D --> A[Agente de análise financeira]
    A --> S[Gerador de cenários]
    S --> V[Agente verificador]
    V -->|aprovado| F[Decisão congelada]
    V -->|corrigir, com limite| A
    V -->|corrigir cenário| S
    F --> H[Avaliador histórico]
    P[Preços posteriores ao evento] --> H
    H --> M[Métricas e comparação com baselines]
```

Os preços posteriores ao evento entram apenas no avaliador. Eles nunca aparecem no contexto dos agentes durante o replay.

## Contrato mínimo da decisão

Cada decisão final precisa ser JSON validável e conter, no mínimo:

- `run_id`, `event_id`, `as_of`, `issuer_id` e `asset_id`;
- tipo e resumo do evento;
- hipóteses e cadeia causal;
- referências das evidências utilizadas;
- cenários `favoravel`, `base` e `adverso`, com probabilidade explícita;
- direção, estimativa central e intervalo de retorno para 1, 5, 20 e 60 pregões;
- confiança, premissas, incertezas e possibilidade de abstenção;
- resultado da verificação;
- versões dos schemas, regras, prompts, modelo e fontes.

Essa decisão representa uma hipótese de pesquisa para avaliação histórica, não uma recomendação de compra ou venda.

## Universos de dados

O projeto mantém dois universos com finalidades diferentes:

1. **`operacional_ativo`:** papéis negociados recentemente e companhias correspondentes. É adequado para a operação corrente e para validar a integração inicial.
2. **`avaliacao_historica`:** universo reconstruído em cada data, incluindo deslistados, incorporações e mudanças de código. É necessário para medir desempenho histórico sem selecionar apenas as empresas que sobreviveram.

Em 28/11/2026, o universo bruto descoberto tinha 1.168 códigos e o Yahoo fornecia histórico para 416 papéis ativos, que cobriam 99,8% do valor do CDA mais recente. Essa cobertura recente não elimina o viés de sobrevivência: a avaliação histórica completa depende da série oficial da B3 obtida por canal autorizado.

## Definição de pronto da primeira etapa

A baseline estará pronta quando:

1. um conjunto de eventos passados puder ser reexecutado com uma data de corte imutável;
2. todas as entradas dos agentes respeitarem o tempo de publicação;
3. os três agentes produzirem e verificarem o contrato de decisão;
4. cada afirmação aprovada apontar para uma evidência recuperável;
5. a decisão for congelada antes da abertura dos preços futuros;
6. o avaliador calcular retornos absolutos e anormais em 1, 5, 20 e 60 pregões;
7. a solução completa for comparada com baselines e versões sem cada etapa;
8. resultados, falhas e limitações puderem ser reproduzidos na infraestrutura PGX;
9. o conjunto de teste temporal for congelado antes de qualquer fine-tuning.

## Backlog

Legenda: `CONCLUÍDA`, `EM ANDAMENTO`, `PRÓXIMA`, `A FAZER` e `BLOQUEADA`.

| ID | Tarefa | Prioridade | Status | Dependências |
|---|---|---:|---|---|
| [T00](tarefas/T00-fundacao-dados-temporais.md) | Completar e qualificar a fundação de dados temporais | P0 | EM ANDAMENTO | — |
| [T01](tarefas/T01-modelo-dados-contratos.md) | Definir modelo temporal e contratos versionados | P0 | PRÓXIMA | T00 parcial |
| [T02](tarefas/T02-corpus-eventos-evidencias.md) | Construir corpus de eventos e evidências | P0 | PRÓXIMA | T00, T01 |
| [T03](tarefas/T03-ferramentas-deterministicas.md) | Implementar recuperação e cálculos determinísticos | P0 | A FAZER | T00, T01 |
| [T04](tarefas/T04-agente-analise-financeira.md) | Implementar o agente de análise financeira | P0 | A FAZER | T02, T03 |
| [T05](tarefas/T05-gerador-cenarios.md) | Implementar o gerador de cenários | P0 | A FAZER | T01, T03, T04 |
| [T06](tarefas/T06-agente-verificador.md) | Implementar o agente verificador e as regras duras | P0 | A FAZER | T01, T03–T05 |
| [T07](tarefas/T07-orquestracao-observabilidade.md) | Orquestrar os agentes e registrar as execuções | P0 | A FAZER | T04–T06 |
| [T08](tarefas/T08-avaliacao-historica.md) | Validar a orquestração com preços históricos | P0 | A FAZER | T00–T07 |
| [T09](tarefas/T09-api-runtime-pgx.md) | Expor a API e consolidar o runtime na PGX | P1 | A FAZER | T07, T08 parcial |
| [T10](tarefas/T10-fine-tuning.md) | Preparar e executar o fine-tuning | P1 | A FAZER | T08 concluída |

## Caminho crítico

```mermaid
flowchart LR
    T00[Dados temporais] --> T01[Modelo e contratos]
    T01 --> T02[Corpus de eventos]
    T01 --> T03[Ferramentas]
    T02 --> T04[Análise financeira]
    T03 --> T04
    T04 --> T05[Cenários]
    T05 --> T06[Verificação]
    T06 --> T07[Orquestração]
    T07 --> T08[Avaliação histórica]
    T08 --> T10[Fine-tuning]
    T07 --> T09[API e PGX]
```

## Como validar a orquestração

### Replay temporal

- selecionar eventos com timestamp, emissor e ativo resolvidos;
- reconstruir o contexto disponível em `as_of`;
- quando não houver horário confiável, considerar o próximo pregão como início da janela;
- executar a cadeia e congelar a decisão;
- abrir preços posteriores e calcular o resultado observado;
- usar Ibovespa e, quando disponível, benchmark setorial para retorno anormal;
- separar treino, desenvolvimento e teste por tempo, sem sorteio aleatório.

### Baselines e ablações

| Código | Execução | O que mede |
|---|---|---|
| B0 | retorno neutro/sem mudança | dificuldade mínima do problema |
| B1 | média histórica por tipo de evento, sem LLM | valor de uma regra estatística simples |
| B2 | análise financeira + cenários, sem verificador | contribuição do verificador |
| B3 | cadeia completa com os três agentes | resultado principal da orquestração |

Também serão executadas ablações de evidência, ferramentas e memória de estado. A cadeia só será considerada útil se superar os baselines no teste temporal e mantiver rastreabilidade e validade temporal.

### Métricas

- acurácia balanceada e F1 para direção positiva, neutra ou negativa;
- Brier score e calibração das probabilidades;
- erro da estimativa central e cobertura dos intervalos de retorno;
- retorno anormal acumulado por horizonte e tipo de evento;
- cobertura versus taxa de abstenção;
- taxa de afirmações com evidência resolvível;
- bloqueios corretos, falsos bloqueios e falhas não detectadas pelo verificador;
- sucesso ponta a ponta, tentativas, latência e custo por execução;
- estabilidade entre repetições e versões.

### Portões obrigatórios

- zero uso de documento, indicador ou preço publicado depois de `as_of`;
- zero erro nos cálculos determinísticos cobertos por testes;
- 100% das decisões aprovadas válidas no schema;
- 100% das evidências citadas em decisões aprovadas localizáveis na fonte;
- conjunto de teste sem contato com prompts, regras, seleção de exemplos ou fine-tuning;
- resultado de B3 comparado com B0, B1 e B2, com incerteza estatística reportada;
- limitações de cobertura e viés de sobrevivência apresentadas junto às métricas.

## Fine-tuning: somente na etapa seguinte

O comportamento posterior do preço é um sinal atrasado e ruidoso, não uma verdade isolada sobre a qualidade da análise. Juros, mercado, setor e notícias concorrentes podem explicar parte do movimento. Por isso, o dataset de fine-tuning combinará:

- qualidade e rastreabilidade da hipótese;
- validade temporal;
- consistência dos cenários;
- calibração e abstenção;
- retorno absoluto e anormal observado;
- revisão humana em uma amostra estratificada.

A primeira candidata a ajuste é a produção estruturada de análise e cenários. O verificador permanecerá híbrido: regras duras determinísticas mais julgamento do modelo. A avaliação T08 não será alterada para favorecer o modelo ajustado.

## Próximas tarefas

1. **T00:** concluir a carga em andamento e emitir relatório de cobertura, falhas e volumes para os dois universos.
2. **T01:** congelar os schemas de evento, evidência, hipótese, cenário, verificação, decisão e resultado.
3. **T02:** criar uma amostra pequena, mas temporalmente correta, de eventos rotulados para o primeiro replay.
4. **T03:** implementar o adaptador point-in-time e os cálculos de retorno/benchmark antes de ligar modelos.
5. **T04–T07:** construir os três agentes e a máquina de estados usando contratos simulados antes do corpus completo.
6. **T08:** executar a baseline, as ablações e a avaliação temporal; só então liberar T10.

## Riscos e decisões pendentes

- A série oficial da B3 e os papéis deslistados são necessários para uma avaliação histórica representativa.
- Eventos precisam de horário de publicação ou de uma regra conservadora para evitar olhar o pregão errado.
- Ticker, CNPJ, código CVM e sucessões societárias exigem validade temporal.
- O IPE pode conter duplicatas, retificações, PDFs digitalizados e documentos sem texto extraível.
- O movimento de preço não identifica sozinho causalidade; eventos simultâneos devem ser sinalizados ou excluídos.
- Cenários e probabilidades precisam ser calibrados por tipo de evento e horizonte.
- A cadeia deve poder se abster quando evidência ou cobertura forem insuficientes.

## Fora do escopo da primeira baseline

- recomendação de compra, venda ou alocação;
- negociação automática;
- novo agente sem evidência de necessidade na avaliação;
- interface conversacional completa;
- VaR e Expected Shortfall;
- fine-tuning antes do congelamento do teste temporal.

## Regras de atualização

- Atualize primeiro o arquivo da tarefa e depois a tabela deste documento.
- Uma tarefa só vira `CONCLUÍDA` quando todos os critérios de aceite forem atendidos.
- Toda execução deve registrar versão de dados, schema, código, modelo, prompt e configuração.
- Mudanças em métrica, corte temporal ou conjunto de teste devem ser registradas antes da execução afetada.
- Novas tarefas devem declarar objetivo, entregáveis, dependências e critérios de aceite.
