# TSUMIKI SKY130 Analog Layout Benchmark (253 Tasks, 154 Disjoint Families)

This directory contains the public **253-task open SKY130A analog & mixed-signal layout evaluation benchmark** spanning **154 pairwise-disjoint circuit families** for TSUMIKI. All benchmark specifications are Apache-2.0 licensed and contain **only sanitized task netlists, device parameters, ports, physical constraints, area bounds, and open ngspice RC-PEX testbenches** (no training data or reference solutions).

## Suite Breakdown

| Split File | Track | Tasks | Families | Description | Verification Gates |
| :--- | :--- | ---: | ---: | :--- | :--- |
| `easy_108.json` | **Leaf-164 (Easy)** | 108 | 39 | Single-block analog & AMS circuits (OTAs, comparators, current mirrors, bootstrap switches, DACs, VCO stages, references) | Magic DRC=0, Netgen LVS, unmerged W/L/nf/m structure, constraints, area bound, density (`rho >= 0.10`, aspect `<= 4.0`) |
| `medium_45.json` | **Leaf-164 (Medium-36) + Constrained-9** | 45 | 15 | Multi-block analog macros (**36** primary unconstrained tasks in Leaf-164 + **9** with explicit `min_width_um` power-rail constraints) | All Easy gates + multi-block constraints & power-rail width compliance |
| `rc_pex_20.json` | **Leaf-164 (Electrical)** | 20 | 20 | End-to-end post-layout electrical signoff suite (`benchmarks/pex_testbenches/`) | All Physical gates + native Magic R+C extraction (`cthresh 0`, `rthresh 0`, `extresist on`) + ngspice post-layout testbenches |
| `hard_16.json` | **Subsystem-16** | 16 | 16 | Complex 58–110-device mixed-signal & analog subsystems (3-opamp AFE, PMIC dual-LDO, async SAR ADC core, ADPLL, CIM readout, DSM, LVDS, pipeline MDAC) | Flat mask-only signoff (`rho >= 0.09`, aspect `<= 4.0`, Magic DRC=0, Netgen LVS) |
| `hard_frozen_6.json` | **Confirmation-6** | 6 | 6 | Additional unseen 70–90-device subsystems held out from hierarchical assembler development | Unmodified flat verifier + frozen M3–M5 assembler |
| `blind_elec_26.json` | **Blind-Elec-26** | 26 | 26 | Strictly blind post-layout RC-PEX topologies frozen with SHA-256 manifests prior to evaluation (`benchmarks/pex_testbenches_blind_elec_26/`, manifests in `benchmarks/blind_elec_manifests/`) | All Physical gates + zero-threshold Magic R+C extraction + ngspice post-layout testbenches |
| `hard_v2_macro_20.json` | **Stress-32 (Macro-20)** | 20 | 20 | Large 44–72-device flat analog/mixed-signal stress macros | Flat physical signoff |
| `hard_v2_rcpex_12.json` | **Stress-32 (Hard-12 RC-PEX)** | 12 | 12 | Harder 28–38-device post-layout RC-PEX stress circuits (`benchmarks/pex_testbenches_hard_v2/`) | Flat physical signoff + native Magic R+C extraction + ngspice post-layout testbenches |
| **Total** | | **253** | **154** | | |

## Frozen Blind-Elec-26 Provenance

`blind_elec_26.json` comprises 26 valid strictly blind post-layout electrical topologies spanning 26 disjoint circuit families constructed across two pre-registered, SHA-256-frozen waves (`12 + 18 = 30` topologies, after excluding 4 Wave-2 topologies whose post-layout specification tolerances were unsatisfiable; see `benchmarks/blind_elec_manifests/BLIND_ELEC_WAVE1_12_SHA256.json` and `BLIND_ELEC_WAVE2_30_SHA256.json`).

## Schema

Each JSON file has top-level metadata and a `"tasks"` list. Each entry contains:
- `task_id`: Unique benchmark identifier
- `family`: Circuit topology family
- `tier`: Complexity tier
- `split`: Benchmark split name
- `license`: `Apache-2.0`
- `task`: Full circuit specification (`id`, `subckt`, `ports`, `devices`, `netlist`, `constraints`, `area_bound_um2`, `area_ratio_limit`, `description`)
- `messages`: Single user prompt (`[{"role": "user", "content": "..."}]`) embedding `TASK_JSON`
- For electrical RC-PEX suites (`rc_pex_20.json`, `blind_elec_26.json`, `hard_v2_rcpex_12.json`): `pex: true`, `package_dir`, and `manifest_path`.
