"""Agente de análise financeira do RiskLens CVM.

Contrato de saída: ``analise-financeira.md`` (raiz do repositório). Consome a saída v2.0
do agente de evidências (``poc/contratos/evidencias.md``) e devolve uma hipótese
estruturada sobre o evento (classe, ativo afetado, direção, severidade, confiança,
horizonte) para o gerador de cenários (T07). Não calcula choque em %/R$.
"""
