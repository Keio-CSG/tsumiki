"""GDS-only SKY130 DRC coverage addendum (URPM width & CAPM spacing)."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

import klayout.db as k

from verifier.pdk_config import get_pdk_config

VERSION = "sky130.drc_addendum.1.0"
RULES = {
    "urpm.1a": {"layer": [79, 20], "operation": "width", "um": 1.27},
    "capm.2a": {"layer": [89, 44], "operation": "space", "um": 0.84},
}


def check(path: str | Path) -> dict:
    ly = k.Layout()
    ly.read(str(path))
    tops = ly.top_cells()
    if len(tops) != 1:
        raise ValueError("Expected one GDS top")
    counts = {}
    for name, r in RULES.items():
        reg = k.Region(tops[0].begin_shapes_rec(ly.layer(*r["layer"]))).merged()
        distance = round(r["um"] / ly.dbu)
        if not math.isclose(distance * ly.dbu, r["um"], abs_tol=1e-9):
            raise ValueError("PDK threshold not representable at GDS DBU")
        edges = getattr(reg, r["operation"] + "_check")(distance, False, k.Region.Euclidian)
        counts[name] = edges.size()
    cfg = get_pdk_config()
    deck_sha = hashlib.sha256(cfg.klayout_drc.read_bytes()).hexdigest() if (cfg.klayout_drc and cfg.klayout_drc.is_file()) else None
    return {
        "version": VERSION,
        "pass": not any(counts.values()),
        "rules": counts,
        "gds_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
        "PDK_deck_sha256": deck_sha,
    }
