# TSUMIKI

**Analogue Circuit Layout Synthesis with Local Open-Weight Language Models Behind Foundry Firewalls**

[![Project Page](https://img.shields.io/badge/Project_Page-keio--csg.github.io%2Ftsumiki-0f766e.svg)](https://keio-csg.github.io/tsumiki/)
[![arXiv](https://img.shields.io/badge/arXiv-2612.03056-b31b1b.svg)](https://arxiv.org/abs/2612.03056)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![PDK](https://img.shields.io/badge/PDK-Open_SKY130A-green.svg)](https://github.com/google/skywater-pdk)
[![API](https://img.shields.io/badge/TSUMIKI_API-v1.0-orange.svg)](tsumiki/docs/API_DOC.md)
[![Hugging Face](https://img.shields.io/badge/Hugging_Face-TSUMIKI_Weights-yellow.svg)](https://huggingface.co/keio-csg/tsumiki-27b-lora)

> **Project Page:** https://keio-csg.github.io/tsumiki/ · **Preprint (arXiv):** https://arxiv.org/abs/2612.03056 · **Release:** `v3.0`

TSUMIKI (Japanese for *wooden building blocks*) is an open-source platform for **automated analogue and mixed-signal IC layout synthesis** with compact local open-weight language models. Rather than emitting fragile raw GDSII polygons or hiding layout decisions inside opaque circuit-specific generators, TSUMIKI decouples **schematic-bound floorplan intent** from foundry mask geometry: a local model writes concise Python specifying device grouping, symmetry, common-centroid interleaving, guard rings, power distribution and differential shielding, while a deterministic compiler instantiates unmodified foundry PCells and routes Manhattan interconnects inside an unprivileged Bubblewrap (`bwrap`) sandbox. An **independent mask-only verifier** grades solely the flat GDSII binary on disk using native Magic DRC, Netgen LVS, geometric constraints, active-area density (`ρ`), and zero-threshold native Magic R+C extraction followed by `ngspice` post-layout simulation.

---

## Headline Results (`v3.0`)

### 1. Open SKY130 Benchmark (`Leaf-164`, `Subsystem-16`, and `Blind-Elec-26`)

All models receive the identical unified API prompt, API documentation, task JSON, and **4-run × ≤5-round** budget under the unified flat mask-only verifier (`ρ >= 0.10` for leaf blocks, `ρ >= 0.09` for hierarchical subsystems):

| Model | Deployment | Easy (108)<br>best-of-4 | Medium (36)<br>best-of-4 | Electrical (20)<br>RC-PEX Bo4 | Leaf-164<br>Single-Run | Leaf-164<br>best-of-4 | Calls /<br>Solved | Subsystem-16<br>Hier. Bo4 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `Base-27B` (reasoning off) | Local (Qwen3.8-27B) | 28/108 (25.9%) | 11/36 (30.6%) | 5/20 (25.0%) | 10.4% | 44/164 (26.8%) | 71.2 | 0/16 (0.0%) |
| `Base-27B` (reasoning on) | Local (Qwen3.8-27B) | 60/108 (55.6%) | 20/36 (55.6%) | 12/20 (60.0%) | 27.4% | 92/164 (56.1%) | 32.1 | 0/16 (0.0%) |
| `claude-haiku-5-5` | Cloud API | 75/108 (69.4%) | 25/36 (69.4%) | 14/20 (70.0%) | 52.9% | 114/164 (69.5%) | 19.4 | 3/16 (18.8%) |
| `claude-sonnet-5-5` | Cloud API | 102/108 (94.4%) | 31/36 (86.1%) | **19/20 (95.0%)** | 77.7% | 152/164 (92.7%) | 12.4 | 7/16 (43.8%) |
| `gpt-6.1-terra` | Cloud API | 101/108 (93.5%) | 34/36 (94.4%) | **19/20 (95.0%)** | 79.1% | 154/164 (93.9%) | 12.5 | 10/16 (62.5%) |
| `gpt-6.1-sol` | Cloud API | **103/108 (95.4%)** | **35/36 (97.2%)** | **19/20 (95.0%)** | **88.9%** | **157/164 (95.7%)** | **9.4** | **15/16 (93.8%)** |
| **TSUMIKI-9B** (local) | Local (1 GPU) | 87/108 (80.6%) | 31/36 (86.1%) | 16/20 (80.0%) | 58.1% | 134/164 (81.7%) | 16.3 | 6/16 (37.5%) |
| **TSUMIKI-27B (local)** | **Local (1–2 GPUs)** | 100/108 (92.6%) | 34/36 (94.4%) | 18/20 (90.0%) | 69.1% | **152/164 (92.7%)** | 13.4 | **12/16 (75.0%)** |

- **Strictly blind post-layout electrical signoff (`Blind-Elec-26`, 26 SHA-256-frozen topologies):** Local **TSUMIKI-27B** reaches **22/26 (84.6%)** full RC-PEX signoff (`24/26` strict physical, `63.5%` single-run, `7.27` calls/solved) and single-GPU **TSUMIKI-9B** reaches **21/26 (80.8%)**, ahead of `Base-27B` (**16/26 [61.5%]**, `20.25` calls/solved) and budget-matched simulated annealing over the identical L3 compiler (**19/26 [73.1%]**, `11.79` calls/solved).
- **Non-LLM baselines on the identical L3 compiler:** Greedy row placement (`32.9%`), random legal sampling (`42.7%`), and budget-matched simulated annealing (`N=20`: `72.0%` on Leaf-164, `1/16` on Subsystem-16) all trail learned intent policies markedly.
- **Hierarchical subsystem scaling:** Flat synthesis collapses at 58–110 devices (`4/16` for `gpt-6.1-sol`, `0/16` for all other models), whereas constraint-preserving hierarchical composition restores **12/16 (75.0%)** for local TSUMIKI-27B (`2/6` on `Confirmation-6`).

### 2. Behind-the-Firewall Commercial & Restricted Process Transfer (0 Bytes to Cloud)

Holding the intent API fixed and swapping only the local compiler backend transfers the open-130-nm policy strictly on-premise under native Siemens Calibre DRC, LVS, xRC and Synopsys PrimeSim HSPICE:

- **16-nm FinFET (`Transfer-32`, restricted academic PDK):** Warm-starting on-premise self-play from SKY130 weights reaches **23/32 (71.9%)** Calibre signoff (`1,200` budget) vs. **9/32 (28.1%)** cold-start (**2.56×** higher signoff, exact McNemar *p* = 0.00052).
- **65-nm Planar CMOS (`Transfer-32` & `Expert-25`, commercial foundry PDK):** Local adaptation reaches **29/32 (90.6%)** on Transfer-32 (vs. **25/32 [78.1%]** cold-start) and **6/7 (85.7%)** on strictly unseen unmodified 1:1 human-tapeout schematics (`23/25` Feasibility-RL+CG, `22/25` Area-RL+CG; `1.00×` median xRC `C_tot` across all 25 blocks; `120/120` 5-corner HSPICE PVT passes; `4,800/4,800` Monte Carlo runs converged).
- **Layout-Dependent Device Physics (WPE Discovery):** On a 65-nm current-steering DAC that passed Calibre DRC, LVS and capacitance checks (`1.06×` expert), fragmented per-device well islands caused simulated bias current to surge `+323.8%` via well-proximity effects (`+345.7%` WPE vs. `-11.8%` LOD stress and `+0.31%` RC); merging the islands into a unified well sheet with 1–2 µm pullback eliminated the WPE runaway (`676.0 → 140.7 µA`) and recovered output impedance `26.5×` at `ΔC_tot = 0.00 fF`.

*(Commercial PDK backends, rule decks, fine-tuned commercial adapters, and layouts remain strictly on-premise and are never distributed.)*

---

## Architecture: Three Pillars

```
┌────────────────────────────────────────────────────────────────────────────┐
│  1. TSUMIKI API v1.0 (tsumiki/)                                            │
│     • Intent-level, schematic-bound task binding (no W/L/net re-typing)    │
│     • Device placement, shared-diffusion rows, guard rings, align_block    │
│     • Power rings/buses, diff_pair, shield_net + fail-closed bwrap sandbox │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ output.gds (flat GDSII only)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  2. Mask-Only Independent Verifier (verifier/)                             │
│     • Native Magic DRC + Netgen LVS + exact unmerged W/L/nf/m structure    │
│     • Symmetry, common-centroid matching, guard-ring, area & density (rho) │
│     • Zero-threshold Magic R+C extraction + ngspice post-layout testbenches│
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ Structured JSON feedback (multi-round)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  3. 253-Task Open SKY130 Benchmark & Eval Harnesses (benchmarks/, eval/)   │
│     • Leaf-164 (108+36+20) | Constrained-9 | Subsystem-16 | Confirmation-6 │
│     • Blind-Elec-26 (SHA-256 frozen) | Stress-32 (Macro-20 + Hard-12 PEX)  │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## Quickstart

### 1. Install Open-Source EDA Tools & SKY130A PDK (Linux Required for Sandbox)

TSUMIKI relies on standard open-source SKY130 tooling:
- **Magic** (native DRC + LVS / native R+C extraction)
- **Netgen** (LVS)
- **ngspice** (post-layout RC-PEX simulation, KLU recommended)
- **SKY130A PDK** (e.g., via [Volare](https://github.com/efabless/volare) or OpenLane)
- **bubblewrap (`bwrap`)** + `libseccomp` (**Linux only** — fail-closed execution sandbox)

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

This compiles [`examples/ota_2stage_miller.py`](examples/ota_2stage_miller.py) inside the fail-closed sandbox, runs Magic DRC + Netgen LVS + structural/constraint/density checks, extracts full native R+C parasitics, and simulates the AC open-loop & DC follower `ngspice` testbenches.

### 4. Run Unit & End-to-End Tests

```bash
pytest tests/test_unit.py
pytest tests/test_smoke_e2e.py
```

---

## 253-Task Open SKY130 Benchmark (154 Disjoint Families)

All 253 public tasks live under [`benchmarks/`](benchmarks/README.md) (and are mirrored on Hugging Face at [`keio-csg/tsumiki-sky130-bench`](https://huggingface.co/datasets/keio-csg/tsumiki-sky130-bench); Apache-2.0, sanitized evaluation inputs only — no training splits or reference solutions):

| Track | File | Tasks | Families | Verification |
| :--- | :--- | ---: | ---: | :--- |
| **Leaf-164 (Easy)** | `benchmarks/easy_108.json` | 108 | 39 | Magic DRC + Netgen LVS + Structure + Constraints + Density |
| **Leaf-164 (Medium-36) + Constrained-9** | `benchmarks/medium_45.json` | 45 | 15 | All Easy gates + multi-block constraints (**36** primary + **9** `min_width_um` power-rail constrained) |
| **Leaf-164 (Electrical)** | `benchmarks/rc_pex_20.json` | 20 | 20 | All Physical gates + native Magic R+C extraction + `ngspice` (`benchmarks/pex_testbenches/`) |
| **Subsystem-16** | `benchmarks/hard_16.json` | 16 | 16 | Flat mask-only signoff (`ρ >= 0.09`) on 58–110-device subsystems |
| **Confirmation-6** | `benchmarks/hard_frozen_6.json` | 6 | 6 | Additional 70–90-device unseen subsystems under frozen M3–M5 assembler |
| **Blind-Elec-26** | `benchmarks/blind_elec_26.json` | 26 | 26 | Strictly blind SHA-256-frozen RC-PEX topologies (`benchmarks/pex_testbenches_blind_elec_26/`) |
| **Stress-32 (Macro-20)** | `benchmarks/hard_v2_macro_20.json` | 20 | 20 | Large 44–72-device flat stress macros |
| **Stress-32 (Hard-12 RC-PEX)** | `benchmarks/hard_v2_rcpex_12.json` | 12 | 12 | 28–38-device stress RC-PEX circuits (`benchmarks/pex_testbenches_hard_v2/`) |
| **Total** | | **253** | **154** | |

---

## Pretrained Open Weights (Hugging Face)

All weights in the `v3.0` release are trained via **local verifier-guided self-play and reinforcement learning on open SKY130 netlists** (Apache-2.0):

| Model | Hugging Face Repo | Base Model & Precision | Hardware | SKY130 Performance |
| :--- | :--- | :--- | :--- | :--- |
| **TSUMIKI-27B-FP8 (Standalone)** | [`keio-csg/tsumiki-27b-fp8`](https://huggingface.co/keio-csg/tsumiki-27b-fp8) | Merged 128×128 Block-FP8 (`27.64 GiB`, no `--enable-lora` needed) | 1× 48–96-GB or 2× 24–32-GB GPUs | `24.7 tok/s` (1-req) / `89.6 tok/s` (4-req); `21/32` RC-PEX parity with BF16 (`17/20` Leaf-Elec + `4/12` Hard-12) |
| **TSUMIKI-27B-LoRA** | [`keio-csg/tsumiki-27b-lora`](https://huggingface.co/keio-csg/tsumiki-27b-lora) | `Qwen/Qwen3.8-27B` + `r=32` LoRA (`609 MB`) | 1× 48–96-GB or 2× 32-GB GPUs | `152/164 (92.7%)` Leaf-164 (`69.1%` 1-run), `12/16 (75.0%)` Subsystem-16, `22/26 (84.6%)` Blind-Elec-26 |
| **TSUMIKI-9B-LoRA** | [`keio-csg/tsumiki-9b-lora`](https://huggingface.co/keio-csg/tsumiki-9b-lora) | `Qwen/Qwen3.5-9B` + `r=32` LoRA (`223 MB`, distilled from TSUMIKI-27B) | 1× 12–32-GB GPU | `134/164 (81.7%)` Leaf-164 (`58.1%` 1-run), `6/16 (37.5%)` Subsystem-16, `21/26 (80.8%)` Blind-Elec-26 |

### Serving Locally with vLLM (Zero Cloud Inference)

Disable telemetry (`VLLM_NO_USAGE_STATS=1`, `DO_NOT_TRACK=1`, `HF_HUB_DISABLE_TELEMETRY=1`), and on air-gapped foundry servers also set `HF_HUB_OFFLINE=1` with local directories:

```bash
export VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1 HF_HUB_DISABLE_TELEMETRY=1

# Option 1: Standalone merged TSUMIKI-27B-FP8 (1x 48-GB+ or 2x 24-32 GB GPUs)
vllm serve keio-csg/tsumiki-27b-fp8 \
  --language-model-only \
  --served-model-name tsumiki-27b \
  --max-model-len 16384 \
  --port 8000

# Option 2: TSUMIKI-27B-LoRA on Qwen/Qwen3.8-27B (BF16 or FP8 base + r=32 LoRA)
vllm serve Qwen/Qwen3.8-27B \
  --tensor-parallel-size 2 \
  --max-model-len 16384 \
  --enable-lora \
  --max-lora-rank 32 \
  --lora-modules tsumiki-27b=keio-csg/tsumiki-27b-lora \
  --port 8000

# Option 3: Single-GPU TSUMIKI-9B-LoRA
bash scripts/serve_tsumiki_9b.sh                        # BF16 LoRA (1x 24-32 GB GPU)
# bash scripts/serve_tsumiki_9b_4bit.sh                 # 4-bit NF4 LoRA (~6.5 GiB, 1x 12-24 GB GPU)
```

### Running Evaluations

```bash
# 1. Evaluate a locally served model on Leaf-164 Easy
python eval/eval_vllm.py \
  --tasks-json benchmarks/easy_108.json \
  --out-dir runs/eval_easy \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --rounds 5 --seeds 4 --thinking-mode repair_only

# 2. Evaluate on Blind-Elec-26 post-layout RC-PEX signoff suite
python eval/eval_vllm.py \
  --tasks-json benchmarks/blind_elec_26.json \
  --out-dir runs/eval_blind_elec_26 \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --rounds 5 --seeds 4 --thinking-mode repair_only --functional-pex

# 3. Reproduce Subsystem-16 / Confirmation-6 Hierarchical Subcircuit Assembly
python eval/eval_hier_vllm.py \
  --tasks-json benchmarks/hard_16.json \
  --out-dir runs/eval_sub16_hier \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --seeds 4 --rounds 5 --temperature 0.6 --thinking-mode repair_only
```

### Reproducing Paper Results

- **Primary `Medium-36` subset:** `benchmarks/medium_45.json` contains all 45 Medium macros; the 36 primary Leaf-164 tasks are those without `min_width_um` power-rail constraints (the 9 power-rail-constrained tasks are retained in the same file).
- **Thinking mode:** Pass `--thinking-mode repair_only` for TSUMIKI-27B and TSUMIKI-9B (direct code on round 1, `<think>` diagnostics on repair rounds 2–5), `--thinking-mode off` for Base reasoning-off, and `--thinking-mode all` for Base reasoning-on.
- **Compiler robustness audit:** Replaying fixed Leaf-164 programs under stricter widened-rail spacing defaults reduces zero-repair pass rates across both local and frontier models (`43/164 [26.2%]` for TSUMIKI-27B, `80/164 [48.8%]` for `gpt-6.1-sol`); closed-loop verifier-guided repair without retraining recovers `+40.2 pp` for TSUMIKI-27B to `109/164 (66.5%)` full pass (`136/164 [82.9%]` strict DRC/LVS).

---

## Repository Layout

```
tsumiki/
├── tsumiki/           # TSUMIKI API v1.0, fail-closed bwrap sandbox, SKY130 backend, tsumiki/docs/API_DOC.md
├── verifier/          # Standalone mask-only verifier (Magic DRC, Netgen LVS, density, ngspice RC-PEX)
├── benchmarks/        # 253 sanitized SKY130 tasks (154 families), ngspice RC-PEX testbenches, Blind-Elec SHA-256 manifests
├── eval/              # OpenAI/vLLM multi-round harness, hierarchical assembler eval, non-LLM baselines, raw-GDS ablation
├── gui/               # TSUMIKI-GUI interactive web workbench
├── examples/          # Runnable SKY130 OTA examples + end-to-end compile & signoff runner
├── tests/             # Unit tests and end-to-end Magic/Netgen/ngspice smoke tests
├── scripts/           # GUI launcher, vLLM serve scripts (serve_tsumiki_27b/9b.sh), clean-room auditor
├── pyproject.toml     # Package metadata and dependencies
└── CITATION.cff       # Machine-readable citation metadata
```

---

## Citation

If you use TSUMIKI in your research, please cite:

```bibtex
@misc{yoshioka2026tsumiki,
    author        = {Yoshioka, Kentaro},
    title         = {Analogue circuit layout synthesis with local open-weight language models behind foundry firewalls},
    year          = {2026},
    eprint        = {2612.03056},
    archivePrefix = {arXiv},
    primaryClass  = {cs.AR},
    url           = {https://arxiv.org/abs/2612.03056}
}
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
