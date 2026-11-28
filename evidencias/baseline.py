"""BASELINE sem LLM: só para testar o pipeline e servir de régua. NÃO é o agente entregue à análise.

Mantém todas as sentenças do corpo (não descarta boilerplate) com `papeis = ["fato_evento"]`.
Identifica-se por `agente.modelo = "baseline-sem-llm"` (decisão 18: o contrato não muda).
"""

from __future__ import annotations

from .segment import Segmento

MODELO_BASELINE = "baseline-sem-llm"


def rotular_baseline(segmentos: list[Segmento]) -> dict[str, list[str]]:
    return {s.segmento_id: ["fato_evento"] for s in segmentos}
