#!/usr/bin/env bash
# Serve TSUMIKI-27B (v2) directly from Hugging Face Hub.
# Default: standalone merged Block-FP8 (keio-csg/tsumiki-27b-fp8, 27.6 GiB, no --enable-lora needed).
# Set TSUMIKI_27B_MODE=lora to serve Qwen/Qwen3.8-27B-FP8 + keio-csg/tsumiki-27b-lora instead.
set -euo pipefail

MODE="${TSUMIKI_27B_MODE:-fp8}"
SERVED_NAME="${TSUMIKI_27B_MODEL:-tsumiki-27b}"
TP_SIZE="${TSUMIKI_TP_SIZE:-1}"
HOST="${TSUMIKI_VLLM_HOST:-127.0.0.1}"
PORT="${TSUMIKI_27B_PORT:-8000}"

if [[ "$MODE" == "lora" ]]; then
  BASE_MODEL="${TSUMIKI_27B_BASE_MODEL:-Qwen/Qwen3.8-27B-FP8}"
  ADAPTER_REPO="${TSUMIKI_27B_ADAPTER:-keio-csg/tsumiki-27b-lora}"
  exec vllm serve "$BASE_MODEL" \
    --tensor-parallel-size "${TSUMIKI_TP_SIZE:-2}" \
    --enable-lora \
    --max-lora-rank 32 \
    --lora-modules "${SERVED_NAME}=${ADAPTER_REPO}" \
    --max-model-len 16384 \
    --host "$HOST" \
    --port "$PORT"
fi

FP8_REPO="${TSUMIKI_27B_FP8_MODEL:-keio-csg/tsumiki-27b-fp8}"
exec vllm serve "$FP8_REPO" \
  --language-model-only \
  --tensor-parallel-size "$TP_SIZE" \
  --served-model-name "$SERVED_NAME" \
  --max-model-len 16384 \
  --host "$HOST" \
  --port "$PORT"
