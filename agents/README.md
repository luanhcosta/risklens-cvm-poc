# Cadeia de agentes

```text
documento IPE já baixado (PDF)
    -> agente de evidências            evidencias/                     contrato v2.1 (poc/contratos/evidencias.md)
    -> agente de análise financeira    analise/ + agents/financial.py  contrato v0.2 (analise-financeira.md)
    -> validador determinístico e fluxo de decisão (docs/fluxo-decisao/)
```

- **Agente de evidências:** pacote [`evidencias/`](../evidencias/). Contrato, metodologia e taxonomia em [`poc/contratos/`](../poc/contratos/): [`evidencias.md`](../poc/contratos/evidencias.md), [`evidencias.schema.json`](../poc/contratos/evidencias.schema.json), [`taxonomia_evento.json`](../poc/contratos/taxonomia_evento.json) e [`plano_evidencias.md`](../poc/contratos/plano_evidencias.md).
- **Agente de análise financeira:** o contrato, as regras de código e a validação são os do pacote [`analise/`](../analise/), descritos em [`analise-financeira.md`](../analise-financeira.md) e [`analise_financeira.schema.json`](../poc/contratos/analise_financeira.schema.json). [`financial.py`](financial.py) é o analisador por LLM que entra em `analise.pipeline.gerar_analise(..., analisador=...)` no lugar da heurística de teste (`analise/heuristica.py`).
- **Orquestração:** [`pipeline.py`](pipeline.py). Resolve documento, data de corte e ativos candidatos, chama as duas etapas com o mesmo endpoint, valida a saída da análise com `analise.contrato.validar` e grava os JSONs.

## Divisão de responsabilidades na análise

| Quem decide | Campos |
|---|---|
| Código (`analise/regras.py` e `analise/pipeline.py`) | `evento.classe` e `classe_taxonomia` (cópia de `evento_classe`), `grupo_severidade` e `grupos_secundarios`, `horizonte_dias_sugerido` (datas de `prazo` ou padrão por grupo), `metodo_sugerido = parametrico`, `ativos_afetados` (todos os candidatos), `limites`, `avisos_herdados`, propagação de `status` |
| LLM (`agents/financial.py`) | `evento.resumo` e suas evidências, `direcao`, `mecanismo`, `severidade_sugerida`, `severidade_base.racional` e suas evidências, `confianca`, `incerteza`, `afirmacoes` |

Regras aplicadas por código sobre a resposta do LLM:

- a entrada é validada com o JSON Schema e as regras do contrato de evidências (`evidencias.contrato`); v1.0 ou fora do contrato vira `status = falha` sem chamar o LLM;
- o prompt recebe, por evidência, `id`, `papeis`, `descricao`, `valores` (com `explicito`), `datas` e os avisos da própria evidência; os `segmentos[].trecho` ficam fora do prompt (no v2.1 são trechos de apoio achados por código a partir dos números e datas da descrição, e podem vir vazios);
- a resposta é pedida com um JSON Schema montado por chamada (ids `ev{n}` como enum), aplicado pelo servidor com `response_format: json_schema`;
- ids inexistentes são descartados e afirmação sem id válido não entra;
- sem `impacto_declarado`, a direção é `indeterminado`; nunca `confianca = alta` com aviso herdado sobre evidência citada;
- campo ausente ou inválido na resposta cai no valor da heurística do Augusto;
- falha do LLM vira `status = falha`, e a saída continua válida no contrato.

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
analise-financeira.json        saída da análise (contrato v0.2 de analise-financeira.md)
```

## Limites desta versão

- OCR não está habilitado: PDF escaneado devolve `texto_insuficiente`.
- Documentos acima de ~120 mil caracteres ficam fora da chamada única do agente de evidências e devolvem `falha`.
- O Qwen3.5-0.8B é suficiente para validar a análise financeira. No agente de evidências ele falhou na v2.0 (copiava frases inteiras nas âncoras e estourava `max_tokens`); a v2.1 tira as âncoras e limita a saída, mas **ainda não foi testada com esse modelo**. A escolha do modelo segue o bake-off de [`plano_evidencias.md`](../poc/contratos/plano_evidencias.md).
- O validador determinístico (T01 de `docs/fluxo-decisao/`) ainda é uma etapa posterior.
- Os horizontes padrão e o mapeamento de grupos são provisórios (seção 9 de `analise-financeira.md`).
