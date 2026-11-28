"""Agente de evidências do RiskLens CVM (contrato v2.0).

Entrada: documento IPE (PDF já baixado). O LLM lê o documento inteiro e cria as evidências; cada uma traz
`papeis`, uma `descricao` e `segmentos` (trechos literais localizados por código), com `valores` e `datas`
confirmados por código. Saída: JSON em poc/contratos/evidencias.md.
O agente não baixa nada, não interpreta risco, não calcula e não recomenda.
"""

SCHEMA_VERSION = "2.0"
