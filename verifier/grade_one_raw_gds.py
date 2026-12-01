"""Direct raw GDS (`gdstk`) single-process runner + GDS-only Magic/Netgen/ngspice grader."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

from verifier import lvs_feedback
from verifier.grade_one import compact_pex_from_grade
from verifier.pipeline import grade

RUNNER_CODE = r"""
import os, resource, sys
from pathlib import Path

cpu_lim = int(os.environ.get("TSUMIKI_SANDBOX_CPU_LIMIT", "45"))
try:
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_lim, cpu_lim))
except Exception:
    pass
try:
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
except Exception:
    pass

prog_path = Path(sys.argv[1])
out_gds = Path(sys.argv[2])
top_name = sys.argv[3]

import gdstk

ns = {"__name__": "__main__", "gdstk": gdstk}
code = prog_path.read_text()
exec(compile(code, str(prog_path), "exec"), ns)

fn = ns.get("build_gds")
if callable(fn):
    res = fn(str(out_gds))
    if not out_gds.exists() and isinstance(res, gdstk.Library):
        res.write_gds(str(out_gds))
    elif not out_gds.exists() and isinstance(res, gdstk.Cell):
        lib = gdstk.Library(unit=1e-6, precision=1e-9)
        lib.add(res)
        lib.write_gds(str(out_gds))
else:
    for cand in (out_gds, Path("output.gds"), Path(f"{top_name}.gds")):
        if cand.exists() and cand != out_gds:
            cand.rename(out_gds)
            break
    if not out_gds.exists():
        for v in ns.values():
            if isinstance(v, gdstk.Library) and v.cells:
                v.write_gds(str(out_gds))
                break
            if isinstance(v, gdstk.Cell):
                lib = gdstk.Library(unit=1e-6, precision=1e-9)
                lib.add(v)
                lib.write_gds(str(out_gds))
                break

if not out_gds.exists() or out_gds.stat().st_size == 0:
    raise RuntimeError("Program executed without producing a non-empty GDS file at out_path.")

lib = gdstk.read_gds(str(out_gds))
if not lib.top_level():
    raise RuntimeError("Produced GDS has no top-level cell.")
