"""Taxonomia de eventos (poc/contratos/taxonomia_evento.json): carregamento, validação e texto para o prompt.

O LLM não "sabe" a taxonomia: o código a injeta no prompt (código, texto literal da norma e glosa de cada
classe) e restringe a resposta ao enum montado deste arquivo.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .corpus import RAIZ

CAMINHO_PADRAO = RAIZ / "poc" / "contratos" / "taxonomia_evento.json"
CODIGO_OUTRO = "outro"


class TaxonomiaInvalida(ValueError):
    pass


@dataclass(frozen=True)
class Taxonomia:
    taxonomia: str
    versao: str
    classes: tuple[dict, ...]
    regras_de_uso: tuple[str, ...]

    @property
    def id(self) -> str:
        """Identificador gravado em `evento_classe.taxonomia` (ex.: cvm44_art2/1.0)."""
        return f"{self.taxonomia}/{self.versao}"

    @property
    def codigos(self) -> list[str]:
        return [c["codigo"] for c in self.classes]

    def texto_para_prompt(self) -> str:
        linhas = []
        for c in self.classes:
            norma = f'\n    norma: "{c["texto_cvm"]}"' if c.get("texto_cvm") else ""
            linhas.append(f'- {c["codigo"]}{norma}\n    significado: {c["glosa"]}')
        regras = "\n".join(f"- {r}" for r in self.regras_de_uso)
        return "Classes:\n" + "\n".join(linhas) + "\n\nRegras de uso:\n" + regras


def carregar(caminho: Path = CAMINHO_PADRAO) -> Taxonomia:
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    classes = dados.get("classes")
    if not classes:
        raise TaxonomiaInvalida("taxonomia sem classes")
    codigos = [c.get("codigo") for c in classes]
    if any(not c for c in codigos) or len(codigos) != len(set(codigos)):
        raise TaxonomiaInvalida("códigos vazios ou repetidos")
    if CODIGO_OUTRO not in codigos:
        raise TaxonomiaInvalida("a taxonomia precisa da classe 'outro'")
    for c in classes:
        if not c.get("glosa"):
            raise TaxonomiaInvalida(f"classe {c['codigo']} sem glosa")
        if c["codigo"] != CODIGO_OUTRO and not c.get("texto_cvm"):
            raise TaxonomiaInvalida(f"classe {c['codigo']} sem texto_cvm")
    for chave in ("taxonomia", "versao"):
        if not dados.get(chave):
            raise TaxonomiaInvalida(f"taxonomia sem '{chave}'")
    return Taxonomia(dados["taxonomia"], dados["versao"], tuple(classes), tuple(dados.get("regras_de_uso", ())))
