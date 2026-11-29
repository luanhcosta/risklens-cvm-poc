# Cadeia de agentes

```text
documento IPE já baixado (PDF)
    -> agente de evidências      evidencias/          contrato v2.1 (poc/contratos/evidencias.md)
    -> agente de análise financeira   agents/financial.py   schema 0.2
    -> validador determinístico e fluxo de decisão (docs/fluxo-decisao/)
```

- **Agente de evidências:** pacote [`evidencias/`](../evidencias/). O contrato, a metodologia e a taxonomia de eventos são os de [`poc/contratos/`](../poc/contratos/): [`evidencias.md`](../poc/contratos/evidencias.md), [`evidencias.schema.json`](../poc/contratos/evidencias.schema.json), [`taxonomia_evento.json`](../poc/contratos/taxonomia_evento.json) e [`plano_evidencias.md`](../poc/contratos/plano_evidencias.md).
- **Agente de análise financeira:** [`financial.py`](financial.py). Consome a saída v2.1 do agente de evidências.
- **Orquestração:** [`pipeline.py`](pipeline.py). Resolve documento, data de corte e ativos candidatos, chama os dois agentes com o mesmo endpoint e grava os JSONs.

## Como a análise lê as evidências (contrato v2.1)

- Valida a entrada com o JSON Schema e as regras semânticas do contrato (`evidencias.contrato`). Entrada v1.0 ou fora do contrato devolve `status = falha` sem chamar o LLM.
- `status != ok` nas evidências vira `status = evidencia_insuficiente` e `evidencia_insuficiente = true`, com o `motivo_status` herdado.
- O prompt recebe, por evidência, `id`, `papeis`, `descricao`, `valores` (com `explicito`), `datas` e os códigos de aviso da própria evidência. Os `segmentos[].trecho` ficam fora do prompt: são prova, não leitura (seção 8 do contrato).
- Toda citação é pelo `id` (`ev1`…). Ids inexistentes são descartados pelo código.
- `evento.classe` é cópia de `evento_classe.codigos`; `grupo_severidade` vem do mapeamento `GROUPS`, que cobre todos os códigos da taxonomia.
- Sem `impacto_declarado`, a direção é forçada para `indeterminado`. Com `sem_quantificacao` ou `sem_valor_financeiro`, o racional da severidade registra que a magnitude vem do motor.
- `citacoes[]` traz, para cada evidência citada, os `segmentos` de apoio (página e offsets), achados por código a partir dos números e das datas da descrição; **podem vir vazios** (descrição sem número nem data).
- A resposta é pedida com um JSON Schema montado por chamada (ids `ev{n}` e tickers candidatos como enum), aplicado pelo servidor com `response_format: json_schema`. O código valida tudo de novo depois.
- `evidencias_ref` registra `schema_version`, modelo e `prompt_hash` do agente de evidências.

## Executar na PGX

Em um terminal, inicie o Qwen local:

```bash
cd /home/hackathonpgx/risklens-cvm-poc
./scripts/start_qwen_server.sh
```

O script sobe o servidor com o raciocínio do Qwen desligado (`enable_thinking: false`) e contexto de 65536 tokens (`QWEN_CTX_SIZE`): o agente de evidências manda o documento inteiro numa chamada, e com o raciocínio ligado o modelo devolve `content` vazio.

O endpoint e o modelo vêm de [`config/evidencias.yml`](../config/evidencias.yml). Enquanto o modelo da config estiver como `CONFIGURAR`, informe-os na linha de comando. Em outro terminal, rode a cadeia completa sobre um PDF já baixado pelo ingest IPE:

```bash
.venv/bin/python -m agents run \
  --document data/raw/cvm/ipe/documents/2018/68/023310IPE040920180204334713-28_v2_68e6498eaa0c.pdf \
  --endpoint http://127.0.0.1:18080/v1 --model qwen3.5-0.8b \
  --output-dir outputs/agents-real-cvc
```

Ou pelo protocolo:

```bash
.venv/bin/python -m agents run --protocolo 023310IPE040920180204334713-28 --versao 2 \
  --endpoint http://127.0.0.1:18080/v1 --model qwen3.5-0.8b
```

O comando consulta `documents_manifest.sqlite`, usa a data de entrega como data de corte e relaciona o CNPJ aos tickers de `data/raw/yahoo/active_securities.csv`. Use `--ticker` (repetível) e `--data-corte` para sobrescrever. O agente de evidências confere o PDF e o SHA-256 do manifesto; o comando não baixa documentos.

Para rodar só a análise sobre uma saída pronta do agente de evidências, por exemplo os exemplos do contrato:

```bash
.venv/bin/python -m agents run \
  --evidencias poc/contratos/exemplos/evidencias_cosan.json --ticker CSAN3 \
  --endpoint http://127.0.0.1:18080/v1 --model qwen3.5-0.8b
```

Resultados em `--output-dir` (padrão `outputs/agents-demo/`):

```text
input.json                     documento, data de corte e ativos candidatos
evidencias.json                saída do agente de evidências (contrato v2.1)
evidencias-diagnostico.json    cobertura, rejeições e tentativas (log do harness, fora do contrato)
analise-financeira.json        saída da análise (schema 0.2)
```

## Limites desta versão

- OCR não está habilitado: PDF escaneado devolve `texto_insuficiente`.
- Documentos acima de ~120 mil caracteres ficam fora da chamada única do agente de evidências e devolvem `falha`.
- O Qwen3.5-0.8B é suficiente para validar a análise financeira. No agente de evidências ele falhou na v2.0 (copiava frases inteiras nas âncoras e estourava `max_tokens`); a v2.1 tira as âncoras e limita a saída, mas **ainda não foi testada com esse modelo**. A escolha do modelo segue o bake-off de [`plano_evidencias.md`](../poc/contratos/plano_evidencias.md).
- O validador determinístico (T01 de `docs/fluxo-decisao/`) ainda é uma etapa posterior.
