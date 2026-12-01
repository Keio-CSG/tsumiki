"""Direct raw-GDS (`gdstk`) ablation evaluation harness (multi-round Magic DRC + Netgen LVS + optional RC-PEX).

Evaluates whether an LLM can directly synthesize DRC/LVS/RC-PEX-clean SKY130 analog layouts
in raw `gdstk` polygons without TSUMIKI API v1.0, given complete SKY130 GDSII layer/datatype
numbers and deterministic verifier feedback across multiple rounds.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_SEEDS = [2026112701, 2026112702, 2026112703, 2026112704]

RAW_GDS_SYS_PROMPT = """You are an expert SKY130 1.8V analog IC layout engineer writing raw GDSII geometry directly with Python `gdstk` (NO high-level layout API or PDK cell wrappers).

Return a single Python code block defining `def build_gds(out_path: str):` that constructs the complete SKY130 analog layout for the given `TASK_JSON` in a top-level cell named `TOP` (unit=1e-6, precision=1e-9, coordinates snapped to 0.005 um grid) and writes it via `lib.write_gds(out_path)`.

Authoritative SKY130A GDSII layer/datatype map:
- nwell:   (64, 20)   [min width 0.84, min space 1.27, encloses pfet diff by >= 0.18]
- diff:    (65, 20)   [active diffusion for FETs; min width 0.15, min space 0.27]
- tap:     (65, 44)   [substrate/well tie tap diffusion; min width 0.15, space to diff >= 0.27]
- poly:    (66, 20)   [gate poly; min width 0.15, min space 0.21, poly endcap over diff >= 0.13]
- poly.res:(66, 13)   [high-R poly resistor marker over poly, paired with rpm (86, 20) & npc (95, 20)]
- licon:   (66, 44)   [contact 0.17x0.17, min space 0.17; diff/tap/poly enclosure >= 0.06/0.08]
- li1:     (67, 20)   [local interconnect; min width 0.17, min space 0.17, encloses licon by >= 0.08 on two sides]
- mcon:    (67, 44)   [via li1->met1 0.17x0.17, min space 0.19; met1 enclosure >= 0.06]
- met1:    (68, 20)   [min width 0.14, min space 0.14]
- via1:    (68, 44)   [via met1->met2 0.15x0.15, min space 0.17; met1/met2 enclosure >= 0.085]
- met2:    (69, 20)   [min width 0.14, min space 0.14]
- via2:    (69, 44)   [via met2->met3 0.20x0.20, min space 0.20; met2/met3 enclosure >= 0.065]
- met3:    (70, 20)   [min width 0.30, min space 0.30; label/pin on (70, 16) / (70, 5)]
- via3:    (70, 44)   [via met3->met4 0.20x0.20, min space 0.20; met3/met4 enclosure >= 0.065]
- met4:    (71, 20)   [min width 0.30, min space 0.30; label/pin on (71, 16) / (71, 5)]
- capm:    (89, 44)   [MIM cap top plate over met3; space to unrelated met3/via3 >= 1.04]
- nsdm:    (93, 44)   [N+ implant for NFET diff and NWELL tap; encloses diff/tap by >= 0.125, min width 0.38]
- psdm:    (94, 20)   [P+ implant for PFET diff and PSUB tap; encloses diff/tap by >= 0.125, min width 0.38]

