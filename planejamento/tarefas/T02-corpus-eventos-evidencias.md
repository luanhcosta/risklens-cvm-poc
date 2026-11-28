# T02 — Construir corpus de eventos e evidências

- **Status:** PRÓXIMA
- **Prioridade:** P0
- **Dependências:** T00, T01

## Objetivo

Transformar documentos originais em eventos pesquisáveis e evidências rastreáveis, preservando publicação, versão, página, trecho e hash.

## Estado atual

O agente de evidências já está implementado em [`evidencias/`](../../evidencias/). O contrato de saída v2.0 está em [`poc/contratos/evidencias.md`](../../poc/contratos/evidencias.md), com o JSON Schema, os exemplos e a taxonomia [`taxonomia_evento.json`](../../poc/contratos/taxonomia_evento.json) no mesmo diretório. As decisões e medições estão em [`plano_evidencias.md`](../../poc/contratos/plano_evidencias.md). Esse contrato é a referência de evidência para todo o projeto; o agente de análise financeira ([`agents/`](../../agents/)) o consome diretamente.

## Trabalho

- [ ] Validar arquivos e manifesto do IPE.
- [ ] Extrair texto de PDF, HTML e outros formatos, usando OCR apenas quando necessário.
- [ ] Identificar retificações, duplicatas e relações entre documentos.
- [ ] Dividir o texto em trechos com localização verificável.
- [ ] Associar documento, evento, emissor e ativos válidos na data.
- [ ] Definir taxonomia inicial de eventos e critérios de exclusão.
- [ ] Criar amostra rotulada e revisada para desenvolvimento e teste.
- [ ] Construir busca lexical/vetorial com filtro obrigatório por `available_at <= as_of`.
- [ ] Medir recuperação em exemplos positivos e negativos.

## Entregáveis

- tabelas de documentos, eventos, trechos e evidências;
- índice point-in-time;
- conjunto rotulado com protocolo de revisão;
- relatório de extração, OCR e recuperação.

## Critérios de aceite

- Toda evidência exibida pode ser localizada no arquivo original.
- Documento, página ou seção, publicação, hash e emissor acompanham cada trecho.
- O índice nunca retorna conteúdo indisponível na data simulada.
- O conjunto de teste é congelado e separado por tempo antes do ajuste de prompts ou modelo.
