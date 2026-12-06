"""Grade an already-assembled flat GDS file through the unmodified TSUMIKI GDS-only verifier."""
from __future__ import annotations

import json
import shutil
import sys
import time
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from verifier.grade_one import count_vias
from verifier.pipeline import grade


def grade_flat_gds(gds: Path, task: dict, out: Path) -> dict:
    """Run full flat GDS-only verification (Magic DRC + Netgen LVS + structure + constraints + ALW)."""
    gds = Path(gds).resolve()
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    via_counts = count_vias(gds)
    manifest = {"pex_mode": "C", "tests": []}
    verify_dir = out / "physical"
    if verify_dir.exists():
        shutil.rmtree(verify_dir)
    grade_obj = grade(gds, task, verify_dir, manifest=manifest, package=None, diagnostic=False)

    p = grade_obj.get("physical", {})
    a = grade_obj.get("ALW_style", {})
    rho = a.get("rho")
    aspect_ratio = a.get("aspect_ratio")
    drc_count = p.get("drc_count")
    drc_ok = drc_count == 0 and p.get("drc_pass") is True
    lvs_ok = bool(p.get("lvs_match"))
    struct_ok = bool(p.get("structure", {}).get("pass"))
    cons_ok = bool(p.get("constraints", {}).get("pass"))
    area_ok = bool(p.get("area_pass"))
    strict_ok = bool(p.get("strict_pass"))
    alw_ok = bool(a.get("eligibility"))
    pwnets = ((a.get("quality") or {}).get("details") or {}).get("power", {}).get("nets") or []
    power_wide_ok = bool(pwnets) and all(bool(x.get("M3_M4_min_width_0p6")) for x in pwnets)
    full_ok = bool(strict_ok and alw_ok)

    stages = {
        "exec": True,
        "DRC": drc_ok,
        "LVS": lvs_ok,
        "structure": struct_ok,
        "constraints": cons_ok,
        "area": area_ok,
        "ALW_eligibility": alw_ok,
        "KLayout": True,
        "PEX": True,
        "strict_pass": strict_ok,
        "full_pass": full_ok,
        "power_wide_ok": power_wide_ok,
    }

    res = {
        "task_id": task["id"],
        "family": task["family"],
        "gds_path": str(gds),
        "stages": stages,
        "drc_count": drc_count,
        "drc_errors": (p.get("drc_errors") or "")[:3000],
        "lvs_match": lvs_ok,
        "structure": p.get("structure"),
        "constraints": p.get("constraints"),
        "geometry_errors": p.get("geometry_errors"),
        "area_um2": p.get("area_um2"),
        "area_bound_um2": p.get("area_bound_um2"),
        "effective_area_um2": a.get("effective_area_um2"),
        "rho": rho,
        "aspect_ratio": aspect_ratio,
        "morphology": a.get("morphology"),
        "power_nets": pwnets,
        "via_counts": via_counts,
        "grade_error": p.get("error"),
        "elapsed_seconds": round(time.monotonic() - t0, 3),
        "grade": grade_obj,
    }
    (out / "FLAT_GRADE_RESULT.json").write_text(
        json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return res


def main():
    req_path = Path(sys.argv[1])
    req = json.loads(req_path.read_text(encoding="utf-8"))
    grade_flat_gds(Path(req["gds_path"]), req["task"], Path(req["out_dir"]))


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:
        out = Path(json.loads(Path(sys.argv[1]).read_text())["out_dir"])
        out.mkdir(parents=True, exist_ok=True)
        (out / "INFRA_ERROR.json").write_text(
            json.dumps({"error": repr(e), "traceback": traceback.format_exc()}, indent=2) + "\n"
        )
        raise
