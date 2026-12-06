# TSUMIKI

**Local Open-Weight LLMs for Analog IC Layout Behind the Foundry Firewall**

[![arXiv](https://img.shields.io/badge/arXiv-2612.03056-b31b1b.svg)](https://arxiv.org/abs/2612.03056)
[![Project Page](https://img.shields.io/badge/Project_Page-keio--csg.github.io%2Ftsumiki-0f766e.svg)](https://keio-csg.github.io/tsumiki/)
[![Demo (Pre-Compiled)](https://img.shields.io/badge/Demo_(Pre--Compiled)-HF_Space-14b8a6.svg)](https://huggingface.co/spaces/keio-csg/tsumiki-demo)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![PDK](https://img.shields.io/badge/PDK-Open_SKY130A-green.svg)](https://github.com/google/skywater-pdk)
[![API](https://img.shields.io/badge/TSUMIKI_API-v1.0-orange.svg)](tsumiki/docs/API_DOC.md)
[![Hugging Face](https://img.shields.io/badge/Hugging_Face-TSUMIKI_LoRA-yellow.svg)](https://huggingface.co/keio-csg/tsumiki-27b-lora)

> **arXiv:** https://arxiv.org/abs/2612.03056 · **Project Page:** https://keio-csg.github.io/tsumiki/ · **Demo (Pre-Compiled SKY130 Showcase):** https://huggingface.co/spaces/keio-csg/tsumiki-demo *(clone locally & run `bash scripts/run_gui.sh` for live LLM synthesis)*

TSUMIKI is an open-source research platform for **automated analog and mixed-signal IC layout synthesis** with local open-weight language models and placement algorithms. Rather than emitting fragile raw GDSII polygons or hiding layout decisions inside opaque circuit-specific generators, TSUMIKI exposes an **intent-level, netlist-bound Python placement API (`TSUMIKI API v1.0`)** backed by unmodified open SKY130 PCells, paired with an **independent GDS-only physical & electrical signoff verifier** (Magic DRC, Netgen LVS, unmerged structural correspondence, physical constraints, active-area density `ρ` & Analog Layout Wellness `ALW`, and ngspice post-layout RC-PEX).

---

## Headline Results

### Open SKY130 Benchmark (180 Primary Unseen Tasks + Frozen-6)

All models receive the identical unified API prompt, API documentation, task JSON, and 4-run × ≤5-round budget:

| Model | Easy (108)<br>best-of-4 | Medium (36)<br>best-of-4 | RC-PEX (20)<br>best-of-4 | Pooled (164)<br>Single-Run (656 runs) | Pooled (164)<br>best-of-4 | Hard (16)<br>Hier. best-of-4 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Random-Legal (Same Router) | 37/108 (34.3%) | 12/36 (33.3%) | 6/20 (30.0%) | 133/656 (20.3%) | 55/164 (33.5%) | – |
| Greedy-Row (Same Router) | 38/108 (35.2%) | 10/36 (27.8%) | 6/20 (30.0%) | 216/656 (32.9%) | 54/164 (32.9%) | 0/16 (0.0%) |
| `claude-haiku` (Cloud) | 75/108 (69.4%) | 25/36 (69.4%) | 14/20 (70.0%) | 347/656 (52.9%) | 114/164 (69.5%) | 3/16 (18.8%) |
| `gpt-6.1-terra` (Cloud, med) | 101/108 (93.5%) | 34/36 (94.4%) | **19/20 (95.0%)** | 519/656 (79.1%) | 154/164 (93.9%) | 10/16 (62.5%) |
| `gpt-6.1-sol` (Cloud, med) | **103/108 (95.4%)** | 35/36 (97.2%) | **19/20 (95.0%)** | **583/656 (88.9%)** | **157/164 (95.7%)** | **15/16 (93.8%)** |
| TSUMIKI-9B (v2, Local, 1 GPU) | 75/108 (69.4%) | 28/36 (77.8%) | 15/20 (75.0%) | 341/656 (52.0%) | 118/164 (72.0%) | 11/16 (68.8%) |
| **TSUMIKI-27B (`v2`, Local, 1–2 GPUs)** | **103/108 (95.4%)** | 34/36 (94.4%) | 18/20 (90.0%) | 473/656 (72.1%) | 155/164 (94.5%) | 13/16 (81.3%) |

- **No significant difference vs. frontier closed models on leaf blocks:** paired exact McNemar vs. `gpt-6.1-sol` (*p* = 0.77) and `gpt-6.1-terra` (*p* = 1.00); all 155/155 solutions also pass KLayout DRC=0. On six additional unseen 70–90-device subsystems (`hard_frozen_6.json`), the frozen hierarchical stack solves **6/6 (100%)** locally vs. 0/6 for Greedy-Row.
- **Behind-the-firewall zero-retraining transfer (paper):** Swapping only the compiler backend transfers a SKY130 checkpoint (`-RL7`) with zero retraining to confidential commercial **65-nm planar CMOS** (**18/32 [56.3%]** Calibre DRC+LVS+density; 28/32 LVS) and **16-nm FinFET** (**11/32 [34.4%]** via post-hoc recompile with a-priori 0.35× BEOL pitch-ratio scaling).

### Post-Paper Update (Dec 2026): On-Premise Commercial 65-nm Fine-Tuning (Local Models Only, 0 Bytes to Cloud)

| On-Premise Local Model (`Commercial 65-nm Planar CMOS, ρ ≥ 0.18`) | Easy (32)<br>4 runs × 5 rounds | Hard (84 = 64 Hard + 20 Tape-Out Analog)<br>4 runs × 5 rounds |
| :--- | :---: | :---: |
| Greedy Placer (Non-LLM, on-premise) | – | 0/64 (0.0% on Hard-64) |
| TSUMIKI-27B (Zero-Retrain `-RL7`, on-premise) | 18/32 (56.3%) | – |
| **TSUMIKI-27B (65-nm On-Premise FT, Ours)** | **29/32 (90.6%)** | **30/84 (35.7%)** |

> *Post-paper on-premise fine-tuning update trained and evaluated strictly behind the foundry firewall with local open-weight models only (0 bytes sent to cloud; FULL = Calibre DRC=0 + LVS clean + TSUMIKI-defined active-area density gate `ρ ≥ 0.18`, not a foundry rule). **Easy (32)** (same 32 topologies as paper zero-retrain): 29/32 (90.6%) at 4×5 with 100% DRC & 100% LVS, 25/32 first-shot@4, 66.4% single-run, and 25/32 (78.1%) at 2×5. **Hard (84 = 64 Hard 20–42-device blocks + 20 Tape-Out Analog Blocks)**: 30/84 (35.7%) at 4×5 (25/64 [39.1%] Hard-64 + 5/20 [25.0%] Tape-Out Analog; best tape-out block 0.73× human layout area) and 17/84 (20.2%) at 2×5. Commercial PDK backends, design rules, fine-tuned commercial adapters, and layouts remain strictly on-premise and are never distributed.*

---

## Live Demo Video (Local TSUMIKI-27B on SKY130A)

[![Watch TSUMIKI Live Local 27B Demo](static/images/tsumiki_pr_poster_play.png)](https://keio-csg.github.io/tsumiki/#overview-video)

> **Watch on the Project Page:** [https://keio-csg.github.io/tsumiki/#overview-video](https://keio-csg.github.io/tsumiki/#overview-video) · **Direct MP4 (5.2 MB):** [`static/videos/tsumiki_pr_1min.mp4`](https://github.com/Keio-CSG/tsumiki/raw/main/static/videos/tsumiki_pr_1min.mp4)
>
> Live end-to-end synthesis, natural-language layout editing, and fail-closed signoff (Magic DRC=0, KLayout DRC=0, Netgen LVS=MATCH, and ngspice post-layout RC-PEX) on a **2-Stage Miller OTA** (6/6 RC-PEX specs) and an **18-Device 3-Bit R-2R DAC** (4/4 RC-PEX specs with outer VDD/VSS power ring and VSS shielding) inside `TSUMIKI-GUI` on local GPUs.

---

## Architecture: Three Pillars

```
┌────────────────────────────────────────────────────────────────────────────┐
│  1. TSUMIKI API v1.0 (tsumiki/)                                            │
│     • Intent-level, netlist-bound task binding (no W/L/net re-typing)      │
│     • Device placement, shared-diffusion rows, guard rings, align_block    │
│     • Power rings/buses, diff_pair, shield_net + fail-closed bwrap sandbox │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ output.gds (GDSII only)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  2. GDS-Only Independent Verifier (verifier/)                              │
│     • Magic DRC + SKY130 coverage addendum + optional KLayout DRC          │
│     • Netgen LVS + exact unmerged W/L/nf/m structural correspondence       │
│     • Symmetry, matching, guard-ring, area, density (rho) & ALW wellness   │
│     • Magic native RC extraction + ngspice post-layout testbenches         │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ Deterministic feedback (multi-round)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  3. 195-Task Open SKY130 Benchmark & Eval Harnesses (benchmarks/, eval/)   │
│     • Easy (108) | Medium (45) | Hard (16) | Frozen-6 (6) | RC-PEX (20)    │
│     • OpenAI/vLLM multi-round eval, non-LLM baselines, raw-GDS ablation    │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## Quickstart

### 1. Install Open-Source EDA Tools & SKY130A PDK (Linux Required for Sandbox)

TSUMIKI relies on standard open-source SKY130 tooling:
- **Magic** (DRC + LVS / native RC extraction)
- **Netgen** (LVS)
- **ngspice** (post-layout RC-PEX simulation, KLU recommended)
- **SKY130A PDK** (e.g., via [Volare](https://github.com/efabless/volare) or OpenLane)
- **bubblewrap (`bwrap`)** + `libseccomp` (**Linux only** — fail-closed execution sandbox)
- *(Optional)* **KLayout CLI** for independent FEOL/BEOL/OFFGRID DRC crosscheck

Configure your SKY130 environment (standard OpenLane / Volare convention):

```bash
export PDK_ROOT=/path/to/volare/sky130/versions/<pdk_hash>
export PDK=sky130A
# Optional overrides if tools/files are in custom locations:
# export SKY130_MAGIC_TECH=$PDK_ROOT/$PDK/libs.tech/magic/sky130A.tech
# export SKY130_MAGIC_RC=$PDK_ROOT/$PDK/libs.tech/magic/sky130A.magicrc
# export SKY130_NETGEN_SETUP=$PDK_ROOT/$PDK/libs.tech/netgen/sky130A_setup.tcl
# export SKY130_SPICE_LIB=$PDK_ROOT/$PDK/libs.tech/ngspice/sky130.lib.spice
# export MAGIC_BIN=magic NETGEN_BIN=netgen NGSPICE_BIN=ngspice
```

### 2. Install Python Package

```bash
git clone https://github.com/Keio-CSG/tsumiki.git
cd tsumiki
pip install -e ".[dev]"
```

### 3. Run the End-to-End 2-Stage Miller OTA Example (GDS + Magic DRC + Netgen LVS + ngspice RC-PEX)

```bash
python examples/run_example.py --example ota_2stage_miller
```

This compiles [`examples/ota_2stage_miller.py`](examples/ota_2stage_miller.py) inside the fail-closed sandbox, runs Magic DRC + Netgen LVS + structural/constraint/ALW checks, extracts full native RC parasitics, and simulates the AC open-loop & DC follower ngspice testbenches.

### 4. Run Unit & End-to-End Tests

```bash
pytest tests/test_unit.py
pytest tests/test_smoke_e2e.py
```

---

## 195-Task Open SKY130 Benchmark

All 195 tasks live under [`benchmarks/`](benchmarks/README.md) (and are mirrored on Hugging Face at [`keio-csg/tsumiki-sky130-bench`](https://huggingface.co/datasets/keio-csg/tsumiki-sky130-bench); Apache-2.0, sanitized evaluation inputs only — no training splits or reference solutions):

| Tier | File | Tasks | Scope | Verification |
| :--- | :--- | ---: | :--- | :--- |
| **Easy** | `benchmarks/easy_108.json` | 108 | Single-block analog & AMS circuits (OTAs, comparators, current mirrors, switches, DACs, oscillators, references) | Magic DRC + Netgen LVS + Structure + Constraints + ALW |
| **Medium** | `benchmarks/medium_45.json` | 45 | Multi-block analog macros (**36** primary unconstrained + **9** with explicit `min_width_um` power-rail constraints) | All Easy gates + multi-block power-rail checks |
| **Hard** | `benchmarks/hard_16.json` | 16 | Complex 58–110 device mixed-signal & analog subsystems (3-opamp AFE, PMIC dual-LDO, SAR ADC, ADPLL, DSM, LVDS, pipeline MDAC) | All Medium gates at subsystem scale |
| **Hard Frozen-6** | `benchmarks/hard_frozen_6.json` | 6 | Additional 70–90 device unseen subsystems held out from hierarchical assembler development | Unmodified flat verifier + frozen assembler |
| **RC-PEX** | `benchmarks/rc_pex_20.json` | 20 | End-to-end post-layout signoff suite (`benchmarks/pex_testbenches/`) | All Physical gates + Magic native RC extraction + ngspice testbenches |
| **Total** | | **195** | | |

---

## Pretrained LoRA Weights (Hugging Face)

Open LoRA adapters (`r = 32`, `alpha = 64`) trained for TSUMIKI are published under `keio-csg` on Hugging Face:

| Adapter | Hugging Face Model Card | Base Model & Serving Precision | Hardware | Role |
| :--- | :--- | :--- | :--- | :--- |
| **TSUMIKI-27B-FP8 (`v2`, Standalone)** | [`keio-csg/tsumiki-27b-fp8`](https://huggingface.co/keio-csg/tsumiki-27b-fp8) | Merged 128×128 Block-FP8 (`27.6 GiB` weights, no `--enable-lora` needed) | 1× 48-GB or 2× 24–32-GB GPUs | Drop-in standalone flagship (`34.8 tok/s` 1-req, `102.8 tok/s` 4-req on RTX PRO 6000) |
| **TSUMIKI-27B-LoRA (`v2`; `v1.0` tagged)** | [`keio-csg/tsumiki-27b-lora`](https://huggingface.co/keio-csg/tsumiki-27b-lora) | `Qwen/Qwen3.8-27B` or `Qwen/Qwen3.8-27B-FP8` + `r=32` LoRA (`638 MB`) | 1× 48–96-GB or 2× 32-GB GPUs | Flagship LoRA adapter (`155/164` Leaf, `13/16` Hard-16, `62.5%` NL-Edit) |
| **TSUMIKI-9B-LoRA (`v2`; `v1.0` tagged)** | [`keio-csg/tsumiki-9b-lora`](https://huggingface.co/keio-csg/tsumiki-9b-lora) | `Qwen/Qwen3.5-9B` (BF16 LoRA or 4-bit NF4 via `serve_tsumiki_9b_4bit.sh`) | 1× 12–32-GB GPU | Compact single-GPU generator (`118/164 = 72.0%` Leaf, `11/16 = 68.8%` Hard-16 Hier, substantially ahead of `claude-haiku` and comparable to `gpt-6.1-terra` on Hard-16) |

### Serving Locally with vLLM + LoRA (Zero Cloud Inference)

Use the helper scripts (`bash scripts/serve_tsumiki_27b.sh` / `bash scripts/serve_tsumiki_9b.sh`) or run `vllm serve` directly. Disable telemetry (`VLLM_NO_USAGE_STATS=1`, `DO_NOT_TRACK=1`, `HF_HUB_DISABLE_TELEMETRY=1`), and on air-gapped foundry servers also set `HF_HUB_OFFLINE=1` with local model/adapter directories:

```bash
export VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1 HF_HUB_DISABLE_TELEMETRY=1

# Option 1: Standalone merged TSUMIKI-27B-FP8 (v2, 1x 48-GB+ or 2x 24-32 GB GPUs, no --enable-lora needed)
vllm serve keio-csg/tsumiki-27b-fp8 \
  --language-model-only \
  --served-model-name tsumiki-27b \
  --max-model-len 16384 \
  --port 8000

# Option 2: TSUMIKI-27B-LoRA (v2) on 2x consumer GPUs (FP8 base + r=32 LoRA)
vllm serve Qwen/Qwen3.8-27B-FP8 \
  --tensor-parallel-size 2 \
  --max-model-len 16384 \
  --enable-lora \
  --max-lora-rank 32 \
  --lora-modules tsumiki-27b=keio-csg/tsumiki-27b-lora \
  --port 8000

# Option 3: TSUMIKI-9B on 1x consumer GPU (BF16 on 24-32 GB, or 4-bit NF4 on 12-24 GB)
bash scripts/serve_tsumiki_9b.sh                        # BF16 LoRA (1x 24-32 GB GPU)
# bash scripts/serve_tsumiki_9b_4bit.sh                 # 4-bit NF4 LoRA (~6.5 GiB, 1x 12-24 GB GPU)

# Option 4: One-command Docker stack (vLLM + SKY130 Verifier + TSUMIKI-GUI at :7860)
docker compose up                                       # Flagship TSUMIKI-27B-FP8
# docker compose --profile 9b up vllm-9b-4bit tsumiki-gui  # 1x 16-24 GB GPU
```

Or load directly with Hugging Face `transformers` + `peft`:

```python
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel

# Option A: TSUMIKI-9B (BF16, 1x 24-32 GB GPU)
base_model = AutoModelForCausalLM.from_pretrained(
    "Qwen/Qwen3.5-9B", torch_dtype=torch.bfloat16, device_map="auto"
)
model = PeftModel.from_pretrained(base_model, "keio-csg/tsumiki-9b-lora")
tokenizer = AutoTokenizer.from_pretrained("Qwen/Qwen3.5-9B")

# Option B: TSUMIKI-27B (v2, NF4 4-bit quantization via bitsandbytes)
# bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
# base_27b = AutoModelForCausalLM.from_pretrained("Qwen/Qwen3.8-27B", quantization_config=bnb, device_map="auto")
# model_27b = PeftModel.from_pretrained(base_27b, "keio-csg/tsumiki-27b-lora")
```

### Running Evaluations

```bash
# 1. Evaluate a locally served model (multi-round with deterministic Magic/Netgen feedback)
python eval/eval_vllm.py \
  --tasks-json benchmarks/easy_108.json \
  --out-dir runs/eval_easy \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --rounds 5 --seeds 4 --thinking-mode repair_only

# 2. Evaluate on the 20-task RC-PEX post-layout signoff suite
python eval/eval_vllm.py \
  --tasks-json benchmarks/rc_pex_20.json \
  --out-dir runs/eval_rc_pex \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --rounds 5 --seeds 4 --thinking-mode repair_only --functional-pex

# 3. Run non-LLM placement baselines (heuristic row-placer & random-legal)
python eval/eval_non_llm.py \
  --mode row_placer \
  --tasks-json benchmarks/easy_108.json \
  --out-dir runs/baseline_row_placer

# 4. Run direct raw-GDS (gdstk) ablation baseline
python eval/eval_raw_gds.py \
  --tasks-json benchmarks/easy_108.json \
  --out-dir runs/ablation_raw_gds \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b

# 5. Reproduce Hard-16 / Frozen-6 Hierarchical Subcircuit Assembly (experimental M3-M5 assembler)
python eval/eval_hier_vllm.py \
  --tasks-json benchmarks/hard_16.json \
  --out-dir runs/eval_hard16_hier \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --seeds 4 --rounds 5 --temperature 0.6 --thinking-mode repair_only
```

### Reproducing Paper Results

- **Baseline compiler vs. shipped `TSUMIKI API v1.0`:** Headline paper Table 1 (`155/164`) evaluated `-RL10` on the paper's baseline compiler defaults. The shipped `TSUMIKI API v1.0` enables hardened layout-quality defaults (wider M3/M4 power rails, 6× denser guard-ring taps, automatic `VSS` differential shields), achieving 144/164 Magic-only FULL on `-RL1` (vs. 152/164 on baseline defaults; see Paper Section V / Limitations).
- **Primary `Medium-36` subset:** `benchmarks/medium_45.json` contains all 45 Medium macros. The 36 primary tasks evaluated in Table 1 are those without `min_width_um` power-rail constraints in their task JSON (the 9 constrained tasks are included for completeness).
- **Thinking mode:** Pass `--thinking-mode repair_only` for TSUMIKI-27B (`v2` / `-RL10`) and TSUMIKI-9B (`v2`, matching training: direct code on Round 1, `<think>` diagnostics on Rounds 2–5), `--thinking-mode off` for legacy TSUMIKI-9B (`v1.0`) and base Think-OFF, and `--thinking-mode all` for base Think-ON.
- **Hierarchical Hard-16 / Frozen-6 (`experimental`):** All 22 subsystem specifications (`benchmarks/hard_16.json`, `benchmarks/hard_frozen_6.json`), the M3–M5 hierarchical partitioner & assembler (`tsumiki/experimental/hier/`), and the end-to-end repro harness (`eval/eval_hier_vllm.py`) are bundled.
- **Frozen Hard-v2 32-Task Split:** Unseen harder SKY130 stress benchmarks (`benchmarks/hard_v2_rcpex_12.json` [28–38 devices, ngspice RC-PEX] and `benchmarks/hard_v2_macro_20.json` [44–72 devices, flat macros]) are also bundled for future headroom evaluation.
- **Local interactive GUI (`TSUMIKI-GUI`):** Installed with `pip install -e ".[dev]"` (uses the standard dependencies in `pyproject.toml` plus a running vLLM endpoint). Launch with `bash scripts/run_gui.sh`.

---

## Repository Layout

```
tsumiki/
├── tsumiki/           # TSUMIKI API v1.0, fail-closed bwrap sandbox, SKY130 backend, tsumiki/docs/API_DOC.md
├── verifier/          # Standalone GDS-only verifier (Magic DRC, Netgen LVS, ALW, ngspice RC-PEX)
├── benchmarks/        # 195 sanitized SKY130 tasks + 20 open ngspice RC-PEX testbenches
├── eval/              # OpenAI/vLLM multi-round harness (eval_vllm.py), non-LLM baselines, raw-GDS ablation
├── gui/               # TSUMIKI-GUI interactive web workbench + pre-compiled replays
├── examples/          # Runnable SKY130 OTA examples + end-to-end compile & signoff runner
├── tests/             # Unit tests and end-to-end Magic/Netgen/ngspice smoke tests
├── scripts/           # GUI launcher (run_gui.sh), vLLM serve scripts (serve_tsumiki_27b/9b.sh), clean-room auditor
├── pyproject.toml     # Package metadata and dependencies
└── CITATION.cff       # Machine-readable citation metadata (GitHub "Cite this repository")
```

---

## Citation

If you use TSUMIKI in your research, please cite:

```bibtex
@misc{yoshioka2026tsumiki,
    author        = {Yoshioka, Kentaro},
    title         = {TSUMIKI: Local Open-Weight LLMs for Analog IC Layout Behind the Foundry Firewall},
    year          = {2026},
    eprint        = {2612.03056},
    archivePrefix = {arXiv},
    primaryClass  = {cs.AR},
    url           = {https://arxiv.org/abs/2612.03056}
}
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
