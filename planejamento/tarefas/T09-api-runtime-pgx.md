# T09 — Expor a API e consolidar o runtime na PGX

- **Status:** A FAZER
- **Prioridade:** P1
- **Dependências:** T07, T08 parcial

## Objetivo

Disponibilizar a cadeia por uma interface estável e executar a baseline de forma reproduzível na infraestrutura NVIDIA.

## Trabalho

- [ ] Expor endpoints para iniciar, consultar e reproduzir uma execução.
- [ ] Separar API de inferência, worker de orquestração e avaliador histórico.
- [ ] Fixar ambiente, dependências, modelos e configurações.
- [ ] Implementar filas, limites de concorrência, health checks e recuperação.
- [ ] Medir memória, latência, vazão e utilização de CPU/GPU por etapa.
- [ ] Comparar configurações de modelo e quantização sem alterar o conjunto de teste.
- [ ] Documentar implantação, operação, rollback e contingência.

## Entregáveis

- API versionada;
- ambiente reproduzível na PGX;
- observabilidade operacional;
- benchmark de infraestrutura e runbook.

## Critérios de aceite

- Uma execução completa pode ser iniciada e consultada por `run_id`.
- Reinícios não perdem o estado nem duplicam decisões.
- Métricas de desempenho por componente estão registradas.
- Uma instalação limpa reproduz a baseline com instruções documentadas.
