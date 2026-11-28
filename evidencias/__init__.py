"""Agente de evidências do RiskLens CVM.

Entrada: documento IPE (PDF já baixado). Saída: JSON no contrato
poc/contratos/evidencias.md (trechos literais, conferidos, com valores/datas/lacunas).
O agente não baixa nada, não interpreta risco, não calcula e não recomenda.
"""

SCHEMA_VERSION = "1.0"
