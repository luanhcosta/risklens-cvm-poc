#!/usr/bin/env bash
set -euo pipefail

LLAMA_SERVER_BIN=${LLAMA_SERVER_BIN:-/home/hackathonpgx/llama.cpp/build/bin/llama-server}
MODEL_PATH=${MODEL_PATH:-/home/hackathonpgx/.ollama/models/blobs/sha256-889ea3b9143cdc32146c7d530ce5f3d452ec18069086f6f4167ce9ae72a9691f}
QWEN_HOST=${QWEN_HOST:-127.0.0.1}
QWEN_PORT=${QWEN_PORT:-18080}
# O agente de evidências envia o documento inteiro numa chamada (até ~120 mil caracteres) e pede até 4096 tokens.
QWEN_CTX_SIZE=${QWEN_CTX_SIZE:-65536}

if [[ ! -x "$LLAMA_SERVER_BIN" ]]; then
  echo "llama-server não encontrado: $LLAMA_SERVER_BIN" >&2
  exit 1
fi
if [[ ! -f "$MODEL_PATH" ]]; then
  echo "modelo não encontrado: $MODEL_PATH" >&2
  exit 1
fi

# Sem raciocínio por padrão: os clientes dos agentes (evidencias/llm.py) não enviam enable_thinking e,
# com o raciocínio ligado, o Qwen gasta os tokens pensando e devolve content vazio.
exec "$LLAMA_SERVER_BIN" \
  --model "$MODEL_PATH" \
  --alias qwen3.5-0.8b \
  --host "$QWEN_HOST" \
  --port "$QWEN_PORT" \
  --ctx-size "$QWEN_CTX_SIZE" \
  --n-gpu-layers 99 \
  --jinja \
  --chat-template-kwargs '{"enable_thinking": false}'

