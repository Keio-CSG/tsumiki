"""Subprocess worker for TSUMIKI DRC/LVS/KLayout/ALW/RC-PEX or lightweight geometric grading."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import klayout.db as k

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def count_vias(gds_path: Path) -> dict[str, int]:
    ly = k.Layout()
    ly.read(str(gds_path))
    top = ly.top_cells()[0]
    res: dict[str, int] = {}
    for name, lp in [("licon", (66, 44)), ("mcon", (67, 44)), ("via1", (68, 44)), ("via2", (69, 44)), ("via3", (70, 44))]:
        idx = ly.find_layer(*lp)
        res[name] = len(list(top.begin_shapes_rec(idx))) if (idx is not None and idx >= 0) else 0
    return res


def _lightweight_gds_grade(gds_path: Path, task: dict[str, Any], t0: float) -> dict[str, Any]:
    """Pure KLayout/Python geometry, area, density, and pin-label verification when Magic/Netgen are absent."""
    ly = k.Layout()
    ly.read(str(gds_path))
    top = ly.top_cells()[0]
    top.flatten(-1)
    scale = ly.dbu

    tb = top.bbox()
    w = max(1e-6, (tb.right - tb.left) * scale) if not tb.empty() else 0.0
    h = max(1e-6, (tb.top - tb.bottom) * scale) if not tb.empty() else 0.0
    area_um2 = round(w * h, 2)
    aspect = round(max(w / h, h / w), 2) if (w > 0 and h > 0) else 1.0
    bound = float(task.get("area_bound_um2") or max(area_um2, 1.0))
    ratio_limit = float(task.get("area_ratio_limit") or 1.5)
    area_ratio = round(area_um2 / bound, 3) if bound > 0 else 1.0
    area_pass = area_ratio <= ratio_limit

    # Compute active + tap density rho
    active_reg = k.Region()
    for ld in ((65, 20), (65, 44), (66, 20), (89, 44)):
        li = ly.find_layer(*ld)
        if li is not None and li >= 0:
            active_reg |= k.Region(top.begin_shapes_rec(li))
    rho = round((active_reg.area() * scale * scale) / max(area_um2, 1e-6), 3) if area_um2 > 0 else 0.0

    # Check port labels present in GDS
    labels = set()
    for li in ly.layer_indices():
        for sh in top.shapes(li).each():
            if sh.is_text():
                labels.add(sh.text.string)
    ports = list(task.get("ports") or [])
    missing_ports = [p for p in ports if p not in labels]

    # Check wide M3/M4 rails (>= 0.6 um)
    wide_power = False
    for ld in ((70, 20), (71, 20)):
        li = ly.find_layer(*ld)
        if li is not None and li >= 0:
            for sh in top.shapes(li).each():
                if sh.is_box():
                    b = sh.box
                    if min((b.right - b.left) * scale, (b.top - b.bottom) * scale) >= 0.59:
                        wide_power = True
                        break

    via_counts = count_vias(gds_path)
    struct_ok = (len(missing_ports) == 0) and (area_um2 > 0)
    stages = {
        "DRC": None,
        "LVS": None,
        "structure": struct_ok,
        "constraints": True,
        "area": area_pass,
        "ALW_eligibility": area_pass and (rho >= 0.08) and (aspect <= 4.0),
        "KLayout": None,
        "PEX": None,
        "power_wide_ok": wide_power,
        "strict_pass": None,
        "full_pass": None,
    }
    note = (
        "Lightweight GDS Geometry Check (Magic/Netgen/ngspice not installed in this container). "
        "Install SKY130 PDK + Magic + Netgen + ngspice locally for full signoff DRC/LVS/RC-PEX."
    )
    return {
        "ok": True,
        "lightweight_mode": True,
        "note": note,
        "stages": stages,
        "drc_count": None,
        "drc_items": [],
        "drc_errors_raw": note,
        "lvs_match": None,
        "lvs_summary": note if not missing_ports else f"Missing port labels: {missing_ports}",
        "lvs_detail": None,
        "structure": {"pass": struct_ok, "missing_ports": missing_ports, "labels_found": len(labels)},
        "constraints": {"pass": True, "mode": "lightweight"},
        "area_um2": area_um2,
        "area_bound_um2": round(bound, 2),
        "area_ratio": area_ratio,
        "rho": rho,
        "aspect_ratio": aspect,
        "alw_score": None,
        "power_wide_ok": wide_power,
        "via_counts": via_counts,
        "klayout": {"pass": None, "note": "Geometry check only"},
        "pex": None,
        "pex_electrical": None,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }


def _detect_magic_unit_um(verify_dir: Path) -> float:
    for ext in verify_dir.glob("*.ext"):
        try:
            for line in ext.read_text(encoding="utf-8", errors="ignore").splitlines()[:20]:
                m = re.match(r"scale\s+\d+\s+\d+\s+([0-9.eE+-]+)", line.strip())
                if m:
                    val = float(m.group(1))
                    if val > 0:
                        return val / 10000.0
        except Exception:
            pass
    return 0.005


def parse_drc_report(rpt_path: Path, unit_um: float = 0.005) -> list[dict[str, Any]]:
    if not rpt_path.is_file():
        return []
    items: list[dict[str, Any]] = []
    idx = 0
    for raw_line in rpt_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or " : " not in line:
            continue
        why, rest = line.split(" : ", 1)
        m_code = re.search(r"\(([^()]+)\)\s*$", why)
        rule_code = m_code.group(1) if m_code else "DRC"
        rects = []
        for rm in re.finditer(r"\{(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\}", rest):
            x0, y0, x1, y1 = (int(rm.group(i)) * unit_um for i in range(1, 5))
            rects.append([round(min(x0, x1), 4), round(min(y0, y1), 4), round(max(x0, x1), 4), round(max(y0, y1), 4)])
        m_cnt = re.match(r"(\d+)\b", rest.strip())
        cnt = int(m_cnt.group(1)) if m_cnt else len(rects)
        items.append({"id": idx, "rule": why.strip(), "rule_code": rule_code, "count": cnt, "boxes": rects})
        idx += 1
    return items


def extract_pex_electrical(grade_obj: dict[str, Any]) -> dict[str, Any] | None:
    alw = grade_obj.get("ALW_style") or {}
    elec = alw.get("electrical")
    if not isinstance(elec, dict):
        return None
    items_out: list[dict[str, Any]] = []
    for t in elec.get("items") or []:
        tname = t.get("id") or t.get("test") or "test"
        measures = t.get("measures")
        if isinstance(measures, dict):
            for mname, mval in measures.items():
                if isinstance(mval, dict):
                    items_out.append({
                        "test": tname, "metric": mname, "value": mval.get("value"),
                        "unit": mval.get("unit", ""), "min": mval.get("min"), "max": mval.get("max"),
                        "limits": mval.get("limits"), "pass": bool(mval.get("pass")),
                    })
        elif isinstance(measures, list):
            for mval in measures:
                if isinstance(mval, dict):
                    items_out.append({
                        "test": tname, "metric": mval.get("name") or mval.get("metric"),
                        "value": mval.get("value"), "unit": mval.get("unit", ""),
                        "min": mval.get("min"), "max": mval.get("max"),
                        "limits": mval.get("limits"), "pass": bool(mval.get("pass")),
                    })
    passed = sum(1 for x in items_out if x["pass"])
    return {
        "ran": bool(elec.get("PEX") or items_out or elec.get("error")),
        "pass": bool(elec.get("PEX") and elec.get("pass")),
        "credit": elec.get("credit"),
        "passed_count": passed,
        "total_count": len(items_out),
        "reason": elec.get("reason"),
        "error": elec.get("error"),
        "items": items_out,
    }


def main() -> None:
    req = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    gds = Path(req["gds_path"])
    task = req["task"]
    out_dir = Path(req["out_dir"])
    run_pex = bool(req.get("run_pex", True))
    manifest_path = req.get("manifest_path") or task.get("manifest_path")
    package_dir = req.get("package_dir") or task.get("package_dir")

    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    has_eda = bool(shutil.which("magic") and shutil.which("netgen") and os.environ.get("PDKPATH"))
    if not has_eda:
        res = _lightweight_gds_grade(gds, task, t0)
        (out_dir / "GRADE_GUI.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"ok": True, "out": str(out_dir / "GRADE_GUI.json"), "mode": "lightweight"}))
        return

    from verifier.klayout_crosscheck import check as klayout_check
    from verifier.pipeline import grade
    try:
        from verifier import lvs_feedback as LVS_FB
    except Exception:
        LVS_FB = None

    verify_dir = out_dir / "physical"
    has_pex_manifest = bool(run_pex and manifest_path and package_dir and Path(manifest_path).is_file())
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8")) if has_pex_manifest else {"pex_mode": "C", "tests": []}
    pkg_arg = package_dir if has_pex_manifest else None

    grade_obj = grade(gds, task, verify_dir, manifest=manifest, package=pkg_arg, diagnostic=True)

    p = grade_obj.get("physical", {})
    a = grade_obj.get("ALW_style", {})
    unit_um = _detect_magic_unit_um(verify_dir)
    drc_items = parse_drc_report(verify_dir / "drc.rpt", unit_um=unit_um)

    kl = {"pass": False, "not_run": "earlier_gate_failed"}
    if p.get("drc_pass"):
        try:
            kl = klayout_check(gds, out_dir / "independent_KLayout")
        except Exception as exc:
            kl = {"pass": False, "error": f"{type(exc).__name__}: {exc}"}

    lvs_detail = None
    if LVS_FB is not None and (verify_dir / "extracted.spice").exists():
        fb = {
            "round_result": {
                "exec": True,
                "DRC_count": p.get("drc_count"),
                "DRC_errors": p.get("drc_errors"),
                "LVS_match": p.get("lvs_match"),
                "LVS_summary": p.get("lvs_summary"),
                "structure": p.get("structure"),
                "constraints": p.get("constraints"),
                "area_pass": p.get("area_pass"),
                "area_ratio": p.get("area_ratio"),
            }
        }
        try:
            fb2 = LVS_FB.augment_feedback(fb, verify_dir, task=task, max_chars=2400, even_if_drc_fail=True)
            lvs_detail = fb2.get("round_result", {}).get("LVS_detail")
        except Exception as exc:
            lvs_detail = {"error": f"{type(exc).__name__}: {exc}"}

    pex_elec = extract_pex_electrical(grade_obj) if has_pex_manifest else None
    via_counts = count_vias(gds)
    pwnets = ((a.get("quality") or {}).get("details") or {}).get("power", {}).get("nets") or []
    power_wide_ok = bool(pwnets) and all(bool(x.get("M3_M4_min_width_0p6")) for x in pwnets)

    stages = {
        "DRC": p.get("drc_count") == 0 and p.get("drc_pass") is True,
        "LVS": bool(p.get("lvs_match")),
        "structure": bool((p.get("structure") or {}).get("pass")),
        "constraints": bool((p.get("constraints") or {}).get("pass")),
        "area": bool(p.get("area_pass")),
        "ALW_eligibility": bool(a.get("eligibility")),
        "KLayout": bool(kl.get("pass")),
        "PEX": bool(pex_elec and pex_elec.get("pass")) if has_pex_manifest else None,
        "power_wide_ok": power_wide_ok,
        "strict_pass": bool(p.get("strict_pass")),
        "full_pass": bool(
            p.get("strict_pass")
            and a.get("eligibility")
            and kl.get("pass")
            and (True if not has_pex_manifest else bool(pex_elec and pex_elec.get("pass")))
        ),
    }

    res = {
        "ok": True,
        "stages": stages,
        "drc_count": p.get("drc_count"),
        "drc_items": drc_items,
        "drc_errors_raw": p.get("drc_errors"),
        "lvs_match": bool(p.get("lvs_match")),
        "lvs_summary": p.get("lvs_summary"),
        "lvs_detail": lvs_detail,
        "structure": p.get("structure"),
        "finger_groups": p.get("finger_groups"),
        "constraints": p.get("constraints"),
        "area_um2": p.get("area_um2"),
        "area_bound_um2": p.get("area_bound_um2"),
        "area_ratio": p.get("area_ratio"),
        "rho": a.get("rho"),
        "aspect_ratio": a.get("aspect_ratio"),
        "alw_score": a.get("score"),
        "power_wide_ok": power_wide_ok,
        "via_counts": via_counts,
        "klayout": kl,
        "pex": p.get("pex"),
        "pex_electrical": pex_elec,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }
    (out_dir / "GRADE_GUI.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"ok": True, "out": str(out_dir / "GRADE_GUI.json"), "mode": "full"}))


if __name__ == "__main__":
    main()
