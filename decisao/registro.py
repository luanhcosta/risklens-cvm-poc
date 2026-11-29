"""Registro append-only dos artefatos do fluxo de decisão (um arquivo JSON por registro).

Cada registro é gravado uma única vez (`open(..., "x")`). Reprocessar a mesma entrada devolve o registro já
gravado; tentar gravar conteúdo diferente com o mesmo id é recusado. Campos de horário (`frozen_at`,
`validated_at`, `evaluated_at`) e o encadeamento de versões não fazem parte do conteúdo funcional.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
REGISTRO_PADRAO = RAIZ / "outputs" / "fluxo-decisao"
TIPOS = {"validacao": "validacoes", "decisao": "decisoes", "avaliacao": "avaliacoes", "entrega": "entregas",
         "relatorio": "relatorios", "simulacao": "simulacoes", "analise": "entradas/analises",
         "evidencias": "entradas/evidencias"}
CAMPOS_NAO_FUNCIONAIS = {"frozen_at", "validated_at", "evaluated_at", "delivered_at", "generated_at", "runtime",
                         "decision_version", "supersedes"}


class RegistroImutavel(RuntimeError):
    """Tentativa de sobrescrever um registro com conteúdo diferente."""


def json_canonico(valor) -> str:
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(valor) -> str:
    return hashlib.sha256(json_canonico(valor).encode("utf-8")).hexdigest()


def conteudo_funcional(registro: dict) -> dict:
    return {chave: valor for chave, valor in registro.items() if chave not in CAMPOS_NAO_FUNCIONAIS}


class Registro:
    def __init__(self, raiz: Path = REGISTRO_PADRAO):
        self.raiz = Path(raiz)

    def caminho(self, tipo: str, registro_id: str) -> Path:
        return self.raiz / TIPOS[tipo] / f"{registro_id}.json"

    def ler(self, tipo: str, registro_id: str) -> dict | None:
        caminho = self.caminho(tipo, registro_id)
        return json.loads(caminho.read_text(encoding="utf-8")) if caminho.is_file() else None

    def listar(self, tipo: str) -> list[dict]:
        pasta = self.raiz / TIPOS[tipo]
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(pasta.glob("*.json"))] if pasta.is_dir() else []

    def gravar(self, tipo: str, registro_id: str, registro: dict) -> tuple[dict, bool]:
        """(registro persistido, novo). Se o id já existe com o mesmo conteúdo funcional, devolve o existente."""
        caminho = self.caminho(tipo, registro_id)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        texto = json.dumps(registro, ensure_ascii=False, indent=2) + "\n"
        try:
            with caminho.open("x", encoding="utf-8") as arquivo:
                arquivo.write(texto)
            return registro, True
        except FileExistsError:
            existente = json.loads(caminho.read_text(encoding="utf-8"))
            if conteudo_funcional(existente) != conteudo_funcional(registro):
                raise RegistroImutavel(f"{tipo} {registro_id} já existe com conteúdo diferente: {caminho}") from None
            return existente, False

    def versoes_da_decisao(self, chave: dict) -> list[dict]:
        """Decisões congeladas já gravadas para o mesmo documento e data de corte, da mais antiga à mais nova."""
        mesmas = [d for d in self.listar("decisao") if d.get("decision_key") == chave]
        return sorted(mesmas, key=lambda d: d.get("decision_version", 0))
