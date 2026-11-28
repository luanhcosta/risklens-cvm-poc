# RiskLens CVM — plano central

Este é o arquivo centralizador do projeto, preservando o backlog que nasceu na prova de conceito. Ele resume o estado atual, o que falta e a ordem recomendada de execução. Os detalhes e critérios de aceite ficam em [`tarefas/`](tarefas/).

## Objetivo da POC

Demonstrar um fluxo auditável que recebe um documento real da CVM, identifica um evento, recupera evidências, encontra fundos expostos, cria três cenários limitados e calcula o impacto em reais e como percentual do patrimônio. O usuário deve conseguir alterar uma premissa e obter o recálculo sem transformar o sistema em recomendador de compra ou venda.

## Definição de pronto

A POC estará demonstrável quando executar, para um caso real e congelado:

1. entrada de um documento da CVM;
2. detecção e classificação do evento;
3. evidências rastreáveis até documento, trecho e data;
4. identificação dos fundos expostos com data da posição;
5. três cenários estruturados: leve, moderado e severo;
6. impacto por ativo e fundo em reais e percentual do patrimônio;
7. verificação automática de fontes, datas, unidades, premissas e cálculo;
8. alteração de uma premissa e recálculo comparável;
9. medição de tempo, correção quantitativa, cobertura e fundamentação.

## Estado atual

**Em andamento:** expansão da fundação de dados da POC para a base histórica completa do projeto real. O coletor agora descobre automaticamente todos os anos e competências publicados, e há rotinas próprias para o conteúdo integral do IPE e o universo histórico de tickers.

**Análise exploratória:** a estrutura, o conteúdo, a cobertura e as limitações de cada fonte estão documentados em [`../analises/analise_inicial_dados.md`](../analises/analise_inicial_dados.md).

**Ainda não existe:** camada normalizada, resolução temporal de entidades, corpus documental, motores de exposição e impacto, agentes, API, interface e avaliação de ponta a ponta.

**Decisão de transição:** Yahoo Finance continua como complemento operacional. Para o projeto real, a série oficial da B3 permanece pendente e deve ser obtida pelos canais e condições permitidos pela B3.

## Backlog

Legenda: `CONCLUÍDA`, `EM ANDAMENTO`, `PRÓXIMA`, `A FAZER` e `OPCIONAL`.

| ID | Tarefa | Prioridade | Status | Dependências | Responsável sugerido |
|---|---|---:|---|---|---|
| [T00](tarefas/T00-recorte-caso-demo.md) | Congelar recorte e caso da demonstração | P0 | PRÓXIMA | — | Equipe |
| [T01](tarefas/T01-fundacao-dados.md) | Consolidar a fundação completa de dados | P0 | EM ANDAMENTO | — | Luan |
| [T02](tarefas/T02-modelo-dados-entidades.md) | Normalizar dados e resolver entidades no tempo | P0 | PRÓXIMA | T00, T01 | Luan |
| [T03](tarefas/T03-ingestao-documental.md) | Ingerir documentos e criar corpus rastreável | P0 | A FAZER | T00, T01, T02 | Helena + Luan |
| [T04](tarefas/T04-indicadores-financeiros.md) | Derivar indicadores de DFP e ITR | P1 | A FAZER | T02 | Luan |
| [T05](tarefas/T05-motor-exposicao.md) | Calcular exposição e concentração dos fundos | P0 | A FAZER | T02 | Luan |
| [T06](tarefas/T06-deteccao-e-evidencias.md) | Detectar evento e recuperar evidências | P0 | A FAZER | T03 | Helena |
| [T07](tarefas/T07-cenarios-estruturados.md) | Definir contrato e gerar cenários limitados | P0 | A FAZER | T06, T09 | Helena + Luan |
| [T08](tarefas/T08-motor-impacto.md) | Implementar cálculo determinístico de impacto | P0 | A FAZER | T05, T07 | Luan |
| [T09](tarefas/T09-estudo-eventos.md) | Calibrar choques com histórico de mercado | P1 | A FAZER | T00, T01, T02 | Luan |
| [T10](tarefas/T10-verificador-auditoria.md) | Verificar alerta e montar trilha de auditoria | P0 | A FAZER | T03, T05, T07, T08 | Helena + Luan |
| [T11](tarefas/T11-api-orquestracao.md) | Orquestrar o fluxo e expor uma API | P0 | A FAZER | T05–T10 | Augusto + Helena |
| [T12](tarefas/T12-interface-conversacional.md) | Construir interface e recálculo conversacional | P0 | A FAZER | T11 | Augusto |
| [T13](tarefas/T13-avaliacao-temporal.md) | Validar cálculos, cobertura e ausência de vazamento temporal | P0 | A FAZER | T08–T12 | Equipe |
| [T14](tarefas/T14-pacote-demo-pgx.md) | Empacotar demonstração e medir execução na PGX | P1 | A FAZER | T11–T13 | Equipe |
| [T15](tarefas/T15-var-expected-shortfall.md) | Adicionar VaR e Expected Shortfall | P2 | OPCIONAL | T02, T05, T09 | Luan |

## Próximas tarefas

1. **T00 — escolher o caso real:** companhia, documento, data de corte e fundos que formarão a história da demonstração.
2. **T02 — criar a camada normalizada:** relacionar companhia, CNPJ, código CVM, ticker, fundo, posição, patrimônio e datas de validade.
3. **T03 e T05 — preparar evidência e exposição:** depois do modelo de dados, essas frentes podem avançar em paralelo.
4. **T06 a T10 — fechar o núcleo do alerta:** evento, evidência, cenário, impacto e verificação.
5. **T11 a T14 — integrar, apresentar e medir:** API, interface, avaliação e pacote da demonstração.

## Caminho crítico

```mermaid
flowchart LR
    T00[Recorte] --> T02[Modelo de dados]
    T01[Dados prontos] --> T02
    T02 --> T03[Corpus documental]
    T02 --> T05[Exposição]
    T03 --> T06[Evento e evidências]
    T06 --> T07[Cenários]
    T05 --> T08[Impacto]
    T07 --> T08
    T08 --> T10[Verificação]
    T10 --> T11[API e orquestração]
    T11 --> T12[Interface]
    T12 --> T13[Avaliação]
    T13 --> T14[Demo PGX]
```

## Pendências e riscos conhecidos

- O caso da demonstração ainda não foi escolhido; sem ele, não é possível congelar datas e respostas esperadas.
- Ticker, companhia e fundo precisam ser ligados com validade temporal para evitar associações incorretas.
- O CDA tem defasagem; todo alerta deve mostrar a competência da carteira e não chamar a exposição de “tempo real”.
- O Yahoo Finance é uma fonte operacional não oficial. A amostra do caso final deve ser conferida com outra fonte.
- Documentos em PDF podem exigir extração específica ou OCR; texto e página de origem devem ser preservados.
- Cenários propostos pela IA precisam respeitar limites e evidências; cálculo financeiro nunca deve ser feito por texto livre.
- A validação temporal deve impedir o uso de informação publicada depois da data simulada.

## Regras de atualização

- Atualize primeiro o status no arquivo da tarefa e depois nesta tabela.
- Uma tarefa só vira `CONCLUÍDA` quando todos os critérios de aceite estiverem atendidos.
- Registre decisões importantes e mudanças de escopo na própria tarefa.
- Novas tarefas devem declarar prioridade, dependências, entregáveis e critérios de aceite.
