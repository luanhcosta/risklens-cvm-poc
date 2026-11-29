# Diagramas de arquitetura do fluxo

Diagramas interativos (HTML, abrem direto no navegador) do fluxo do RiskLens CVM, mostrando em cada etapa o que é feito por código e o que é feito por LLM, e qual modelo é usado.

| Arquivo | O que mostra |
|---|---|
| [`risklens-fluxo.html`](risklens-fluxo.html) | Visão geral: coleta de dados, agente de evidências, agente de análise financeira e fluxo de decisão (validador, avaliador, entrega final, relatório anual e carteira simulada). Comece por ele. |
| [`risklens-evidencias.html`](risklens-evidencias.html) | Passo a passo do agente de evidências. |
| [`risklens-analise.html`](risklens-analise.html) | Passo a passo do agente de análise financeira. |

- No diagrama geral, clicar nas etapas de evidências e de análise abre o diagrama detalhado, que tem um botão para voltar. Os três arquivos precisam ficar na mesma pasta, porque os links são relativos.
- Os diagramas descrevem o que está implementado no código, não o que está planejado.
- O modelo mostrado (Qwen3.5-0.8B) é o usado nos testes; o modelo configurado em `config/evidencias.yml` ainda está como `CONFIGURAR`.
- Foram gerados com o [Archify](https://github.com/tt-a1i/archify) e não têm fonte editável neste repositório: se o código mudar, os diagramas precisam ser refeitos.