Requirements:
1. Instantiate every device in `TASK_JSON["devices"]` with exact model, W, L, nf, m and exact net connectivity.
2. Include substrate taps (psdm+tap tied to VSS) and nwell taps (nsdm+tap inside nwell tied to VDD).
3. Place text labels for every port in `TASK_JSON["ports"]` on met3 pin layer `(70, 16)` (and drawing rectangle on `(70, 20)`) so Magic extracts all ports cleanly.
4. Keep area compact (`rho >= 0.10`, `aspect_ratio <= 4.0`) and 0 Magic DRC violations.
5. Output ONLY valid Python code inside a ```python ... ``` fence. No explanations outside the code block."""


def atomic_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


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


def extract_program(text: str) -> str:
    if "</think>" in text:
        cleaned = text.rsplit("</think>", 1)[-1].strip()
    else:
        cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        if "<think>" in cleaned:
            cleaned = cleaned.split("<think>", 1)[0].strip()
    matches = re.findall(r"```(?:python|py)?\s*\n(.*?)```", cleaned, re.S | re.I)
    if matches:
        return matches[-1].strip() + "\n"
    m = re.search(r"((?:^(?:import |from |def build_gds).*))", cleaned, re.M | re.S)
    return (m.group(1) if m else cleaned).strip() + "\n"


def seed_for(trial_seed: int, task_id: str, round_no: int) -> int:
    return int(hashlib.sha256(f"{trial_seed}|{task_id}|{round_no}".encode()).hexdigest()[:8], 16) & 0x7FFFFFFF


def call_vllm(base_url: str, payload: dict, api_key: str = "", timeout: int = 420):
    data = json.dumps(payload, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        base_url.rstrip("/") + "/v1/chat/completions",
        data=data,
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def run_grade(req_obj: dict, out_dir: Path, timeout_s: int = 360) -> dict:
    req_path = out_dir / "GRADE_REQ.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    req_path.write_text(json.dumps(req_obj, indent=2, ensure_ascii=False) + "\n")
    env = dict(os.environ)
    env["TSUMIKI_RUN_KLAYOUT"] = "0"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    p = subprocess.run(
        [sys.executable, "-B", "-m", "verifier.grade_one_raw_gds", str(req_path)],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=env,
    )
    res_p = out_dir / "GRADE_RESULT.json"
    if not res_p.exists():
        raise RuntimeError(f"grade_one_raw_gds failed rc={p.returncode}: {(p.stderr or p.stdout)[-600:]}")
    return json.loads(res_p.read_text())


def run_trial(task_entry: dict, seed: int, args, grade_sem: threading.Semaphore, tasks_json_path: Path) -> dict:
    tid = task_entry["task_id"]
    fam = task_entry["family"]
    task = task_entry["task"]
    trial_dir = Path(args.out_dir) / "trials" / tid / f"seed_{seed}"
    state_path = trial_dir / "TRIAL_STATE.json"
    if state_path.exists():
        st = json.loads(state_path.read_text())
        if st.get("status") == "complete":
            return st

    user_content = task_entry["messages"][-1]["content"]
    user_content = user_content.replace(
        "Implement this fixed SKY130 task.",
        "Implement this fixed SKY130 task directly as raw GDSII geometry using Python `gdstk` (`def build_gds(out_path: str)`).",
    )
    messages = [
        {"role": "system", "content": RAW_GDS_SYS_PROMPT},
        {"role": "user", "content": user_content},
    ]

    manifest_path = resolve_repo_path(task_entry.get("manifest_path"), tasks_json_path) if args.functional_pex else None
    package_dir = resolve_repo_path(task_entry.get("package_dir"), tasks_json_path) if args.functional_pex else None

    rounds_out = []
    full_pass = False
    strict_pass = False
    stop_reason = "max_rounds"
    status = "complete"
    infra_err = None

    for rd in range(1, args.rounds + 1):
        rd_dir = trial_dir / f"round_{rd}"
        rd_dir.mkdir(parents=True, exist_ok=True)
        send_msgs = messages if len(messages) <= 5 else ([messages[0], messages[1]] + messages[-3:])
        est_tok = sum(len(m["content"]) for m in send_msgs) // 3
        max_tok = max(1024, min(args.max_tokens, 30000 - est_tok))

        payload = {
            "model": args.model_name,
            "messages": send_msgs,
            "temperature": args.temperature,
            "top_p": 0.95,
            "max_tokens": max_tok,
            "seed": seed_for(seed, tid, rd),
            "chat_template_kwargs": {"enable_thinking": bool(args.enable_thinking)},
        }
        try:
            resp = call_vllm(args.base_url, payload, api_key=args.api_key)
            choice = resp["choices"][0]
            raw_text = choice["message"].get("content") or ""
            reason_text = choice["message"].get("reasoning_content") or ""
            prog = extract_program(raw_text)
        except Exception as e:
            status = "infrastructure"
            infra_err = f"llm_r{rd}: {e}"
            stop_reason = "infra_error"
            break

        prog_path = rd_dir / "program.py"
        prog_path.write_text(prog)
        (rd_dir / "raw_response.txt").write_text(
            (f"<think>\n{reason_text}\n</think>\n" if reason_text else "") + raw_text
        )

        req_obj = {
            "out_dir": str(rd_dir / "grade"),
            "program_path": str(prog_path),
            "task": task,
            "functional_required": bool(args.functional_pex),
            "manifest_path": manifest_path,
            "package_dir": package_dir,
        }
        try:
            with grade_sem:
                gr = run_grade(req_obj, rd_dir / "grade")
        except Exception as e:
            status = "infrastructure"
            infra_err = f"grade_r{rd}: {e}"
            stop_reason = "infra_error"
            break

        stgs = gr["stages"]
        rounds_out.append(
            {
                "round": rd,
                "stages": stgs,
                "rho": gr.get("rho"),
                "aspect_ratio": gr.get("aspect_ratio"),
                "drc_count": ((gr.get("grade") or {}).get("physical") or {}).get("drc_count"),
                "lvs_match": ((gr.get("grade") or {}).get("physical") or {}).get("lvs_match"),
                "exec_error": (gr.get("execution") or {}).get("error"),
                "elapsed_seconds": gr.get("elapsed_seconds"),
            }
        )
        if stgs.get("strict_pass"):
            strict_pass = True
        if stgs.get("full_pass"):
            full_pass = True
            stop_reason = f"full_pass_r{rd}"
            break

        fb_str = json.dumps(gr["feedback"], ensure_ascii=False)
        if len(fb_str) > 3500:
            fb_str = fb_str[:3500] + "... [truncated]"
        messages.append({"role": "assistant", "content": f"```python\n{prog}```"})
        messages.append(
            {
                "role": "user",
                "content": (
                    f"Verifier feedback from round {rd}:\n{fb_str}\n\n"
                    "Revise and return the complete replacement Python program defining build_gds(out_path: str)."
                ),
            }
        )

    state = {
        "task_id": tid,
        "family": fam,
        "seed": seed,
        "status": status,
        "infra_error": infra_err,
        "stop_reason": stop_reason,
        "full_pass": full_pass,
        "strict_pass": strict_pass,
        "rounds": rounds_out,
    }
    atomic_json(state_path, state)
    return state


def summarize(states: list):
    by_task = collections.defaultdict(list)
    for s in states:
        by_task[s["task_id"]].append(s)
    n_tasks = len(by_task)
    n_tr = len(states)
    stage_names = ["exec", "DRC", "LVS", "structure", "constraints", "area", "ALW_eligibility", "PEX", "strict_pass", "full_pass"]
    r1_cnt = collections.Counter()
    any_cnt = collections.Counter()
    for s in states:
        if s["rounds"]:
            for sn in stage_names:
                if s["rounds"][0]["stages"].get(sn):
                    r1_cnt[sn] += 1
        for sn in stage_names:
            if any(r["stages"].get(sn) for r in s["rounds"]):
                any_cnt[sn] += 1

    p1_1s = sum(1 for s in states if s["rounds"] and s["rounds"][0]["stages"].get("full_pass")) / max(1, n_tr)
    p1_fin = sum(1 for s in states if s.get("full_pass")) / max(1, n_tr)
    pk_1s = sum(1 for trs in by_task.values() if any(t["rounds"] and t["rounds"][0]["stages"].get("full_pass") for t in trs)) / max(1, n_tasks)
    pk_fin = sum(1 for trs in by_task.values() if any(t.get("full_pass") for t in trs)) / max(1, n_tasks)

    return {
        "tasks": n_tasks,
        "trials": n_tr,
        "complete_trials": sum(1 for s in states if s["status"] == "complete"),
        "infra_trials": sum(1 for s in states if s["status"] == "infrastructure"),
        "pass1_oneshot_pct": round(p1_1s * 100, 2),
        "passk_oneshot_pct": round(pk_1s * 100, 2),
        "pass1_final_pct": round(p1_fin * 100, 2),
        "passk_final_pct": round(pk_fin * 100, 2),
        "stage_rates_r1_pct": {k: round(r1_cnt[k] * 100 / max(1, n_tr), 2) for k in stage_names},
        "stage_rates_any_round_pct": {k: round(any_cnt[k] * 100 / max(1, n_tr), 2) for k in stage_names},
    }


def main():
    ap = argparse.ArgumentParser(description="Direct raw-GDS (`gdstk`) ablation runner.")
    ap.add_argument("--tasks-json", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--model-name", required=True)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--grade-workers", type=int, default=8)
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--max-tokens", type=int, default=6144)
    ap.add_argument("--enable-thinking", action="store_true")
    ap.add_argument("--functional-pex", action="store_true")
    args = ap.parse_args()

    tasks_json_path = Path(args.tasks_json)
    raw = json.loads(tasks_json_path.read_text())
    tasks = raw["tasks"] if isinstance(raw, dict) else raw
    if args.limit > 0:
        tasks = tasks[: args.limit]
    seeds = BASE_SEEDS[: args.seeds]
    jobs = [(t, s) for t in tasks for s in seeds]
    grade_sem = threading.Semaphore(args.grade_workers)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    states = []
    lock = threading.Lock()

    def _worker(job):
        t, s = job
        st = run_trial(t, s, args, grade_sem, tasks_json_path)
        with lock:
            states.append(st)
            if len(states) % 10 == 0 or len(states) == len(jobs):
                print(
                    json.dumps(
                        {
                            "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            "done": len(states),
                            "total": len(jobs),
                            "exec": sum(1 for x in states if any(r["stages"].get("exec") for r in x["rounds"])),
                            "drc": sum(1 for x in states if any(r["stages"].get("DRC") for r in x["rounds"])),
                            "lvs": sum(1 for x in states if any(r["stages"].get("LVS") for r in x["rounds"])),
                            "full_pass": sum(1 for x in states if x.get("full_pass")),
                            "infra": sum(1 for x in states if x["status"] == "infrastructure"),
                            "elapsed_sec": round(time.monotonic() - t0, 1),
                        }
                    ),
                    flush=True,
                )
        return st

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        list(ex.map(_worker, jobs))

    summary = summarize(states)
    summary["config"] = {k: v for k, v in vars(args).items() if k != "api_key"}
    atomic_json(out_dir / "EVAL_SUMMARY.json", summary)
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
