"""OpenAI-compatible vLLM multi-round evaluation harness for TSUMIKI API v1.0.

Evaluates any OpenAI-compatible chat endpoint (e.g., vLLM serving Qwen3/Qwen3.5 + LoRA)
across multi-round deterministic verifier feedback (Magic DRC + Netgen LVS + constraints +
ALW density + optional ngspice RC-PEX).
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.prompts import NEUTRAL_SYS_PROMPT, UNIFIED_SYS_PROMPT

BASE_SEEDS = [2026112701, 2026112702, 2026112703, 2026112704]


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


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
    m = re.search(r"((?:^(?:import |from |def build).*))", cleaned, re.M | re.S)
    return (m.group(1) if m else cleaned).strip() + "\n"


def seed_for(trial_seed: int, task_id: str, round_no: int) -> int:
    return int(hashlib.sha256(f"{trial_seed}|{task_id}|{round_no}".encode()).hexdigest()[:8], 16) & 0x7FFFFFFF


def user_turn(fb: dict) -> str:
    return (
        "Verifier feedback from the previous submission (deterministic):\n"
        + json.dumps(fb, ensure_ascii=False)
        + "\n\nRevise and return the complete replacement program."
    )


def call_vllm(base_url: str, payload: dict, api_key: str = "", timeout: int = 540):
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


def bootstrap_ci(rows_by_family: dict, metric_fn, n_boot: int = 5000, seed: int = 20261127):
    fams = sorted(rows_by_family.keys())
    if not fams:
        return [0.0, 0.0]
    rng = random.Random(seed)
    vals = []
    k = len(fams)
    for _ in range(n_boot):
        sample = [rows_by_family[fams[rng.randrange(k)]] for _ in range(k)]
        flat = [x for grp in sample for x in grp]
        vals.append(metric_fn(flat))
    vals.sort()
    lo = vals[int(0.025 * n_boot)]
    hi = vals[min(n_boot - 1, int(0.975 * n_boot))]
    return [round(lo * 100, 2), round(hi * 100, 2)]


def build_messages(messages: list[dict], neutral: bool = False) -> list[dict]:
    sys_prompt = NEUTRAL_SYS_PROMPT if neutral else UNIFIED_SYS_PROMPT
    out = [{"role": "system", "content": sys_prompt}]
    for m in messages:
        if m.get("role") != "system":
            out.append(dict(m))
    return out


def summarize(states: list, label: str):
    if not states:
        return {"label": label, "trials": 0, "tasks": 0}
    by_task = collections.defaultdict(list)
    by_fam_tasks = collections.defaultdict(list)
    for s in states:
        by_task[s["task_id"]].append(s)
    task_rows = []
    for tid, trs in sorted(by_task.items()):
        fam = trs[0]["family"]
        n = len(trs)
        r1_pass = [bool(t["rounds"][0]["stages"]["full_pass"]) if t["rounds"] else False for t in trs]
        fin_pass = [bool(t.get("full_pass")) for t in trs]
        strict_fin = [bool(t.get("strict_pass")) for t in trs]
        row = {
            "task_id": tid,
            "family": fam,
            "n_trials": n,
            "pass1_oneshot": sum(r1_pass) / n,
            "pass1_final": sum(fin_pass) / n,
            "passk_oneshot": 1.0 if any(r1_pass) else 0.0,
            "passk_final": 1.0 if any(fin_pass) else 0.0,
            "passk_strict": 1.0 if any(strict_fin) else 0.0,
        }
        task_rows.append(row)
        by_fam_tasks[fam].append(row)

    def mean_key(key):
        return lambda rs: sum(r[key] for r in rs) / len(rs)

    stages_r1 = collections.Counter()
    stages_any = collections.Counter()
    tel_pass = collections.Counter()
    stage_names = [
        "exec", "DRC", "LVS", "structure", "constraints", "area",
        "ALW_eligibility", "KLayout", "PEX", "strict_pass", "full_pass", "power_wide_ok",
    ]
    tel_names = [
        "power_ring_used", "power_bus_used", "diff_pair_used",
        "shield_net_used", "align_block_used", "net_rule_used", "power_wide_ok",
    ]
    pass_trials = 0
    for s in states:
        if s["rounds"]:
            for sn in stage_names:
                if s["rounds"][0]["stages"].get(sn):
                    stages_r1[sn] += 1
        for sn in stage_names:
            if any(r["stages"].get(sn) for r in s["rounds"]):
                stages_any[sn] += 1
        if s.get("full_pass") and s["rounds"]:
            pass_trials += 1
            tlast = s["rounds"][-1].get("telemetry") or {}
            for tn in tel_names:
                if tlast.get(tn):
                    tel_pass[tn] += 1

    n_tr = len(states)
    return {
        "label": label,
        "tasks": len(task_rows),
        "families": len(by_fam_tasks),
        "trials": n_tr,
        "complete_trials": sum(1 for s in states if s.get("status") == "complete"),
        "infra_trials": sum(1 for s in states if s.get("status") == "infrastructure"),
        "oneshot_pass1_pct": round(100 * mean_key("pass1_oneshot")(task_rows), 2),
        "oneshot_pass1_ci95": bootstrap_ci(by_fam_tasks, mean_key("pass1_oneshot")),
        "oneshot_passk_pct": round(100 * mean_key("passk_oneshot")(task_rows), 2),
        "oneshot_passk_ci95": bootstrap_ci(by_fam_tasks, mean_key("passk_oneshot")),
        "final_pass1_pct": round(100 * mean_key("pass1_final")(task_rows), 2),
        "final_passk_pct": round(100 * mean_key("passk_final")(task_rows), 2),
        "final_passk_ci95": bootstrap_ci(by_fam_tasks, mean_key("passk_final")),
        "final_strict_passk_pct": round(100 * mean_key("passk_strict")(task_rows), 2),
        "stage_r1_pct": {sn: round(100 * stages_r1[sn] / n_tr, 2) for sn in stage_names},
        "stage_any_round_pct": {sn: round(100 * stages_any[sn] / n_tr, 2) for sn in stage_names},
        "api_telemetry_among_passing_pct": (
            {tn: round(100 * tel_pass[tn] / pass_trials, 2) for tn in tel_names} if pass_trials else {}
        ),
    }


def main():
    ap = argparse.ArgumentParser(description="Evaluate an OpenAI-compatible vLLM endpoint on TSUMIKI benchmarks.")
    ap.add_argument("--tasks-json", required=True, help="Path to benchmark JSON (e.g. benchmarks/easy_108.json).")
    ap.add_argument("--out-dir", required=True, help="Directory for trial outputs and EVAL_SUMMARY.json.")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000", help="OpenAI-compatible base URL.")
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""), help="Optional Bearer API key.")
    ap.add_argument("--model-name", required=True, help="Served model/LoRA name.")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="Optional max number of tasks to run (0 = all).")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--grade-workers", type=int, default=8)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--temperature", type=float, default=0.7)
    ap.add_argument("--functional-pex", action="store_true", help="Enable Magic RC-PEX + ngspice signoff.")
    ap.add_argument("--neutral-prompt", action="store_true", help="Use neutral system prompt without helper nudges.")
    ap.add_argument(
        "--thinking-mode",
        choices=["off", "repair_only", "all"],
        default="off",
        help="Optional reasoning/thinking mode passed via chat_template_kwargs.",
    )
    ap.add_argument("--thinking-budget", type=int, default=6144)
    args = ap.parse_args()

    tasks_json_path = Path(args.tasks_json)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw_t = json.loads(tasks_json_path.read_text())
    tasks = raw_t["tasks"] if isinstance(raw_t, dict) and "tasks" in raw_t else raw_t
    if args.limit > 0:
        tasks = tasks[: args.limit]
    seeds = BASE_SEEDS[: args.seeds]

    grade_sem = threading.Semaphore(args.grade_workers)
    prog_lock = threading.Lock()
    done_count = [0]
    total_trials = len(tasks) * len(seeds)
    t_start = time.monotonic()

    def run_trial(task_entry, trial_seed):
        tid = task_entry["task_id"]
        tdir = out / "trials" / str(trial_seed) / tid
        state_path = tdir / "STATE.json"
        if state_path.exists():
            st = json.loads(state_path.read_text())
            if st.get("status") == "complete":
                return st
        tdir.mkdir(parents=True, exist_ok=True)
        base_msgs = build_messages(task_entry["messages"], neutral=bool(args.neutral_prompt))

        prev_rounds = []
        last_code = None
        last_fb = None
        if state_path.exists():
            try:
                old_st = json.loads(state_path.read_text())
                prev_rounds = list(old_st.get("rounds") or [])
                if prev_rounds:
                    last_rno = prev_rounds[-1]["round"]
                    lp = tdir / f"round_{last_rno:02d}/program.py"
                    lf = tdir / f"round_{last_rno:02d}/FEEDBACK.json"
                    if lp.exists() and lf.exists():
                        last_code = lp.read_text(encoding="utf-8")
                        last_fb = json.loads(lf.read_text(encoding="utf-8"))
                    else:
                        prev_rounds = []
            except Exception:
                prev_rounds = []

        st = {
            "task_id": tid,
            "family": task_entry["family"],
            "tier": task_entry.get("tier"),
            "trial_seed": trial_seed,
            "model_name": args.model_name,
            "api_version": "1.0.0",
            "neutral_prompt": bool(args.neutral_prompt),
            "rounds": prev_rounds,
            "status": "running",
            "full_pass": any((r.get("stages") or {}).get("full_pass") for r in prev_rounds),
            "strict_pass": any((r.get("stages") or {}).get("strict_pass") for r in prev_rounds),
            "pass_at_round": next((r["round"] for r in prev_rounds if (r.get("stages") or {}).get("full_pass")), None),
        }
        wall0 = time.monotonic()
        start_round = len(prev_rounds) + 1
        trial_wall_budget = int(os.environ.get("TSUMIKI_TRIAL_WALL_BUDGET", "2400"))

        manifest_path = resolve_repo_path(task_entry.get("manifest_path"), tasks_json_path) if args.functional_pex else None
        package_dir = resolve_repo_path(task_entry.get("package_dir"), tasks_json_path) if args.functional_pex else None

        for rno in range(start_round, args.rounds + 1):
            if st["full_pass"]:
                st["stop_reason"] = "full_pass"
                break
            if time.monotonic() - wall0 > trial_wall_budget:
                st["stop_reason"] = f"wall_budget_{trial_wall_budget}s"
                break
            rdir = tdir / f"round_{rno:02d}"
            rdir.mkdir(parents=True, exist_ok=True)
            if rno == 1:
                msgs = list(base_msgs)
            else:
                msgs = list(base_msgs) + [
                    {"role": "assistant", "content": last_code or ""},
                    {"role": "user", "content": user_turn(last_fb)},
                ]
            use_think = (args.thinking_mode == "all") or (args.thinking_mode == "repair_only" and rno >= 2)
            ct_kwargs = {"enable_thinking": use_think}
            msgs_send = msgs
            if use_think:
                msgs_send = [
                    {
                        "role": m["role"],
                        "content": m["content"].replace(
                            "Write only the complete Python def build(c) program, with no reasoning or prose.",
                            "After thinking concisely, output only the complete Python def build(c) program as your final answer.",
                        ) if m["role"] == "system" else m["content"],
                    }
                    for m in msgs
                ]
            est_prompt_tok = sum(len(m.get("content", "")) for m in msgs_send) // 3 + 300
            stage1_max = (
                min(args.thinking_budget, max(1536, 15800 - est_prompt_tok - 3200))
                if use_think
                else min(args.max_tokens, max(1024, 15800 - est_prompt_tok))
            )
            payload = {
                "model": args.model_name,
                "messages": msgs_send,
                "seed": seed_for(trial_seed, tid, rno),
                "max_tokens": stage1_max,
                "temperature": args.temperature,
                "top_p": 0.95 if use_think else 0.8,
                "top_k": 20,
                "chat_template_kwargs": ct_kwargs,
                "stream": False,
            }
            g0 = time.monotonic()
            try:
                resp = call_vllm(args.base_url, payload, api_key=args.api_key, timeout=540)
                msg_obj = resp.get("choices", [{}])[0].get("message", {})
                content = msg_obj.get("content") or ""
                reasoning_text = msg_obj.get("reasoning_content") or msg_obj.get("reasoning") or ""
                if use_think and "</think>" not in content and not reasoning_text:
                    prompt_toks = (resp.get("usage") or {}).get("prompt_tokens") or est_prompt_tok
                    comp_toks = (resp.get("usage") or {}).get("completion_tokens") or stage1_max
                    code_max = max(1024, min(3500, 16000 - prompt_toks - comp_toks - 64))
                    forced = content.rstrip() + "\nNow I have the complete layout plan. Let me write the clean Python def build(c) program.\n</think>\n\n"
                    p2 = {
                        "model": args.model_name,
                        "messages": msgs_send + [{"role": "assistant", "content": forced}],
                        "seed": seed_for(trial_seed, tid, rno),
                        "max_tokens": code_max,
                        "temperature": args.temperature,
                        "top_p": 0.8,
                        "top_k": 20,
                        "continue_final_message": True,
                        "add_generation_prompt": False,
                        "chat_template_kwargs": ct_kwargs,
                        "stream": False,
                    }
                    resp2 = call_vllm(args.base_url, p2, api_key=args.api_key, timeout=540)
                    c2 = resp2.get("choices", [{}])[0].get("message", {}).get("content") or ""
                    content = forced + c2
                    resp = {"stage1": resp, "stage2": resp2}
            except Exception as e:
                st["status"] = "infrastructure"
                st["stop_reason"] = f"vllm_error:{e!r}"
                atomic_json(state_path, st)
                return st
            gen_sec = time.monotonic() - g0
            code = extract_program(content)
            prog_path = rdir / "program.py"
            prog_path.write_text(code)
            atomic_json(rdir / "RAW.json", {"request_seed": payload["seed"], "response": resp, "gen_sec": round(gen_sec, 3)})

            req_obj = {
                "program_path": str(prog_path),
                "task": task_entry["task"],
                "out_dir": str(rdir / "grade"),
                "functional_required": args.functional_pex,
                "manifest_path": manifest_path,
                "package_dir": package_dir,
            }
            req_path = rdir / "GRADE_REQ.json"
            atomic_json(req_path, req_obj)

            with grade_sem:
                gr0 = time.monotonic()
                env = os.environ.copy()
                env.update({
                    "OMP_NUM_THREADS": "1",
                    "OPENBLAS_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""),
                })
                grade_timeout = int(os.environ.get("TSUMIKI_GRADE_TIMEOUT", "420" if args.functional_pex else "180"))
                try:
                    proc = subprocess.run(
                        [sys.executable, "-B", "-m", "verifier.grade_one", str(req_path)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        timeout=grade_timeout,
                        env=env,
                    )
                except subprocess.TimeoutExpired:
                    st["status"] = "infrastructure"
                    st["stop_reason"] = "grade_timeout"
                    atomic_json(state_path, st)
                    return st
                grade_sec = time.monotonic() - gr0

            gr_res_path = rdir / "grade/GRADE_RESULT.json"
            if proc.returncode != 0 or not gr_res_path.exists():
                (rdir / "grade.stderr.log").write_bytes(proc.stdout or b"")
                st["status"] = "infrastructure"
                st["stop_reason"] = f"grade_rc_{proc.returncode}"
                atomic_json(state_path, st)
                return st

            gr = json.loads(gr_res_path.read_text())
            shutil.rmtree(rdir / "grade/physical", ignore_errors=True)
            shutil.rmtree(rdir / "grade/independent_KLayout", ignore_errors=True)
            if not gr["stages"].get("full_pass"):
                shutil.rmtree(rdir / "grade/sandbox", ignore_errors=True)
            stages = gr["stages"]
            tel = gr.get("telemetry") or {}
            fb = gr["feedback"]
            atomic_json(rdir / "FEEDBACK.json", fb)
            st["rounds"].append({
                "round": rno,
                "program_sha256": sha_bytes(code.encode()),
                "gen_sec": round(gen_sec, 2),
                "grade_sec": round(grade_sec, 2),
                "stages": stages,
                "telemetry": tel,
                "has_lvs_detail": "LVS_detail" in (fb.get("round_result") or {}),
            })
            last_code = code
            last_fb = fb
            if stages["strict_pass"]:
                st["strict_pass"] = True
            if stages["full_pass"]:
                st["full_pass"] = True
                st["pass_at_round"] = rno
                st["stop_reason"] = "full_pass"
                break

        if st["status"] == "running":
            st["status"] = "complete"
            st.setdefault("stop_reason", f"max_rounds_{args.rounds}")
        st["elapsed_seconds"] = round(time.monotonic() - wall0, 2)
        atomic_json(state_path, st)
        return st

    work = [(t, s) for s in seeds for t in tasks]
    states = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        futs = [ex.submit(run_trial, t, s) for t, s in work]
        for f in concurrent.futures.as_completed(futs):
            st = f.result()
            states.append(st)
            with prog_lock:
                done_count[0] += 1
                if done_count[0] % 10 == 0 or done_count[0] == total_trials:
                    passed = sum(1 for x in states if x.get("full_pass"))
                    infra = sum(1 for x in states if x.get("status") == "infrastructure")
                    prog = {
                        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "done": done_count[0],
                        "total": total_trials,
                        "full_pass_trials": passed,
                        "infra_trials": infra,
                        "elapsed_sec": round(time.monotonic() - t_start, 1),
                    }
                    atomic_json(out / "PROGRESS.json", prog)
                    print(json.dumps(prog), flush=True)

    summary = {
        "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "api_version": "1.0.0",
        "model_name": args.model_name,
        "tasks_json": str(args.tasks_json),
        "rounds": args.rounds,
        "seeds": seeds,
        "functional_pex": args.functional_pex,
        "elapsed_seconds": round(time.monotonic() - t_start, 2),
        "overall": summarize(states, "overall"),
    }
    atomic_json(out / "EVAL_SUMMARY.json", summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
