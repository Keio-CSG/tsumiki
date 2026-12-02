#!/usr/bin/env bash
# Serve TSUMIKI-27B (-RL10) directly from Hugging Face Hub (2x consumer GPUs, FP8 + LoRA)
set -euo pipefail

BASE_MODEL="${TSUMIKI_27B_BASE_MODEL:-Qwen/Qwen3.8-27B-FP8}"
ADAPTER_REPO="${TSUMIKI_27B_ADAPTER:-keio-csg/tsumiki-27b-lora}"
SERVED_NAME="${TSUMIKI_27B_MODEL:-tsumiki-27b}"
TP_SIZE="${TSUMIKI_TP_SIZE:-2}"
HOST="${TSUMIKI_VLLM_HOST:-127.0.0.1}"
PORT="${TSUMIKI_27B_PORT:-8000}"

exec vllm serve "$BASE_MODEL" \
  --tensor-parallel-size "$TP_SIZE" \
  --enable-lora \
  --max-lora-rank 32 \
  --lora-modules "${SERVED_NAME}=${ADAPTER_REPO}" \
  --max-model-len 16384 \
  --host "$HOST" \
  --port "$PORT"
