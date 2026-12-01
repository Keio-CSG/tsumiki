"""Non-LLM placement baselines (random_legal & heuristic row_placer) on TSUMIKI API v1.0.

Directly isolates how much of TSUMIKI's signoff rate comes from LLM placement, grouping,
guard-ring planning, and multi-round repair versus the deterministic compiler/router alone.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_SEEDS = [2026112701, 2026112702, 2026112703, 2026112704]


def resolve_repo_path(raw: str | None, tasks_json_path: Path) -> str | None:
    if not raw:
        return None
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    for base in (REPO_ROOT, tasks_json_path.resolve().parent, tasks_json_path.resolve().parent.parent):
        cand = base / p
        if cand.exists():
            return str(cand.resolve())
    return str((REPO_ROOT / p).resolve())


def _expand_devices(task: dict):
    items = []
    for d in task.get("devices", []):
        name = d["name"]
        kind = str(d.get("kind", "")).lower()
        nets = d.get("nets") or []
        m = int(d.get("m") or 1)
        body = nets[3] if len(nets) >= 4 else ("VSS" if "nfet" in kind else ("VDD" if "pfet" in kind else None))
        if m > 1:
            for i in range(m):
                items.append((f"{name}[{i}]", kind, body, name))
        else:
            items.append((name, kind, body, name))
    return items


def _find_supply_nets(task: dict):
    ports = list(task.get("ports", []))
    vdd = next((p for p in ports if p.upper() in ("VDD", "AVDD", "DVDD", "VP")), None)
    vss = next((p for p in ports if p.upper() in ("VSS", "AVSS", "DVSS", "GND", "VN")), None)
    return vdd, vss


def _find_diff_pairs(task: dict):
    pairs = []
    ports = set(task.get("ports", []))
    for a, b in [("INP", "INN"), ("VIP", "VIN"), ("OUTP", "OUTN"), ("VOP", "VON"), ("CLKP", "CLKN")]:
        if a in ports and b in ports:
            pairs.append((a, b))
    return pairs[:2]


def _emit_layout_program(task: dict, mode: str, seed: int) -> str:
    rng = random.Random(f"{seed}|{task['id']}|{mode}")
    items = _expand_devices(task)
    vdd, vss = _find_supply_nets(task)
    diff_pairs = _find_diff_pairs(task) if mode == "row_placer" else []

    nfet_by_body = collections.OrderedDict()
    pfet_by_body = collections.OrderedDict()
    passives = []
    for dev_id, kind, body, base_name in items:
        if "nfet" in kind:
            nfet_by_body.setdefault(body or "VSS", []).append((dev_id, base_name))
        elif "pfet" in kind:
            pfet_by_body.setdefault(body or "VDD", []).append((dev_id, base_name))
        else:
            passives.append((dev_id, base_name))

    sym_pairs = (task.get("constraints") or {}).get("symmetric_pairs") or []

    def order_devs(dev_list):
        if mode == "random_legal":
            out = [d for d, _ in dev_list]
            rng.shuffle(out)
            return out
        by_base = collections.defaultdict(list)
        for d, b in dev_list:
            by_base[b].append(d)
        used = set()
        out = []
        for sp in sym_pairs:
            if isinstance(sp, (list, tuple)) and len(sp) >= 2:
                a, b = sp[0], sp[1]
                if a in by_base and b in by_base and a not in used and b not in used:
                    out.extend(by_base[a])
                    out.extend(by_base[b])
                    used.add(a)
                    used.add(b)
        for d, b in dev_list:
            if b not in used:
                out.append(d)
        return out

    domains = []
    for body, dl in nfet_by_body.items():
        domains.append(("nfet", body, order_devs(dl)))
    for body, dl in pfet_by_body.items():
        domains.append(("pfet", body, order_devs(dl)))
    if passives:
        domains.append(("passive", None, order_devs(passives)))
    if mode == "random_legal":
        rng.shuffle(domains)

    x_gap = round(rng.uniform(0.9, 1.8), 2) if mode == "random_legal" else 1.2
    y_row_gap = round(rng.uniform(1.2, 2.2), 2) if mode == "random_legal" else 1.5
    dom_gap = round(rng.uniform(2.8, 3.8), 2) if mode == "random_legal" else 3.0
    max_per_row = rng.choice([3, 4, 5, 6]) if mode == "random_legal" else 5

    lines = [
        "def build(c):",
        f"    x_gap = {x_gap}",
        f"    y_row_gap = {y_row_gap}",
        f"    dom_gap = {dom_gap}",
        "    cur_y = 0.0",
    ]
    for di, (dkind, body, devs) in enumerate(domains):
        k = max(1, math.ceil(len(devs) / max_per_row))
        chunk = math.ceil(len(devs) / k)
        subrows = [devs[i : i + chunk] for i in range(0, len(devs), chunk)]
        lines.append(f"    dom_refs_{di} = []")
        for r in subrows:
            lines.append("    cur_x = 0.0")
            lines.append("    row_h = 0.0")
            lines.append(f"    for did in {r!r}:")
            lines.append("        ref = c.place(did, c.snap(cur_x), c.snap(cur_y), guard=False, anchor='ll')")
            lines.append(f"        dom_refs_{di}.append(ref)")
            lines.append("        cur_x = c.snap(ref.bbox[2] + x_gap)")
            lines.append("        row_h = max(row_h, ref.bbox[3] - ref.bbox[1])")
            lines.append("    cur_y = c.snap(cur_y + row_h + y_row_gap)")
        if dkind in ("nfet", "pfet"):
            lines.append(f"    c.shared_guard({dkind!r}, {body!r}, dom_refs_{di}, margin=0.6)")
        lines.append("    cur_y = c.snap(cur_y + dom_gap)")

    for a, b in diff_pairs:
        lines.append(f"    c.diff_pair({a!r}, {b!r})")
    if vdd and vss:
        lines.append(f"    c.power_ring({vdd!r}, {vss!r}, width=1.2, margin=0.9, via_size=1.0)")
    elif vdd:
        lines.append(f"    c.net_rule({vdd!r}, width=1.2, via_size=1.0)")
    elif vss:
        lines.append(f"    c.net_rule({vss!r}, width=1.2, via_size=1.0)")
    return "\n".join(lines) + "\n"


def run_one(task_entry: dict, seed: int, mode: str, out_dir: Path, functional_pex: bool, tasks_json_path: Path) -> dict:
    tid = task_entry["task_id"]
    fam = task_entry["family"]
    task = task_entry["task"]
    tdir = out_dir / "trials" / str(seed) / tid
    st_path = tdir / "STATE.json"
    if st_path.exists():
        st = json.loads(st_path.read_text())
        if st.get("status") == "complete":
            return st
    tdir.mkdir(parents=True, exist_ok=True)
    prog = _emit_layout_program(task, mode, seed)
    prog_p = tdir / "program.py"
    prog_p.write_text(prog)

    req = {
        "out_dir": str(tdir / "grade"),
        "program_path": str(prog_p),
        "task": task,
        "functional_required": bool(functional_pex),
        "manifest_path": resolve_repo_path(task_entry.get("manifest_path"), tasks_json_path) if functional_pex else None,
        "package_dir": resolve_repo_path(task_entry.get("package_dir"), tasks_json_path) if functional_pex else None,
    }
    req_p = tdir / "GRADE_REQ.json"
    req_p.write_text(json.dumps(req, indent=2) + "\n")

    env = dict(os.environ)
    env["TSUMIKI_RUN_KLAYOUT"] = env.get("TSUMIKI_RUN_KLAYOUT", "0")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        p = subprocess.run(
            [sys.executable, "-B", "-m", "verifier.grade_one", str(req_p)],
            capture_output=True,
            text=True,
            timeout=420,
            env=env,
        )
        gr_p = tdir / "grade" / "GRADE_RESULT.json"
        if p.returncode != 0 or not gr_p.exists():
            st = {
                "task_id": tid,
                "family": fam,
                "seed": seed,
                "status": "infrastructure",
                "full_pass": False,
                "strict_pass": False,
                "stages": {},
                "stderr_tail": (p.stderr or p.stdout or "")[-600:],
            }
        else:
            gr = json.loads(gr_p.read_text())
            stgs = gr["stages"]
            st = {
                "task_id": tid,
                "family": fam,
                "seed": seed,
                "status": "complete",
                "full_pass": bool(stgs.get("full_pass")),
                "strict_pass": bool(stgs.get("strict_pass")),
                "stages": stgs,
                "exec_error": (gr.get("execution") or {}).get("error"),
                "rho": (gr.get("telemetry") or {}).get("rho"),
                "aspect_ratio": (gr.get("telemetry") or {}).get("aspect_ratio"),
                "elapsed_seconds": gr.get("elapsed_seconds"),
            }
    except subprocess.TimeoutExpired:
        st = {"task_id": tid, "family": fam, "seed": seed, "status": "infrastructure", "full_pass": False, "strict_pass": False, "stages": {}}

    st_path.write_text(json.dumps(st, indent=2) + "\n")
    return st


def summarize(states: list, label: str):
    by_task = collections.defaultdict(list)
    for s in states:
        by_task[s["task_id"]].append(s)
    n_t = len(by_task)
    n_tr = len(states)
    st_keys = ["exec", "DRC", "LVS", "structure", "constraints", "area", "ALW_eligibility", "PEX", "strict_pass", "full_pass"]
    stage_pct = {k: round(100.0 * sum(1 for s in states if s.get("stages", {}).get(k)) / max(1, n_tr), 2) for k in st_keys}
    p1 = round(100.0 * sum(1 for s in states if s.get("full_pass")) / max(1, n_tr), 2)
    pk = round(100.0 * sum(1 for trs in by_task.values() if any(x.get("full_pass") for x in trs)) / max(1, n_t), 2)
    spk = round(100.0 * sum(1 for trs in by_task.values() if any(x.get("strict_pass") for x in trs)) / max(1, n_t), 2)
    return {
        "label": label,
        "tasks": n_t,
        "trials": n_tr,
        "infra_trials": sum(1 for s in states if s.get("status") == "infrastructure"),
        "pass1_pct": p1,
        "passk_pct": pk,
        "strict_passk_pct": spk,
        "stage_rates_pct": stage_pct,
    }


def main():
    ap = argparse.ArgumentParser(description="Run non-LLM placement baselines on TSUMIKI benchmarks.")
    ap.add_argument("--mode", choices=["random_legal", "row_placer"], required=True)
    ap.add_argument("--tasks-json", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="Optional max number of tasks to run (0 = all).")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--functional-pex", action="store_true")
    args = ap.parse_args()

    tasks_json_path = Path(args.tasks_json)
    raw = json.loads(tasks_json_path.read_text())
    tasks = raw["tasks"] if isinstance(raw, dict) else raw
    if args.limit > 0:
        tasks = tasks[: args.limit]
    seeds = BASE_SEEDS[: (1 if args.mode == "row_placer" else args.seeds)]
    jobs = [(t, s) for s in seeds for t in tasks]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    states = []
    lock = threading.Lock()

    def _w(job):
        t, s = job
        st = run_one(t, s, args.mode, out_dir, args.functional_pex, tasks_json_path)
        with lock:
            states.append(st)
            if len(states) % 10 == 0 or len(states) == len(jobs):
                print(
                    json.dumps(
                        {
                            "mode": args.mode,
                            "done": len(states),
                            "total": len(jobs),
                            "exec": sum(1 for x in states if x.get("stages", {}).get("exec")),
                            "drc": sum(1 for x in states if x.get("stages", {}).get("DRC")),
                            "lvs": sum(1 for x in states if x.get("stages", {}).get("LVS")),
                            "full_pass": sum(1 for x in states if x.get("full_pass")),
                            "infra": sum(1 for x in states if x.get("status") == "infrastructure"),
                            "elapsed_sec": round(time.monotonic() - t0, 1),
                        }
                    ),
                    flush=True,
                )
        return st

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(_w, jobs))

    summary = {
        "mode": args.mode,
        "tasks_json": args.tasks_json,
        "overall": summarize(states, "overall"),
        "elapsed_sec": round(time.monotonic() - t0, 1),
    }
    (out_dir / "EVAL_SUMMARY.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"NON_LLM_DONE [{args.mode}]:", json.dumps(summary["overall"]), flush=True)


if __name__ == "__main__":
    main()
