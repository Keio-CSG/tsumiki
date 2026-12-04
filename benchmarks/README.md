# TSUMIKI SKY130 Analog Layout Benchmark (195 Tasks)

This directory contains the public **195-task open SKY130A analog & mixed-signal layout evaluation benchmark** for TSUMIKI. All benchmark specifications are Apache-2.0 licensed and contain **only task netlists, device parameters, ports, physical constraints, area bounds, and open ngspice RC-PEX testbenches** (no training data or reference solutions).

## Tier Breakdown

| Split File | Tier | Tasks | Description | Verification Gates |
| :--- | :--- | ---: | :--- | :--- |
| `easy_108.json` | **Easy** | 108 | Single-block analog & AMS circuits (OTAs, comparators, current mirrors, bootstrap switches, DACs, VCO delay stages, references) | Magic DRC=0, Netgen LVS, unmerged W/L/nf/m structure, constraints, area bound, ALW (`rho >= 0.10`, aspect `<= 4.0`) |
| `medium_45.json` | **Medium** | 45 | Multi-block analog macros (**36** primary unconstrained + **9** with explicit `min_width_um` power-rail constraints) | All Easy gates + multi-block constraints & power-rail width compliance |
| `hard_16.json` | **Hard** | 16 | Complex 58–110 device mixed-signal & analog subsystems (multi-opamp AFE, PMIC dual-LDO, async SAR ADC core, ADPLL, CIM readout, DSM, LVDS, pipeline MDAC) | All Medium gates at subsystem scale |
| `hard_frozen_6.json` | **Hard Frozen-6** | 6 | Additional unseen 70–90 device subsystems authored after freezing the hierarchical assembler | Unmodified flat verifier + frozen assembler |
| `rc_pex_20.json` | **RC-PEX** | 20 | End-to-end post-layout electrical signoff suite (2-stage Miller OTA, folded/telescopic cascode OTAs, rail-to-rail OTA, class-AB buffer, LDO, instrumentation amp, active RC LPF, dynamic/double-tail comparators, ring/LC VCOs, CDAC/IDAC/R-2R DACs, bandgap, Wilson/cascode mirrors) | All Physical gates + Magic native RC parasitic extraction (`cthresh 0`, `rthresh 0`) + ngspice post-layout testbenches in `pex_testbenches/` |
| **Total** | | **195** | | |

## Schema

Each JSON file has top-level metadata and a `"tasks"` list. Each entry contains:
- `task_id`: Unique benchmark identifier
- `family`: Circuit topology family
- `tier`: Complexity tier
- `split`: One of `easy`, `medium`, `hard`, `rc_pex`
- `license`: `Apache-2.0`
- `task`: Full circuit specification (`id`, `subckt`, `ports`, `devices`, `netlist`, `constraints`, `area_bound_um2`, `area_ratio_limit`, `description`)
- `messages`: Single user prompt (`[{"role": "user", "content": "..."}]`) embedding `TASK_JSON`
- For `rc_pex_20.json`: `pex: true`, `package_dir` (`benchmarks/pex_testbenches/<task_id>`), and `manifest_path` (`benchmarks/pex_testbenches/<task_id>/pex_manifest.json`).
