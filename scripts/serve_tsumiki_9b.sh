#!/usr/bin/env bash
# Serve TSUMIKI-9B directly from Hugging Face Hub (1x consumer GPU, e.g. 24-32 GB VRAM)
set -euo pipefail

BASE_MODEL="${TSUMIKI_9B_BASE_MODEL:-Qwen/Qwen3.5-9B}"
ADAPTER_REPO="${TSUMIKI_9B_ADAPTER:-keio-csg/tsumiki-9b-lora}"
SERVED_NAME="${TSUMIKI_9B_MODEL:-tsumiki-9b}"
HOST="${TSUMIKI_VLLM_HOST:-127.0.0.1}"
PORT="${TSUMIKI_9B_PORT:-8000}"

exec vllm serve "$BASE_MODEL" \
  --enable-lora \
  --max-lora-rank 32 \
  --lora-modules "${SERVED_NAME}=${ADAPTER_REPO}" \
  --max-model-len 16384 \
  --dtype bfloat16 \
  --host "$HOST" \
  --port "$PORT"
