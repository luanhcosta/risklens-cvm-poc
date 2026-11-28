# T03 — Ingerir documentos e criar corpus rastreável

- **Status:** A FAZER
- **Prioridade:** P0
- **Responsável sugerido:** Helena + Luan
- **Dependências:** T00, T01, T02

## Objetivo

Transformar os documentos originais coletados na T01 em um corpus pesquisável, mantendo documento, página, trecho, data e hash.

## Passos

- [ ] Validar o manifesto e os arquivos originais produzidos pela T01.
- [ ] Identificar formato, codificação e necessidade de OCR de cada documento.
- [ ] Extrair texto de PDF, HTML ou outros formatos; usar OCR apenas quando necessário.
- [ ] Dividir texto em trechos com referência de página ou seção.
- [ ] Associar cada trecho à companhia e à data de publicação.
- [ ] Criar índice de busca textual ou vetorial para o recorte da POC.
- [ ] Testar recuperação de trechos conhecidos do caso demonstrativo.

## Entregáveis

- Corpus documental local.
- Tabela de documentos e trechos.
- Índice de recuperação.
- Script de ingestão reproduzível.

## Critérios de aceite

- Um trecho exibido no alerta pode ser localizado no arquivo original.
- Documento, página, data, companhia e hash acompanham cada evidência.
- O caso da T00 retorna as evidências esperadas entre os primeiros resultados.
