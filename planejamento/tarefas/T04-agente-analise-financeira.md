# T04 — Implementar o agente de análise financeira

- **Status:** A FAZER
- **Prioridade:** P0
- **Dependências:** T02, T03

## Objetivo

Interpretar o evento e formular hipóteses financeiras fundamentadas, delimitadas e temporalmente válidas.

## Trabalho

- [ ] Definir prompt, ferramentas permitidas e schema de saída.
- [ ] Recuperar evidências antes de formular conclusões.
- [ ] Produzir cadeia causal, fatores afetados, ativos, direção e horizontes.
- [ ] Separar fato, inferência e premissa.
- [ ] Citar evidências por identificador, sem copiar referências não resolvidas.
- [ ] Expor confiança, incertezas, explicações alternativas e condição de invalidação.
- [ ] Permitir abstenção por evidência ou cobertura insuficiente.
- [ ] Testar eventos positivos, negativos, ambíguos e sem efeito material.

## Entregáveis

- implementação do agente;
- prompt e configuração versionados;
- conjunto de testes e exemplos avaliados;
- taxonomia de falhas.

## Critérios de aceite

- A saída é válida no schema e não contém cálculo financeiro em texto livre.
- Cada afirmação factual relevante aponta para evidência disponível em `as_of`.
- O agente distingue claramente hipótese de fato observado.
- Evidência insuficiente produz abstenção, não uma conclusão inventada.