"""


def run_raw_gds_sandbox(program: str, task: dict, sb_dir: Path) -> dict:
    sb_dir.mkdir(parents=True, exist_ok=True)
    prog_path = sb_dir / "candidate.py"
    prog_path.write_text(program)
    runner_path = sb_dir / "_runner.py"
    runner_path.write_text(RUNNER_CODE)
    out_gds = sb_dir / "output.gds"
    top_name = str(task.get("subckt") or "TOP")
    t0 = time.monotonic()
    cpu_lim = int(os.environ.get("TSUMIKI_SANDBOX_CPU_LIMIT", "45"))
    wall_lim = max(60, cpu_lim + 30)
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(runner_path), str(prog_path), str(out_gds), top_name],
            cwd=str(sb_dir),
            capture_output=True,
            text=True,
            timeout=wall_lim,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "PDK_ROOT": os.environ.get("PDK_ROOT", ""),
                "PDK": os.environ.get("PDK", "sky130A"),
                "TSUMIKI_SANDBOX_CPU_LIMIT": str(cpu_lim),
                "HOME": str(sb_dir),
                "PYTHONNOUSERSITE": "1",
            },
        )
        ok = proc.returncode == 0 and out_gds.exists() and out_gds.stat().st_size > 0
        err = None
        if not ok:
            tail = (proc.stderr or proc.stdout or "").strip()
            err = tail[-1800:] if tail else f"nonzero exit code {proc.returncode}"
        return {
            "exec": ok,
            "returncode": proc.returncode,
            "error": err,
            "elapsed_seconds": round(time.monotonic() - t0, 3),
        }
    except subprocess.TimeoutExpired:
        return {
            "exec": False,
            "returncode": -9,
            "error": f"wall-clock limit ({wall_lim}s) exceeded during gdstk execution",
            "elapsed_seconds": round(time.monotonic() - t0, 3),
        }


def build_feedback(ex: dict, grade_obj: dict | None, verify_dir: Path | None, task: dict, functional_required: bool) -> dict:
    p = (grade_obj or {}).get("physical", {})
    a = (grade_obj or {}).get("ALW_style", {})
    drc_err = p.get("drc_errors")
    if isinstance(drc_err, str) and len(drc_err) > 1500:
        drc_err = drc_err[:1500] + "\n... [truncated]"
    lvs_sum = p.get("lvs_summary")
    if isinstance(lvs_sum, str) and len(lvs_sum) > 1500:
        lvs_sum = lvs_sum[:1500] + "\n... [truncated]"
    alw_ok = a.get("eligibility")
    alw_fail_details = None
    if alw_ok is False:
        morph = a.get("morphology") or {}
        alw_fail_details = {
            "geometry_gate": a.get("geometry_gate"),
            "rho": a.get("rho"),
            "rho_min": (a.get("parameters") or {}).get("rho_min", 0.10),
            "aspect_ratio": a.get("aspect_ratio"),
            "max_aspect": (a.get("parameters") or {}).get("max_aspect", 4.0),
            "morphology_pass": morph.get("pass"),
            "morphology_reasons": morph.get("reasons"),
        }
    fb = {
        "round_result": {
            "exec": bool(ex.get("exec")),
            "execution_error": ex.get("error"),
            "returncode": ex.get("returncode"),
            "DRC_count": p.get("drc_count"),
            "DRC_errors": drc_err,
            "LVS_match": p.get("lvs_match"),
            "LVS_summary": lvs_sum,
            "structure": p.get("structure"),
            "constraints": p.get("constraints"),
            "area_pass": p.get("area_pass"),
            "area_ratio": p.get("area_ratio"),
            "rho": a.get("rho"),
            "aspect_ratio": a.get("aspect_ratio"),
            "ALW_eligibility": alw_ok,
            "ALW_fail_details": alw_fail_details,
        },
        "instructions": (
            "Use these deterministic Magic DRC / Netgen LVS / ngspice RC-PEX verifier results to revise the raw gdstk layout. "
            "Return a complete replacement Python program defining build_gds(out_path: str) using gdstk directly, "
            "keeping every task device, W/L/nf/m, pin label, and net connection exact."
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


def main():
    req_path = Path(sys.argv[1])
    req = json.loads(req_path.read_text())
    out = Path(req["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    program = Path(req["program_path"]).read_text()
    task = req["task"]
    functional_required = bool(req.get("functional_required", False))
    manifest_path = req.get("manifest_path")
    package_dir = req.get("package_dir")

    sb_dir = out / "sandbox"
    ex = run_raw_gds_sandbox(program, task, sb_dir)
    grade_obj = None
    verify_dir = None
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
        "PEX": False if functional_required else True,
        "strict_pass": False,
        "full_pass": False,
    }

    if ex.get("exec"):
        gds = sb_dir / "output.gds"
        manifest = json.loads(Path(manifest_path).read_text()) if manifest_path else {"pex_mode": "C", "tests": []}
        verify_dir = out / "physical"
        try:
            grade_obj = grade(gds, task, verify_dir, manifest=manifest, package=package_dir, diagnostic=False)
        except Exception as e:
            ex["grade_exception"] = repr(e)
            grade_obj = None

        if grade_obj:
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
            pex_ok = True if not functional_required else bool(manifest.get("tests") and grade_obj.get("accepted"))
            full_ok = bool(strict_ok and alw_ok and pex_ok)
            stages.update(
                {
                    "DRC": drc_ok,
                    "LVS": lvs_ok,
                    "structure": struct_ok,
                    "constraints": cons_ok,
                    "area": area_ok,
                    "ALW_eligibility": alw_ok,
                    "PEX": pex_ok,
                    "strict_pass": strict_ok,
                    "full_pass": full_ok,
                }
            )

    fb = build_feedback(ex, grade_obj, verify_dir, task, functional_required)
    res = {
        "task_id": task["id"],
        "family": task["family"],
        "mode": "raw_gds_gdstk",
        "stages": stages,
        "rho": rho,
        "aspect_ratio": aspect_ratio,
        "execution": ex,
        "grade": grade_obj,
        "feedback": fb,
        "elapsed_seconds": round(time.monotonic() - t0, 3),
    }
    (out / "GRADE_RESULT.json").write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n")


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
