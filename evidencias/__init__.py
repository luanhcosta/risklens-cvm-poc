"""Agente de evidências do RiskLens CVM (contrato v2.1).

Entrada: documento IPE (PDF já baixado). O LLM lê o documento inteiro e escreve as evidências (só `papeis` e `descricao`); o código confere a
descrição, acha `segmentos` (trechos literais de apoio) e confirma `valores` e `datas`. Saída: JSON em poc/contratos/evidencias.md.
O agente não baixa nada, não interpreta risco, não calcula e não recomenda.
"""

SCHEMA_VERSION = "2.1"
