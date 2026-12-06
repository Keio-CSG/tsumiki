#!/usr/bin/env bash
# Serve TSUMIKI-9B (v2) in 4-bit NF4 quantization via vLLM + bitsandbytes.
# Fits comfortably on a single 12-24 GB consumer GPU (~6.5 GiB weights + generous KV cache).
set -euo pipefail

BASE_MODEL="${TSUMIKI_9B_BASE_MODEL:-Qwen/Qwen3.5-9B}"
ADAPTER_REPO="${TSUMIKI_9B_ADAPTER:-keio-csg/tsumiki-9b-lora}"
SERVED_NAME="${TSUMIKI_9B_MODEL:-tsumiki-9b}"
HOST="${TSUMIKI_VLLM_HOST:-127.0.0.1}"
PORT="${TSUMIKI_9B_PORT:-8000}"

export VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1 HF_HUB_DISABLE_TELEMETRY=1

exec vllm serve "$BASE_MODEL" \
  --quantization bitsandbytes \
  --load-format bitsandbytes \
  --enable-lora \
  --max-lora-rank 32 \
  --lora-modules "${SERVED_NAME}=${ADAPTER_REPO}" \
  --max-model-len 16384 \
  --gpu-memory-utilization "${TSUMIKI_GPU_MEM_UTIL:-0.88}" \
  --host "$HOST" \
  --port "$PORT"
