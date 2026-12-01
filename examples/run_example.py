"""End-to-end runnable TSUMIKI v1.0 example: compile GDS + Magic DRC + Netgen LVS + ngspice RC-PEX."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from verifier.grade_one import grade_program

EXAMPLES = {
    "ota_2stage_miller": ("pex_ota_2stage_miller", REPO_ROOT / "examples/ota_2stage_miller.py"),
    "ota_5t_diff": ("pex_ota_5t_diff", REPO_ROOT / "examples/ota_5t_diff.py"),
}


def main():
    ap = argparse.ArgumentParser(description="Compile and verify a TSUMIKI API v1.0 example on SKY130.")
    ap.add_argument("--example", choices=sorted(EXAMPLES.keys()), default="ota_2stage_miller")
    ap.add_argument("--out-dir", default=str(REPO_ROOT / "runs/example_ota_2stage_miller"))
    ap.add_argument("--skip-pex", action="store_true", help="Skip ngspice RC-PEX electrical simulation.")
    ap.add_argument("--klayout", action="store_true", help="Also run optional independent KLayout DRC crosscheck.")
    args = ap.parse_args()

    task_id, prog_path = EXAMPLES[args.example]
    bench = json.loads((REPO_ROOT / "benchmarks/rc_pex_20.json").read_text())
    entry = next(t for t in bench["tasks"] if t["task_id"] == task_id)

    program = prog_path.read_text(encoding="utf-8")
    run_pex = not args.skip_pex
    manifest_path = (REPO_ROOT / entry["manifest_path"]) if run_pex else None
    package_dir = (REPO_ROOT / entry["package_dir"]) if run_pex else None

    print(f"[TSUMIKI] Compiling & grading example={args.example} (task={task_id}, RC-PEX={run_pex}) ...")
    res = grade_program(
        program=program,
        task=entry["task"],
        out_dir=args.out_dir,
        functional_required=run_pex,
        manifest_path=manifest_path,
        package_dir=package_dir,
        run_klayout=bool(args.klayout),
    )

    stages = res["stages"]
    tel = res["telemetry"]
    phys = (res.get("grade") or {}).get("physical") or {}
    elec = ((res.get("grade") or {}).get("ALW_style") or {}).get("electrical") or {}

    print("\n=== TSUMIKI Verification Summary ===")
    print(f"  Task ID        : {res['task_id']}")
    print(f"  API Version    : {res['api_version']}")
    print(f"  Exec / GDS     : {stages['exec']}")
    print(f"  Magic DRC      : {stages['DRC']} (count={phys.get('drc_count')})")
    print(f"  Netgen LVS     : {stages['LVS']}")
    print(f"  Structure      : {stages['structure']}")
    print(f"  Constraints    : {stages['constraints']}")
    print(f"  Area Bound     : {stages['area']} (area={phys.get('area_um2')} um^2 / bound={phys.get('area_bound_um2')} um^2)")
    print(f"  ALW Eligible   : {stages['ALW_eligibility']} (rho={tel.get('rho')}, aspect={tel.get('aspect_ratio')})")
    if run_pex:
        print(f"  RC-PEX ngspice : {stages['PEX']} ({elec.get('passed')}/{elec.get('total')} metrics passed)")
        for item in elec.get("items") or []:
            print(f"    Test {item['id']} (pass={item['pass']}):")
            for mname, mval in (item.get("measures") or {}).items():
                print(f"      - {mname}: {mval.get('value')} {mval.get('unit','')} (limits={mval.get('limits')}, pass={mval.get('pass')})")
    print(f"  FULL PASS      : {stages['full_pass']}")
    print(f"  Elapsed        : {res['elapsed_seconds']} s")
    print(f"  Output dir     : {Path(args.out_dir).resolve()}")

    if not stages["full_pass"]:
        if res["execution"].get("error"):
            print("  Exec error:", res["execution"]["error"])
        if phys.get("error"):
            print("  Physical error:", phys.get("error"))
        if elec.get("error"):
            print("  Electrical error:", elec.get("error"))
        sys.exit(1)


if __name__ == "__main__":
    main()
