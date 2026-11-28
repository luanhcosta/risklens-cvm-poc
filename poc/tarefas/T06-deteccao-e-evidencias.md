# T06 — Detectar evento e recuperar evidências

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Helena
- **Dependências:** T03

## Objetivo

Classificar um novo documento, identificar o evento e produzir afirmações sustentadas por evidências rastreáveis.

## Passos

- [ ] Definir taxonomia pequena de eventos e tipos de risco da POC.
- [ ] Criar saída estruturada com emissor, evento, direção, relevância e confiança.
- [ ] Recuperar trechos antes de formular a análise.
- [ ] Vincular cada afirmação relevante a uma ou mais evidências.
- [ ] Permitir resultado “evidência insuficiente”.
- [ ] Medir precisão no caso demonstrativo e em exemplos negativos.

## Critérios de aceite

- O evento da T00 é classificado corretamente.
- Afirmações sem evidência não entram no alerta final.
- A saída é JSON validável, não apenas texto livre.
- A análise não contém recomendação de negociação.
