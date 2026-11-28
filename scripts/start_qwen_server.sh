#!/usr/bin/env bash
set -euo pipefail

LLAMA_SERVER_BIN=${LLAMA_SERVER_BIN:-/home/hackathonpgx/llama.cpp/build/bin/llama-server}
MODEL_PATH=${MODEL_PATH:-/home/hackathonpgx/.ollama/models/blobs/sha256-889ea3b9143cdc32146c7d530ce5f3d452ec18069086f6f4167ce9ae72a9691f}
QWEN_HOST=${QWEN_HOST:-127.0.0.1}
QWEN_PORT=${QWEN_PORT:-18080}

if [[ ! -x "$LLAMA_SERVER_BIN" ]]; then
  echo "llama-server não encontrado: $LLAMA_SERVER_BIN" >&2
  exit 1
fi
if [[ ! -f "$MODEL_PATH" ]]; then
  echo "modelo não encontrado: $MODEL_PATH" >&2
  exit 1
fi

exec "$LLAMA_SERVER_BIN" \
  --model "$MODEL_PATH" \
  --alias qwen3.5-0.8b \
  --host "$QWEN_HOST" \
  --port "$QWEN_PORT" \
  --ctx-size 8192 \
  --n-gpu-layers 99 \
  --jinja

