# TSUMIKI

**Local Open-Weight LLMs for Analog IC Layout Behind the Foundry Firewall**

[![arXiv](https://img.shields.io/badge/arXiv-2612.03056-b31b1b.svg)](https://arxiv.org/abs/2612.03056)
[![Project Page](https://img.shields.io/badge/Project_Page-keio--csg.github.io%2Ftsumiki-0f766e.svg)](https://keio-csg.github.io/tsumiki/)
[![Interactive Demo](https://img.shields.io/badge/Interactive_Demo-HF_Space-14b8a6.svg)](https://huggingface.co/spaces/keio-csg/tsumiki-demo)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![PDK](https://img.shields.io/badge/PDK-Open_SKY130A-green.svg)](https://github.com/google/skywater-pdk)
[![API](https://img.shields.io/badge/TSUMIKI_API-v1.0-orange.svg)](tsumiki/docs/API_DOC.md)
[![Hugging Face](https://img.shields.io/badge/Hugging_Face-TSUMIKI_LoRA-yellow.svg)](https://huggingface.co/keio-csg/tsumiki-27b-lora)

> **arXiv:** https://arxiv.org/abs/2612.03056 · **Project Page:** https://keio-csg.github.io/tsumiki/ · **Interactive Demo (Pre-Compiled SKY130 Showcase):** https://huggingface.co/spaces/keio-csg/tsumiki-demo *(clone locally & run `bash scripts/run_gui.sh` for live LLM synthesis)*

TSUMIKI is an open-source research platform for **automated analog and mixed-signal IC layout synthesis** with local open-weight language models and placement algorithms. Rather than emitting fragile raw GDSII polygons or hiding layout decisions inside opaque circuit-specific generators, TSUMIKI exposes a **device-level, task-bound Python placement API (`TSUMIKI API v1.0`)** backed by unmodified open SKY130 PCells, paired with an **independent GDS-only physical & electrical signoff verifier** (Magic DRC, Netgen LVS, unmerged structural correspondence, physical constraints, canonical ALW density, and ngspice post-layout RC-PEX).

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
│     • Typed task binding from SPICE/JSON (no W/L/net re-typing)            │
│     • Device placement, shared-diffusion rows, guard rings, align_block    │
│     • Power rings/buses, diff_pair, shield_net + fail-closed bwrap sandbox │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ output.gds (GDSII only)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  2. GDS-Only Independent Verifier (verifier/)                              │
│     • Magic DRC + SKY130 coverage addendum + optional KLayout DRC          │
│     • Netgen LVS + exact unmerged W/L/nf/m structural correspondence       │
│     • Symmetry, matching, guard-ring, area & canonical ALW density (rho)   │
│     • Magic native RC extraction + ngspice post-layout testbenches         │
└───────────────────────────────────┬────────────────────────────────────────┘
                                    │ Deterministic feedback (multi-round)
                                    ▼
┌────────────────────────────────────────────────────────────────────────────┐
│  3. 189-Task Open SKY130 Benchmark & Eval Harnesses (benchmarks/, eval/)   │
│     • Easy (108) | Medium (45) | Hard (16) | RC-PEX Signoff (20)           │
│     • OpenAI/vLLM multi-round eval, non-LLM baselines, raw-GDS ablation    │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## Quickstart

### 1. Install Open-Source EDA Tools & SKY130A PDK

TSUMIKI relies on standard open-source SKY130 tooling:
- **Magic** (DRC + LVS / native RC extraction)
- **Netgen** (LVS)
- **ngspice** (post-layout RC-PEX simulation, KLU recommended)
- **SKY130A PDK** (e.g., via [Volare](https://github.com/efabless/volare) or OpenLane)
- **bubblewrap (`bwrap`)** + `libseccomp` (Linux fail-closed execution sandbox)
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

## 189-Task Open SKY130 Benchmark

All 189 tasks live under [`benchmarks/`](benchmarks/README.md) (Apache-2.0, sanitized evaluation inputs only — no training splits or reference solutions):

| Tier | File | Tasks | Scope | Verification |
| :--- | :--- | ---: | :--- | :--- |
| **Easy** | `benchmarks/easy_108.json` | 108 | Single-block analog circuits (OTAs, comparators, current mirrors, switches, DACs, oscillators, references) | Magic DRC + Netgen LVS + Structure + Constraints + ALW |
| **Medium** | `benchmarks/medium_45.json` | 45 | Multi-block analog macros (**36** unconstrained + **9** with explicit `min_width_um` power-rail constraints) | All Easy gates + multi-block power-rail checks |
| **Hard** | `benchmarks/hard_16.json` | 16 | Complex 58–110 device mixed-signal & analog subsystems (3-opamp AFE, PMIC dual-LDO, SAR ADC, ADPLL, DSM, LVDS, pipeline MDAC) | All Medium gates at subsystem scale |
| **Hard Frozen-6** | `benchmarks/hard_frozen_6.json` | 6 | Additional 70–90 device unseen subsystems held out from hierarchical assembler development | Unmodified flat verifier + frozen assembler |
| **RC-PEX** | `benchmarks/rc_pex_20.json` | 20 | End-to-end post-layout signoff suite (`benchmarks/pex_testbenches/`) | All Physical gates + Magic native RC extraction + ngspice testbenches |
| **Total** | | **195** | | |

---

## Pretrained LoRA Weights (Hugging Face)

Open LoRA adapters trained for TSUMIKI API v1.0 are published on Hugging Face:

| Adapter | Hugging Face Model Card | Base Architecture | Role |
| :--- | :--- | :--- | :--- |
| **TSUMIKI-27B-LoRA** | [`arutema47/tsumiki-27b-lora`](https://huggingface.co/arutema47/tsumiki-27b-lora) | 27B dense model (PEFT LoRA) | Primary high-accuracy analog layout generator & multi-round repairer |
| **TSUMIKI-9B-LoRA** | [`arutema47/tsumiki-9b-lora`](https://huggingface.co/arutema47/tsumiki-9b-lora) | 9B dense model (PEFT LoRA) | Compact single-GPU analog layout generator |

### Serving with vLLM + LoRA

```bash
vllm serve <BASE_MODEL_ID> \
  --enable-lora \
  --max-lora-rank 64 \
  --lora-modules tsumiki-27b=arutema47/tsumiki-27b-lora \
  --port 8000
```

Or loading directly with Hugging Face `transformers` + `peft`:

```python
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import PeftModel

base_model = AutoModelForCausalLM.from_pretrained("<BASE_MODEL_ID>", device_map="auto")
model = PeftModel.from_pretrained(base_model, "arutema47/tsumiki-27b-lora")
tokenizer = AutoTokenizer.from_pretrained("<BASE_MODEL_ID>")
```

### Running Evaluations

```bash
# 1. Evaluate a vLLM-served model (multi-round with deterministic Magic/Netgen feedback)
python eval/eval_vllm.py \
  --tasks-json benchmarks/easy_108.json \
  --out-dir runs/eval_easy \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --rounds 5 --seeds 4

# 2. Evaluate on the 20-task RC-PEX post-layout signoff suite
python eval/eval_vllm.py \
  --tasks-json benchmarks/rc_pex_20.json \
  --out-dir runs/eval_rc_pex \
  --base-url http://127.0.0.1:8000 \
  --model-name tsumiki-27b \
  --rounds 5 --seeds 4 --functional-pex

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
  --model-name <MODEL_NAME>
```

---

## Repository Layout

```
tsumiki/
├── tsumiki/           # TSUMIKI API v1.0, fail-closed sandbox, SKY130 backend, API_DOC.md
├── verifier/          # Standalone GDS-only verifier (Magic DRC, Netgen LVS, ALW, ngspice RC-PEX)
├── benchmarks/        # 189 sanitized SKY130 tasks + 20 open ngspice RC-PEX testbenches
├── eval/              # OpenAI/vLLM multi-round harness, non-LLM baselines, raw-GDS ablation
├── examples/          # Runnable SKY130 OTA examples + end-to-end compile & signoff runner
├── tests/             # Unit tests and end-to-end Magic/Netgen/ngspice smoke tests
└── scripts/           # Automated clean-room & repository integrity auditor
```

---

## Citation

If you use TSUMIKI in your research, please cite:

```bibtex
@article{yoshioka2026tsumiki,
  title   = {TSUMIKI: Local Open-Weight LLMs for Analog IC Layout Behind the Foundry Firewall},
  author  = {Yoshioka, Kentaro},
  journal = {arXiv preprint arXiv:2612.03056},
  year    = {2026},
  url     = {https://keio-csg.github.io/tsumiki/}
}
```

## License

Apache License 2.0 — see [LICENSE](LICENSE).
