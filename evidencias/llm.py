"""Cliente do LLM: UM endpoint compatível com a API da OpenAI (vLLM, llama.cpp, Ollama...). Trocar de modelo ou de
servidor é mudar `base_url`/`modelo` em config/evidencias.yml. Sem segredos no repositório: a chave, se houver,
vem da variável de ambiente indicada em `api_key_env`.

`LLMFalso` implementa a mesma interface para testes e desenvolvimento sem endpoint.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

import requests
import yaml

from .corpus import RAIZ

CONFIG_PADRAO = RAIZ / "config" / "evidencias.yml"


class LLMErro(RuntimeError):
    """Falha de comunicação ou resposta vazia do endpoint."""


class ClienteLLM(Protocol):
    modelo: str

    def completar(self, mensagens: list[dict], schema: dict | None = None) -> str: ...


@dataclass(frozen=True)
class ConfigLLM:
    base_url: str
    modelo: str
    api_key_env: str | None = None
    timeout_s: int = 300
    temperatura: float = 0.0
    max_tokens: int = 4096
    response_format: str = "json_schema"  # json_schema | json_object | none


def carregar_config(caminho: Path = CONFIG_PADRAO) -> ConfigLLM:
    dados = yaml.safe_load(Path(caminho).read_text(encoding="utf-8")) or {}
    llm = dados.get("llm") or {}
    for chave in ("base_url", "modelo"):
        if not llm.get(chave):
            raise ValueError(f"config {caminho}: llm.{chave} é obrigatório")
    return ConfigLLM(**{k: v for k, v in llm.items() if k in ConfigLLM.__dataclass_fields__})


class ClienteOpenAI:
    def __init__(self, config: ConfigLLM):
        self.config = config
        self.modelo = config.modelo

    def completar(self, mensagens: list[dict], schema: dict | None = None) -> str:
        c = self.config
        corpo = {"model": c.modelo, "messages": mensagens, "temperature": c.temperatura, "max_tokens": c.max_tokens}
        if schema is not None and c.response_format == "json_schema":
            corpo["response_format"] = {"type": "json_schema",
                                        "json_schema": {"name": "evidencias", "schema": schema, "strict": True}}
        elif c.response_format == "json_object":
            corpo["response_format"] = {"type": "json_object"}
        cabecalhos = {"Content-Type": "application/json"}
        if c.api_key_env and os.environ.get(c.api_key_env):
            cabecalhos["Authorization"] = f"Bearer {os.environ[c.api_key_env]}"
        try:
            resp = requests.post(f"{c.base_url.rstrip('/')}/chat/completions", headers=cabecalhos,
                                 data=json.dumps(corpo), timeout=c.timeout_s)
            resp.raise_for_status()
            texto = resp.json()["choices"][0]["message"]["content"]
        except (requests.RequestException, KeyError, IndexError, ValueError) as exc:
            raise LLMErro(f"chamada ao LLM falhou: {exc}") from exc
        if not texto or not texto.strip():
            raise LLMErro("o LLM devolveu resposta vazia")
        return texto


class LLMFalso:
    """Devolve respostas pré-definidas, em sequência (lista de str/dict) ou calculadas por uma função
    `(mensagens, schema) -> str | dict`. Guarda as chamadas em `chamadas`."""

    def __init__(self, respostas: list | Callable, modelo: str = "llm-falso"):
        self.modelo = modelo
        self._respostas = respostas
        self.chamadas: list[tuple[list[dict], dict | None]] = []

    def completar(self, mensagens: list[dict], schema: dict | None = None) -> str:
        self.chamadas.append((mensagens, schema))
        if callable(self._respostas):
            r = self._respostas(mensagens, schema)
        else:
            i = len(self.chamadas) - 1
            if i >= len(self._respostas):
                raise LLMErro("LLMFalso sem resposta para esta chamada")
            r = self._respostas[i]
        return r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
