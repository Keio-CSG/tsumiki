"""Canonical TSUMIKI API v1.0 sandbox execution + GDS-only Magic/Netgen/ngspice grader."""
from __future__ import annotations

import ast
import json
import os
import sys
import time
import traceback
from pathlib import Path

import klayout.db as k

from tsumiki.api import sandbox_v2
from tsumiki.api.layout_api_v2 import API_VERSION
from verifier import klayout_crosscheck, lvs_feedback
from verifier.pipeline import grade


def count_vias(gds_path: Path) -> dict[str, int]:
    ly = k.Layout()
    ly.read(str(gds_path))
    top = ly.top_cells()[0]
    res: dict[str, int] = {}
    for name, lp in [("licon", (66, 44)), ("mcon", (67, 44)), ("via1", (68, 44)), ("via2", (69, 44)), ("via3", (70, 44))]:
        idx = ly.find_layer(*lp)
        res[name] = len(list(top.begin_shapes_rec(idx))) if (idx is not None and idx >= 0) else 0
    return res


def extract_program_telemetry(program: str) -> dict[str, bool]:
    used = {
        "diff_pair_used": False,
        "shield_net_used": False,
        "power_bus_used": False,
        "power_ring_used": False,
        "align_block_used": False,
        "net_rule_used": False,
    }
    try:
        tree = ast.parse(program)
    except SyntaxError:
        return used
    method_map = {
        "diff_pair": "diff_pair_used",
        "shield_net": "shield_net_used",
        "power_bus": "power_bus_used",
        "power_ring": "power_ring_used",
        "align_block": "align_block_used",
        "net_rule": "net_rule_used",
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            key = method_map.get(node.func.attr)
            if key is not None:
                used[key] = True
    return used


def compact_pex_from_grade(grade_obj: dict):
    alw = grade_obj.get("ALW_style") or {}
    elec = alw.get("electrical") if isinstance(alw, dict) else None
    items = (elec or {}).get("items") if isinstance(elec, dict) else None
    if not items:
        return None
    failed, passed = [], []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        tname = entry.get("id", "test")
        measures = entry.get("measures") or {}
        for mname, mval in measures.items():
            if not isinstance(mval, dict):
                continue
            rec = {
                "test": tname,
                "metric": mname,
                "value": mval.get("value"),
                "limits": mval.get("limits"),
                "unit": mval.get("unit"),
                "pass": bool(mval.get("pass")),
            }
            (passed if rec["pass"] else failed).append(rec)
    if not failed and not passed:
        return None
    return {
        "passed_count": len(passed),
        "total_count": len(passed) + len(failed),
        "failed_metrics": failed[:10],
    }


def build_feedback(ex: dict, grade_obj: dict | None, kl: dict, verify_dir: Path | None, task: dict, functional_required: bool) -> dict:
    p = (grade_obj or {}).get("physical", {})
    a = (grade_obj or {}).get("ALW_style", {})
    drc_err = p.get("drc_errors")
    if isinstance(drc_err, str) and len(drc_err) > 1500:
        drc_err = drc_err[:1500] + "\n... [truncated]"
    lvs_sum = p.get("lvs_summary")
    if isinstance(lvs_sum, str) and len(lvs_sum) > 1500:
        lvs_sum = lvs_sum[:1500] + "\n... [truncated]"
    power_nets = ((a.get("quality") or {}).get("details") or {}).get("power", {}).get("nets")
    fb = {
        "round_result": {
            "exec": bool(ex.get("exec")),
            "execution_error": ex.get("error"),
            "returncode": ex.get("returncode"),
            "DRC_count": p.get("drc_count"),
            "DRC_errors": drc_err,
            "KLayout_pass": kl.get("pass") if isinstance(kl, dict) and not kl.get("not_run") else None,
            "LVS_match": p.get("lvs_match"),
            "LVS_summary": lvs_sum,
            "structure": p.get("structure"),
            "constraints": p.get("constraints"),
            "area_pass": p.get("area_pass"),
            "area_ratio": p.get("area_ratio"),
            "rho": a.get("rho"),
            "aspect_ratio": a.get("aspect_ratio"),
            "ALW_eligibility": a.get("eligibility"),
            "power_nets": power_nets,
        },
        "instructions": (
            "Use these deterministic verifier results to revise the layout. "
            "Return a complete replacement Python program defining build(c), and keep every task device and connection unchanged. "
            "For bold macro power rails and multi-cut vias, use c.power_ring()/c.power_bus() or c.net_rule(); "
            "use c.diff_pair() for differential nets, c.shield_net() for sensitive nets, and c.align_block() for multi-block floorplanning."
        ),
    }
    if verify_dir is not None and (verify_dir / "extracted.spice").exists():
        try:
            fb2 = lvs_feedback.augment_feedback(fb, verify_dir, task=task, max_chars=1800, even_if_drc_fail=True)
            if "LVS_detail" in fb2.get("round_result", {}):
                fb = fb2
                fb["round_result"]["LVS_summary"] = None
        except Exception:
            pass
    if functional_required and grade_obj:
        pex = compact_pex_from_grade(grade_obj)
        if pex is not None:
            fb["round_result"]["PEX_electrical"] = pex
    return fb


def grade_program(
    program: str,
    task: dict,
    out_dir: str | Path,
    *,
    functional_required: bool = False,
    manifest_path: str | Path | None = None,
    package_dir: str | Path | None = None,
    run_klayout: bool | None = None,
) -> dict:
    """Compile a TSUMIKI API v1.0 `build(c)` program in the sandbox and run GDS-only verification."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    prog_tel = extract_program_telemetry(program)
    sb_dir = out / "sandbox"
    ex = sandbox_v2.run_v2(program, task, sb_dir, level="L1", static=True)
    grade_obj = None
    kl: dict = {"pass": False, "not_run": "exec_failed"}
    verify_dir = None
    via_counts: dict[str, int] = {}
    power_wide_ok = False
    rho = None
    aspect_ratio = None
    stages = {
        "exec": bool(ex.get("exec")),
        "DRC": False,
        "LVS": False,
        "structure": False,
        "constraints": False,
        "area": False,
        "ALW_eligibility": False,
        "KLayout": False,
        "PEX": False if functional_required else True,
        "strict_pass": False,
        "full_pass": False,
        "power_wide_ok": False,
    }

    if run_klayout is None:
        run_klayout = os.environ.get("TSUMIKI_RUN_KLAYOUT", "1") != "0"

    if ex.get("exec"):
        gds = sb_dir / "output.gds"
        via_counts = count_vias(gds)
        manifest = json.loads(Path(manifest_path).read_text()) if manifest_path else {"pex_mode": "C", "tests": []}
        verify_dir = out / "physical"
        grade_obj = grade(gds, task, verify_dir, manifest=manifest, package=package_dir, diagnostic=False)
        p = grade_obj.get("physical", {})
        a = grade_obj.get("ALW_style", {})
        rho = a.get("rho")
        aspect_ratio = a.get("aspect_ratio")
        drc_ok = p.get("drc_count") == 0 and p.get("drc_pass") is True
        lvs_ok = bool(p.get("lvs_match"))
        struct_ok = bool(p.get("structure", {}).get("pass"))
        cons_ok = bool(p.get("constraints", {}).get("pass"))
        area_ok = bool(p.get("area_pass"))
        strict_ok = bool(p.get("strict_pass"))
        alw_ok = bool(a.get("eligibility"))
        pwnets = ((a.get("quality") or {}).get("details") or {}).get("power", {}).get("nets") or []
        power_wide_ok = bool(pwnets) and all(bool(x.get("M3_M4_min_width_0p6")) for x in pwnets)
        if not run_klayout:
            kl = {"pass": True, "not_run": "disabled_by_config"}
        elif strict_ok and alw_ok:
            kl = klayout_crosscheck.check(gds, out / "independent_KLayout")
        else:
            kl = {"pass": False, "not_run": "earlier_gate_failed"}
        kl_ok = bool(kl.get("pass"))
        pex_ok = True if not functional_required else bool(manifest.get("tests") and grade_obj.get("accepted"))
        full_ok = bool(strict_ok and alw_ok and kl_ok and pex_ok)
        stages.update(
            {
                "DRC": drc_ok,
                "LVS": lvs_ok,
                "structure": struct_ok,
                "constraints": cons_ok,
                "area": area_ok,
                "ALW_eligibility": alw_ok,
                "KLayout": kl_ok,
                "PEX": pex_ok,
                "strict_pass": strict_ok,
                "full_pass": full_ok,
                "power_wide_ok": power_wide_ok,
            }
        )

    fb = build_feedback(ex, grade_obj, kl, verify_dir, task, functional_required)
    telemetry = {
        **prog_tel,
        "power_wide_ok": power_wide_ok,
        "via_counts": via_counts,
        "rho": rho,
        "aspect_ratio": aspect_ratio,
    }
    res = {
        "task_id": task["id"],
        "family": task["family"],
        "api_version": API_VERSION,
        "stages": stages,
        "telemetry": telemetry,
        "via_counts": via_counts,
        "execution": ex,
        "grade": grade_obj,
        "independent_KLayout": kl,
        "feedback": fb,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }
    (out / "GRADE_RESULT.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
    return res


def main():
    req_path = Path(sys.argv[1])
    req = json.loads(req_path.read_text())
    program = Path(req["program_path"]).read_text()
    grade_program(
        program=program,
        task=req["task"],
        out_dir=req["out_dir"],
        functional_required=bool(req.get("functional_required", False)),
        manifest_path=req.get("manifest_path"),
        package_dir=req.get("package_dir"),
    )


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
