"""SPICE subckt parser, open SKY130 benchmark task loader, and schematic graph builder."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
RC_PEX_20_PATH = REPO_ROOT / "benchmarks/rc_pex_20.json"
MEDIUM_45_PATH = REPO_ROOT / "benchmarks/medium_45.json"

_POWER_NAMES = {
    "VDD", "VSS", "GND", "VPWR", "VGND", "AVDD", "AVSS", "DVDD", "DVSS", "VCC", "VEE",
}

_FRIENDLY_NAMES: dict[str, dict[str, str]] = {
    "pex_folded_cascode": {"en": "[RC-PEX] Folded-Cascode OTA (Fig. 7)", "ja": "[RC-PEX] フォールデッドカスコード OTA (Fig. 7)"},
    "pex_ota_2stage_miller": {"en": "[RC-PEX] 2-Stage Miller OTA", "ja": "[RC-PEX] 2段 Miller OTA"},
    "pex_ota_5t_diff": {"en": "[RC-PEX] 5T Differential OTA (Fig. 1)", "ja": "[RC-PEX] 5T 差動 OTA (Fig. 1)"},
    "pex_ring_vco_3stg": {"en": "[RC-PEX] 3-Stage Ring VCO", "ja": "[RC-PEX] 3段リング VCO"},
    "pex_ring_vco_5stg_tuning": {"en": "[RC-PEX] 5-Stage Tunable Ring VCO", "ja": "[RC-PEX] 5段可変リング VCO"},
    "pex_dyn_comparator": {"en": "[RC-PEX] StrongARM Dynamic Comparator", "ja": "[RC-PEX] StrongARM コンパレータ"},
    "pex_double_tail_comp": {"en": "[RC-PEX] Double-Tail Dynamic Comparator", "ja": "[RC-PEX] ダブルテールコンパレータ"},
    "pex_r2r_dac_3b": {"en": "[RC-PEX] 3-Bit R-2R DAC", "ja": "[RC-PEX] 3-bit R-2R DAC"},
    "pex_cdac_4b_mim": {"en": "[RC-PEX] 4-Bit MIM CDAC", "ja": "[RC-PEX] 4-bit MIM CDAC"},
    "pex_idac_4b_steer": {"en": "[RC-PEX] 4-Bit Current-Steering IDAC", "ja": "[RC-PEX] 4-bit 電流ステアリング IDAC"},
    "pex_cmos_sub_bandgap_ref": {"en": "[RC-PEX] CMOS Sub-Bandgap Reference", "ja": "[RC-PEX] CMOS 基準電圧源"},
    "pex_ldo_pass_reg": {"en": "[RC-PEX] LDO Pass Regulator", "ja": "[RC-PEX] LDO レギュレータ"},
    "pex_diff_instr_amp": {"en": "[RC-PEX] Diff Instrumentation Amp (INA)", "ja": "[RC-PEX] 差動計装アンプ (INA)"},
    "pex_telescopic_cascode_ota": {"en": "[RC-PEX] Telescopic Cascode OTA", "ja": "[RC-PEX] テレスコピックカスコード OTA"},
    "pex_rail2rail_dual_ota": {"en": "[RC-PEX] Rail-to-Rail Dual OTA", "ja": "[RC-PEX] Rail-to-Rail デュアル OTA"},
    "pex_active_rc_lpf": {"en": "[RC-PEX] Active RC Low-Pass Filter", "ja": "[RC-PEX] アクティブ RC LPF"},
    "pex_improved_wilson_mirror_bank": {"en": "[RC-PEX] Improved Wilson Mirror Bank", "ja": "[RC-PEX] 改良ウィルソンミラーバンク"},
    "pex_class_ab_output_buf": {"en": "[RC-PEX] Class-AB Output Buffer", "ja": "[RC-PEX] Class-AB 出力バッファ"},
    "pex_neg_gm_lc_vco": {"en": "[RC-PEX] Neg-gm LC-VCO Core", "ja": "[RC-PEX] 負性gm LC-VCO コア"},
    "pex_cascode_mirror": {"en": "[RC-PEX] Cascode Current Mirror", "ja": "[RC-PEX] カスコードカレントミラー"},
}

_SHOWCASE_ORDER = list(_FRIENDLY_NAMES.keys())


def is_power_net(name: str) -> bool:
    u = str(name).upper()
    return u in _POWER_NAMES or u.startswith(("VDD_", "VSS_", "GND_", "AVDD", "AVSS", "DVDD", "DVSS"))


def _parse_num_um(raw: str, default: float) -> float:
    s = str(raw).strip().lower()
    if not s:
        return default
    mult = 1.0
    if s.endswith("u") or s.endswith("um"):
        s = s.rstrip("m").rstrip("u")
        mult = 1.0
    elif s.endswith("n") or s.endswith("nm"):
        s = s.rstrip("m").rstrip("n")
        mult = 1e-3
    elif s.endswith("m"):
        s = s[:-1]
        mult = 1e3
    try:
        val = float(s) * mult
        if 0 < val < 1e-3:
            val *= 1e6
        return round(val, 6)
    except ValueError:
        return default


def _infer_kind_and_model(tok: str) -> tuple[str, str]:
    low = tok.lower()
    if "pfet" in low or "pmos" in low:
        model = tok if tok.startswith("sky130_fd_pr__") else "sky130_fd_pr__pfet_01v8"
        return "pfet", model
    if "nfet" in low or "nmos" in low:
        model = tok if tok.startswith("sky130_fd_pr__") else "sky130_fd_pr__nfet_01v8"
        return "nfet", model
    if "mim" in low or "cap" in low:
        model = tok if tok.startswith("sky130_fd_pr__") else "sky130_fd_pr__cap_mim_m3_1"
        return "mim", model
    if "res" in low:
        if "0p69" in low:
            return "res", "sky130_fd_pr__res_high_po_0p69"
        model = tok if tok.startswith("sky130_fd_pr__") else "sky130_fd_pr__res_high_po_0p35"
        return "res", model
    raise ValueError(f"Unsupported or unknown SKY130 device model: {tok!r}")


def parse_spice_to_task(spice_text: str, task_id: str = "custom_circuit") -> dict[str, Any]:
    """Parse a SPICE .subckt text into a TSUMIKI API v1.0 task dictionary."""
    raw_lines: list[str] = []
    for ln in spice_text.splitlines():
        s = ln.strip()
        if not s or s.startswith("*"):
            continue
        if s.startswith("+") and raw_lines:
            raw_lines[-1] += " " + s[1:].strip()
        else:
            raw_lines.append(s)

    subckt_name = "TOP"
    ports: list[str] = []
    devices: list[dict[str, Any]] = []
    in_subckt = False
    saw_subckt = False

    for line in raw_lines:
        parts = line.split()
        if not parts:
            continue
        head = parts[0].lower()
        if head == ".subckt":
            saw_subckt = True
            in_subckt = True
            subckt_name = parts[1] if len(parts) > 1 else "TOP"
            ports = parts[2:]
            continue
        if head == ".ends":
            in_subckt = False
            continue
        if saw_subckt and not in_subckt:
            continue
        if parts[0][0].upper() not in ("X", "M", "R", "C"):
            continue

        param_start = next((i for i, p in enumerate(parts[1:], 1) if "=" in p), len(parts))
        if param_start < 3:
            raise ValueError(f"Cannot parse device line: {line}")
        model_tok = parts[param_start - 1]
        nets = parts[1 : param_start - 1]
        kind, model = _infer_kind_and_model(model_tok)
        props = {p.split("=", 1)[0].lower(): p.split("=", 1)[1] for p in parts[param_start:] if "=" in p}

        raw_name = parts[0]
        dev_name = raw_name[1:] if len(raw_name) > 1 and raw_name[0].upper() in ("X", "M") else raw_name

        if kind in ("nfet", "pfet"):
            if len(nets) != 4:
                raise ValueError(f"FET {raw_name} must have 4 nets (D G S B), got {nets}")
            nf = int(float(props.get("nf", "1")))
            m = int(float(props.get("m", "1")))
            w_total = _parse_num_um(props.get("w", "1"), 1.0)
            l_val = _parse_num_um(props.get("l", "0.15"), 0.15)
            devices.append({
                "name": dev_name, "kind": kind, "model": model, "nets": nets,
                "w": w_total, "l": l_val, "nf": nf, "m": m,
            })
        elif kind == "mim":
            if len(nets) != 2:
                raise ValueError(f"MIM cap {raw_name} must have 2 nets (P N), got {nets}")
            m = int(float(props.get("m", "1")))
            w_val = _parse_num_um(props.get("w", "2"), 2.0)
            l_val = _parse_num_um(props.get("l", str(w_val)), w_val)
            devices.append({
                "name": dev_name, "kind": "mim", "model": model, "nets": nets,
                "w": w_val, "l": l_val, "nf": 1, "m": m,
            })
        elif kind == "res":
            if len(nets) != 3:
                raise ValueError(f"Resistor {raw_name} must have 3 nets (P N B), got {nets}")
            m = int(float(props.get("m", "1")))
            w_val = 0.69 if model.endswith("0p69") else 0.35
            l_val = _parse_num_um(props.get("l", "2.0"), 2.0)
            devices.append({
                "name": dev_name, "kind": "res", "model": model, "nets": nets,
                "w": w_val, "l": l_val, "nf": 1, "m": m,
            })

    if not devices:
        raise ValueError("No supported devices found in SPICE netlist.")

    if not ports:
        seen = []
        for d in devices:
            for n in d["nets"]:
                if n not in seen:
                    seen.append(n)
        ports = seen

    body_lines = []
    for d in devices:
        base = f"X{d['name']} {' '.join(d['nets'])} {d['model']} w={d['w']} l={d['l']}"
        if d["kind"] in ("nfet", "pfet"):
            base += f" nf={d['nf']} m={d['m']}"
        elif d["m"] > 1:
            base += f" m={d['m']}"
        body_lines.append(base)

    norm_netlist = f".subckt {subckt_name} {' '.join(ports)}\n" + "\n".join(body_lines) + f"\n.ends {subckt_name}\n"

    return {
        "id": re.sub(r"[^A-Za-z0-9_.-]+", "_", task_id).strip("_") or "custom_circuit",
        "tier": "custom",
        "family": "custom",
        "subckt": subckt_name,
        "ports": ports,
        "devices": devices,
        "netlist": norm_netlist,
        "constraints": {
            "guard_rings": True,
            "symmetric_pairs": [],
            "matching_groups": [],
            "dummies": [],
            "net_classes": {},
            "differential_nets": [],
            "coupling_pairs": [],
            "max_aspect_ratio": 4,
        },
        "area_bound_um2": max(400.0, sum(max(12.0, d["w"] * d["l"] * d["m"] * 25.0) for d in devices)),
        "area_ratio_limit": 1.5,
        "api_level": "L1-typed",
        "has_pex": False,
    }


def _load_suite_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if RC_PEX_20_PATH.is_file():
        raw = json.loads(RC_PEX_20_PATH.read_text(encoding="utf-8"))
        entries.extend(raw["tasks"] if isinstance(raw, dict) and "tasks" in raw else raw)

    order_map = {tid: idx for idx, tid in enumerate(_SHOWCASE_ORDER)}
    return sorted(
        entries,
        key=lambda e: (order_map.get(e.get("task_id", ""), 999), -len((e.get("task") or e).get("devices", []))),
    )


def list_builtin_tasks() -> list[dict[str, Any]]:
    """List the 20 open SKY130 RC-PEX analog/mixed-signal showcase tasks."""
    items: list[dict[str, Any]] = []
    for entry in _load_suite_entries():
        tid = entry.get("task_id") or entry.get("task", {}).get("id", "")
        task_obj = entry.get("task", entry)
        labels = _FRIENDLY_NAMES.get(tid, {"en": tid, "ja": tid})
        manifest_path = entry.get("manifest_path")
        pex_specs: list[str] = []
        if manifest_path:
            mp = (REPO_ROOT / manifest_path) if not Path(manifest_path).is_absolute() else Path(manifest_path)
            if not mp.is_file():
                mp = REPO_ROOT / "benchmarks" / manifest_path
            if mp.is_file():
                try:
                    mdata = json.loads(mp.read_text(encoding="utf-8"))
                    for t in mdata.get("tests", []):
                        for m in t.get("measures", []):
                            pex_specs.append(m.get("name", ""))
                except Exception:
                    pass
        items.append({
            "id": tid,
            "label_en": labels["en"],
            "label_ja": labels["ja"],
            "tier": "RC-PEX",
            "family": entry.get("family", ""),
            "device_count": len(task_obj.get("devices", [])),
            "port_count": len(task_obj.get("ports", [])),
            "has_pex": True,
            "pex_metrics": pex_specs,
            "source": "rc_pex_20",
        })
    return items


def load_task_by_id(task_id: str) -> dict[str, Any]:
    """Load one open SKY130 benchmark task with resolved paths and canonical messages."""
    for entry in _load_suite_entries():
        tid = entry.get("task_id") or entry.get("task", {}).get("id", "")
        if tid != task_id:
            continue
        task = dict(entry.get("task", entry))
        task["id"] = tid
        labels = _FRIENDLY_NAMES.get(tid, {"en": tid, "ja": tid})
        task["label_en"] = labels["en"]
        task["label_ja"] = labels["ja"]
        for key in ("package_dir", "manifest_path"):
            val = entry.get(key)
            if val:
                p = Path(val)
                if not p.is_absolute():
                    cand = REPO_ROOT / val
                    if not cand.exists():
                        cand = REPO_ROOT / "benchmarks" / val
                    p = cand
                task[key] = str(p.resolve()) if p.exists() else val
        task["has_pex"] = bool(task.get("package_dir") and task.get("manifest_path"))
        if entry.get("messages"):
            task["canonical_messages"] = entry["messages"]
        return task
    raise FileNotFoundError(f"Task not found: {task_id!r}")


def build_schematic_graph(task: dict[str, Any]) -> dict[str, Any]:
    """Delegate to topology-aware analog schematic layout engine."""
    from gui.schematic_layout import build_analog_schematic
    return build_analog_schematic(task)
