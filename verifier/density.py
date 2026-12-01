"""Canonical task-fixed active device area (A_eff_um2) for SKY130 density rho."""
from __future__ import annotations

import hashlib
import json
import math
import re

VERSION = "sky130.density_canonical.1.0"

MOS_MODELS = {
    "sky130_fd_pr__nfet_01v8": "nfet",
    "sky130_fd_pr__nfet_01v8_lvt": "nfet",
    "sky130_fd_pr__nfet_03v3_nvt": "nfet",
    "sky130_fd_pr__nfet_05v0_nvt": "nfet",
    "sky130_fd_pr__nfet_g5v0d10v5": "nfet",
    "sky130_fd_pr__pfet_01v8": "pfet",
    "sky130_fd_pr__pfet_01v8_lvt": "pfet",
    "sky130_fd_pr__pfet_01v8_hvt": "pfet",
    "sky130_fd_pr__pfet_g5v0d10v5": "pfet",
}

FIXED_RESISTOR_WIDTHS = {
    "sky130_fd_pr__res_high_po_0p35": 0.35,
    "sky130_fd_pr__res_high_po_0p69": 0.69,
}


def _to_float(v, is_dim: bool = False) -> float:
    s = str(v)
    m = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(u|n)?", s)
    if not m:
        return float(v)
    x = float(m[1]) * ({"u": 1.0, "n": 0.001, None: 1.0}[m[2]] if is_dim else 1.0)
    return x


def canonical_effective_area(task: dict) -> dict:
    """Compute canonical task-fixed device active area A_eff_um2 for SKY130.

    Matches the unmodified SKY130 native PCell active diffusion footprint:
      - MOS:     m * (nf * w_finger * l + w_finger * (0.6 + (nf - 1) * 0.3))
      - Passive: m * w * l
    """
    rows = []
    for d in task.get("devices", []):
        model = str(d.get("model", ""))
        nf = int(d.get("nf", d.get("fingers", 1)) or 1)
        mult = int(d.get("m", d.get("mult", 1)) or 1)
        l = _to_float(d["l"], is_dim=True)
        if model in FIXED_RESISTOR_WIDTHS:
            w_finger = FIXED_RESISTOR_WIDTHS[model]
        else:
            w_finger = _to_float(d["w"], is_dim=True)
        if model in MOS_MODELS:
            # In task JSON, d['w'] is per-finger width (and total width = nf * w_finger)
            w_total = w_finger * nf
            sd_area = w_finger * (0.6 + (nf - 1) * 0.3)
            area = mult * (w_total * l + sd_area)
            rows.append({"name": d["name"], "model": model, "kind": "MOS", "area_um2": area})
        else:
            area = mult * w_finger * l
            rows.append({"name": d["name"], "model": model, "kind": "passive_WL", "area_um2": area})

    return {
        "version": VERSION,
        "A_eff_um2": math.fsum(r["area_um2"] for r in rows),
        "device_count": len(rows),
        "task_sha256": hashlib.sha256(
            json.dumps(task, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest(),
    }
