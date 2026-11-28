# Agentes iniciais

Implementação mínima dos dois primeiros agentes do RiskLens CVM:

```text
texto já extraído
    -> agente de evidências
    -> agente de análise financeira
    -> dois JSONs auditáveis
```

O objetivo desta versão é validar a integração com um modelo local. Extração de PDF, OCR, indicadores T04 e o validador determinístico serão conectados depois.

## Executar na PGX

Em um terminal, inicie o Qwen local:

```bash
cd /home/hackathonpgx/risklens-cvm-poc
./scripts/start_qwen_server.sh
```

Em outro terminal, execute o caso de demonstração:

```bash
cd /home/hackathonpgx/risklens-cvm-poc
.venv/bin/python -m agents run --input examples/cosan-event.json
```

Para executar diretamente um PDF já baixado pelo ingest IPE:

```bash
.venv/bin/python -m agents run \
  --document data/raw/cvm/ipe/documents/2018/68/023310IPE040920180204334713-28_v2_68e6498eaa0c.pdf \
  --output-dir outputs/agents-real-cvc
```

O comando consulta `documents_manifest.sqlite`, confere o SHA-256, extrai o texto
com `pdftotext` e tenta relacionar o CNPJ aos tickers de
`data/raw/yahoo/active_securities.csv`. Quando o ticker não for encontrado ou
precisar ser sobrescrito, informe-o explicitamente:

```bash
.venv/bin/python -m agents run \
  --document caminho/do/documento.pdf \
  --ticker CVCB3 \
  --output-dir outputs/meu-teste
```

`--ticker` pode ser repetido. O arquivo precisa estar dentro do repositório e
constar com status `downloaded` no manifesto; o comando não baixa documentos.

Resultados:

```text
outputs/agents-demo/evidencias.json
outputs/agents-demo/analise-financeira.json
```

O endpoint padrão é `http://127.0.0.1:18080/v1`. Para outro servidor OpenAI-compatible:

```bash
.venv/bin/python -m agents run \
  --input examples/cosan-event.json \
  --endpoint http://servidor:porta/v1 \
  --model nome-do-modelo
```

## Limites desta primeira versão

- extrai texto de PDFs com camada textual; OCR ainda não está habilitado;
- considera uma página lógica para os `segmento_id`;
- extração numérica cobre valores monetários e percentuais simples;
- o Qwen3.5-0.8B é suficiente para integração, mas não para avaliar qualidade final;
- os campos são normalizados por código, mas o validador determinístico T01 ainda é uma etapa posterior.
