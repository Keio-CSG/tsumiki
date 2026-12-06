"""Experimental Hierarchical Subcircuit Evaluation Harness (`TSUMIKI + Subcircuit`).

Reproduces Hard-16 (`benchmarks/hard_16.json`) and Frozen-6 (`benchmarks/hard_frozen_6.json`)
against any OpenAI-compatible vLLM endpoint (e.g., `keio-csg/tsumiki-27b-fp8`,
`keio-csg/tsumiki-27b-lora`, or `keio-csg/tsumiki-9b-lora`):
  1. Partition each 58-110-device subsystem into constraint-preserving leaf subcircuits (<=24 devices).
  2. Synthesize & repair each leaf with multi-round deterministic GDS verifier feedback.
  3. Assemble passing leaves into a single flat SKY130 GDS via the M3-M5 hierarchical router.
  4. Verify the assembled flat GDS with the unmodified flat Magic DRC + Netgen LVS + ALW verifier.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.eval_vllm import (
    BASE_SEEDS,
    atomic_json,
    call_vllm,
    extract_program,
    seed_for,
    user_turn,
)
from eval.prompts import UNIFIED_SYS_PROMPT
from tsumiki.experimental.hier.hier_compiler_v2 import assemble_chip
from tsumiki.experimental.hier.partition_subcircuits import partition_task

API_DOC_PATH = REPO_ROOT / "tsumiki/docs/API_DOC.md"


def build_leaf_messages(leaf_task: dict[str, Any], api_doc: str) -> list[dict[str, str]]:
    user_msg = (
        f"API documentation:\n{api_doc}\n\n"
        f"Task JSON:\n{json.dumps(leaf_task, ensure_ascii=False)}\n\n"
        "Write only the complete Python def build(c) program."
    )
    return [
        {"role": "system", "content": UNIFIED_SYS_PROMPT},
        {"role": "user", "content": user_msg},
    ]


def grade_leaf_subprocess(prog_path: Path, leaf_task: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    req_path = out_dir / "GRADE_REQ.json"
    atomic_json(
        req_path,
        {
            "program_path": str(prog_path.resolve()),
            "task": leaf_task,
            "out_dir": str(out_dir.resolve()),
            "functional_required": False,
        },
    )
    env = os.environ.copy()
    env.update(
        {
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TSUMIKI_RUN_KLAYOUT": os.environ.get("TSUMIKI_RUN_KLAYOUT", "0"),
            "PYTHONPATH": str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""),
        }
    )
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "verifier.grade_one", str(req_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=int(os.environ.get("TSUMIKI_GRADE_TIMEOUT", "180")),
        env=env,
    )
    res_path = out_dir / "GRADE_RESULT.json"
    if not res_path.exists():
        return {
            "stages": {
                "exec": False,
                "DRC": False,
                "LVS": False,
                "structure": False,
                "constraints": False,
                "area": False,
                "ALW_eligibility": False,
                "full_pass": False,
                "power_wide_ok": False,
            },
            "feedback": {"stage": "grade_error", "error": (proc.stdout or b"").decode("utf-8", "replace")[-600:]},
            "grade": {},
        }
    return json.loads(res_path.read_text(encoding="utf-8"))


def grade_flat_subprocess(gds_path: Path, task: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    req_path = out_dir / "FLAT_GRADE_REQ.json"
    atomic_json(
        req_path,
        {
            "gds_path": str(gds_path.resolve()),
            "task": task,
            "out_dir": str(out_dir.resolve()),
        },
    )
    env = os.environ.copy()
    env.update(
        {
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "TSUMIKI_RUN_KLAYOUT": os.environ.get("TSUMIKI_RUN_KLAYOUT", "0"),
            "PYTHONPATH": str(REPO_ROOT) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""),
        }
    )
    proc = subprocess.run(
        [sys.executable, "-B", "-m", "tsumiki.experimental.hier.grade_flat_gds", str(req_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=int(os.environ.get("TSUMIKI_FLAT_GRADE_TIMEOUT", "300")),
        env=env,
    )
    res_path = out_dir / "FLAT_GRADE_RESULT.json"
    if not res_path.exists():
        raise RuntimeError(
            f"Flat full-chip grade failed rc={proc.returncode}: {(proc.stdout or b'').decode('utf-8', 'replace')[-1000:]}"
        )
    return json.loads(res_path.read_text(encoding="utf-8"))


def compile_one_leaf(
    leaf_task: dict[str, Any],
    leaf_dir: Path,
    *,
    api_doc: str,
    base_url: str,
    api_key: str,
    model_name: str,
    seeds: list[int],
    max_rounds: int,
    temperature: float,
    thinking_mode: str,
    thinking_budget: int,
    vllm_sem: threading.Semaphore,
    grade_sem: threading.Semaphore,
) -> dict[str, Any]:
    leaf_dir.mkdir(parents=True, exist_ok=True)
    res_path = leaf_dir / "LEAF_RESULT.json"
    if res_path.exists():
        cached = json.loads(res_path.read_text(encoding="utf-8"))
        if cached.get("passed"):
            return cached

    lid = leaf_task["id"]
    base_msgs = build_leaf_messages(leaf_task, api_doc)
    total_calls = 0
    total_llm_sec = 0.0
    total_grade_sec = 0.0
    t0 = time.monotonic()
    winner: dict[str, Any] | None = None
    seed_summaries: list[dict[str, Any]] = []

    for s in seeds:
        sdir = leaf_dir / f"seed_{s}"
        sdir.mkdir(parents=True, exist_ok=True)
        msgs = list(base_msgs)
        last_code = None
        last_fb = None
        rounds_log = []

        for rno in range(1, max_rounds + 1):
            rdir = sdir / f"round_{rno:02d}"
            rdir.mkdir(parents=True, exist_ok=True)
            if rno > 1 and last_code is not None and last_fb is not None:
                msgs = list(base_msgs) + [
                    {"role": "assistant", "content": last_code},
                    {"role": "user", "content": user_turn(last_fb)},
                ]

            g_res_path = rdir / "grade" / "GRADE_RESULT.json"
            prog_path = rdir / "program.py"
            if g_res_path.exists() and prog_path.exists():
                gr = json.loads(g_res_path.read_text(encoding="utf-8"))
                code = prog_path.read_text(encoding="utf-8")
            else:
                use_think = (thinking_mode == "all") or (thinking_mode == "repair_only" and rno > 1)
                ct_kwargs = {"enable_thinking": use_think}
                msgs_send = msgs
                if use_think:
                    msgs_send = [
                        {
                            "role": m["role"],
                            "content": m["content"].replace(
                                "Write only the complete Python def build(c) program, with no reasoning or prose.",
                                "After thinking concisely, output only the complete Python def build(c) program as your final answer.",
                            )
                            if m["role"] == "system"
                            else m["content"],
                        }
                        for m in msgs
                    ]
                est_prompt_tok = sum(len(m.get("content", "")) for m in msgs_send) // 3 + 300
                stage1_max = (
                    min(thinking_budget, max(1536, 15800 - est_prompt_tok - 3200))
                    if use_think
                    else min(4096, max(1024, 15800 - est_prompt_tok))
                )
                payload = {
                    "model": model_name,
                    "messages": msgs_send,
                    "seed": seed_for(s, lid, rno),
                    "max_tokens": stage1_max,
                    "temperature": temperature,
                    "top_p": 0.95 if use_think else 0.8,
                    "top_k": 20,
                    "chat_template_kwargs": ct_kwargs,
                    "stream": False,
                }
                g0 = time.monotonic()
                with vllm_sem:
                    resp = call_vllm(base_url, payload, api_key=api_key, timeout=540)
                msg_obj = resp.get("choices", [{}])[0].get("message", {})
                content = msg_obj.get("content") or ""
                reasoning_text = msg_obj.get("reasoning_content") or msg_obj.get("reasoning") or ""
                if use_think and "</think>" not in content and not reasoning_text:
                    prompt_toks = (resp.get("usage") or {}).get("prompt_tokens") or est_prompt_tok
                    comp_toks = (resp.get("usage") or {}).get("completion_tokens") or stage1_max
                    code_max = max(1024, min(3500, 16000 - prompt_toks - comp_toks - 64))
                    forced = content.rstrip() + "\nNow I have the complete layout plan. Let me write the clean Python def build(c) program.\n</think>\n\n"
                    p2 = {
                        "model": model_name,
                        "messages": msgs_send + [{"role": "assistant", "content": forced}],
                        "seed": seed_for(s, lid, rno),
                        "max_tokens": code_max,
                        "temperature": temperature,
                        "top_p": 0.8,
                        "top_k": 20,
                        "continue_final_message": True,
                        "add_generation_prompt": False,
                        "chat_template_kwargs": ct_kwargs,
                        "stream": False,
                    }
                    with vllm_sem:
                        resp2 = call_vllm(base_url, p2, api_key=api_key, timeout=540)
                    c2 = resp2.get("choices", [{}])[0].get("message", {}).get("content") or ""
                    content = forced + c2
                total_llm_sec += time.monotonic() - g0
                total_calls += 1
                code = extract_program(content)
                prog_path.write_text(code, encoding="utf-8")

                gr0 = time.monotonic()
                with grade_sem:
                    gr = grade_leaf_subprocess(prog_path, leaf_task, rdir / "grade")
                total_grade_sec += time.monotonic() - gr0

            stages = gr.get("stages", {})
            grade_obj = gr.get("grade") or {}
            phys = grade_obj.get("physical") or {}
            alw = grade_obj.get("ALW_style") or {}
            rounds_log.append(
                {
                    "round": rno,
                    "stages": stages,
                    "rho": alw.get("rho"),
                    "aspect_ratio": alw.get("aspect_ratio"),
                    "drc_count": phys.get("drc_count"),
                }
            )
            last_code = code
            last_fb = gr.get("feedback")

            if stages.get("full_pass"):
                src_gds = rdir / "grade" / "output.gds"
                win_gds = leaf_dir / "winning_leaf.gds"
                win_gds.write_bytes(src_gds.read_bytes())
                winner = {
                    "seed": s,
                    "round": rno,
                    "gds_path": str(win_gds),
                    "program_path": str(prog_path),
                    "rho": alw.get("rho"),
                    "aspect_ratio": alw.get("aspect_ratio"),
                    "area_um2": phys.get("area_um2"),
                    "power_wide_ok": stages.get("power_wide_ok"),
                    "stages": stages,
                }
                break

        seed_summaries.append({"seed": s, "rounds": rounds_log})
        if winner is not None:
            break

    out_doc = {
        "leaf_id": lid,
        "n_devices": len(leaf_task["devices"]),
        "n_ports": len(leaf_task["ports"]),
        "passed": winner is not None,
        "winner": winner,
        "total_llm_calls": total_calls,
        "total_llm_sec": round(total_llm_sec, 2),
        "total_grade_sec": round(total_grade_sec, 2),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "seed_summaries": seed_summaries,
    }
    atomic_json(res_path, out_doc)
    return out_doc


def run_one_chip(
    entry: dict[str, Any],
    out_root: Path,
    *,
    api_doc: str,
    base_url: str,
    api_key: str,
    model_name: str,
    seeds: list[int],
    max_rounds: int,
    temperature: float,
    thinking_mode: str,
    thinking_budget: int,
    vllm_sem: threading.Semaphore,
    grade_sem: threading.Semaphore,
    leaf_workers: int,
) -> dict[str, Any]:
    task = entry["task"]
    tid = task["id"]
    chip_dir = out_root / tid
    chip_dir.mkdir(parents=True, exist_ok=True)
    chip_res_path = chip_dir / "CHIP_RESULT.json"
    if chip_res_path.exists():
        return json.loads(chip_res_path.read_text(encoding="utf-8"))

    t0 = time.monotonic()
    part = partition_task(task)
    atomic_json(chip_dir / "PARTITION.json", part)
    sizes = [sc["n_devices"] for sc in part["subcircuits"]]
    print(f"[{model_name}|{tid}] N={part['n_devices']} -> K={part['n_subcircuits']} sizes={sizes} cut_sig={part['n_inter_block_signal_nets']}", flush=True)

    leaf_results: list[dict[str, Any] | None] = [None] * len(part["subcircuits"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=leaf_workers) as pool:
        futs = {}
        for i, sc in enumerate(part["subcircuits"]):
            ldir = chip_dir / "leaves" / f"SUB{i:02d}"
            fut = pool.submit(
                compile_one_leaf,
                sc["task"],
                ldir,
                api_doc=api_doc,
                base_url=base_url,
                api_key=api_key,
                model_name=model_name,
                seeds=seeds,
                max_rounds=max_rounds,
                temperature=temperature,
                thinking_mode=thinking_mode,
                thinking_budget=thinking_budget,
                vllm_sem=vllm_sem,
                grade_sem=grade_sem,
            )
            futs[fut] = i
        for fut in concurrent.futures.as_completed(futs):
            idx = futs[fut]
            lr = fut.result()
            leaf_results[idx] = lr
            st = f"PASS(r={lr['winner']['round']}, rho={lr['winner']['rho']:.3f})" if lr["passed"] else "FAIL"
            print(f"  [{tid}/SUB{idx:02d}] ({lr['n_devices']}d): {st} calls={lr['total_llm_calls']} ({lr['elapsed_seconds']}s)", flush=True)

    leaves_ok = sum(1 for lr in leaf_results if lr and lr["passed"])
    leaves_tot = len(leaf_results)
    total_calls = sum(lr["total_llm_calls"] for lr in leaf_results if lr)

    asm_ok = False
    asm_err = None
    asm_sec = 0.0
    flat_res = None

    if leaves_ok == leaves_tot:
        asm_dir = chip_dir / "assembled"
        asm_dir.mkdir(parents=True, exist_ok=True)
        leaf_gds_paths = [Path(lr["winner"]["gds_path"]) for lr in leaf_results if lr]
        out_gds = asm_dir / "output.gds"
        a0 = time.monotonic()
        try:
            asm_info = assemble_chip(task, part, leaf_gds_paths, out_gds)
            asm_sec = round(time.monotonic() - a0, 3)
            atomic_json(asm_dir / "ASSEMBLY_INFO.json", asm_info)
            asm_ok = True
        except Exception as exc:
            asm_sec = round(time.monotonic() - a0, 3)
            asm_err = f"{type(exc).__name__}: {exc}"
            print(f"  [{tid}] ASSEMBLY FAILED: {asm_err}", flush=True)

        if asm_ok:
            with grade_sem:
                flat_res = grade_flat_subprocess(out_gds, task, asm_dir / "full_grade")
            st = flat_res["stages"]
            print(
                f"  [{tid}] FLAT GRADE: DRC={flat_res['drc_count']} LVS={flat_res['lvs_match']} "
                f"ALW={st['ALW_eligibility']} rho={flat_res['rho']} AR={flat_res['aspect_ratio']} "
                f"==> FULL_PASS={st['full_pass']}",
                flush=True,
            )

    stages = (flat_res or {}).get("stages") or {}
    summary = {
        "task_id": tid,
        "family": task["family"],
        "n_devices": part["n_devices"],
        "n_subcircuits": part["n_subcircuits"],
        "leaf_sizes": sizes,
        "n_inter_block_signal_nets": part["n_inter_block_signal_nets"],
        "leaves_passed": leaves_ok,
        "leaves_total": leaves_tot,
        "leaf_total_llm_calls": total_calls,
        "assembly_ok": asm_ok,
        "assembly_error": asm_err,
        "assembly_seconds": asm_sec,
        "drc_count": (flat_res or {}).get("drc_count"),
        "drc_pass": bool(stages.get("DRC")),
        "lvs_match": bool((flat_res or {}).get("lvs_match")),
        "structure_pass": bool(stages.get("structure")),
        "constraints_pass": bool(stages.get("constraints")),
        "area_um2": (flat_res or {}).get("area_um2"),
        "area_bound_um2": (flat_res or {}).get("area_bound_um2"),
        "area_pass": bool(stages.get("area")),
        "rho": (flat_res or {}).get("rho"),
        "aspect_ratio": (flat_res or {}).get("aspect_ratio"),
        "alw_pass": bool(stages.get("ALW_eligibility")),
        "strict_pass": bool(stages.get("strict_pass")),
        "full_pass": bool(stages.get("full_pass")),
        "total_elapsed_seconds": round(time.monotonic() - t0, 2),
        "leaves": leaf_results,
    }
    atomic_json(chip_res_path, summary)
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Experimental hierarchical subcircuit evaluation (Hard-16 / Frozen-6) via OpenAI-compatible vLLM."
    )
    ap.add_argument("--tasks-json", default="benchmarks/hard_16.json")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--model-name", required=True)
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--thinking-mode", choices=["off", "repair_only", "all"], default="repair_only")
    ap.add_argument("--thinking-budget", type=int, default=2048)
    ap.add_argument("--chip-workers", type=int, default=2)
    ap.add_argument("--leaf-workers", type=int, default=4)
    ap.add_argument("--vllm-concurrency", type=int, default=8)
    ap.add_argument("--grade-workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="Optional max chips to evaluate (0 = all).")
    args = ap.parse_args()

    out_root = Path(args.out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    raw = json.loads(Path(args.tasks_json).read_text(encoding="utf-8"))
    all_tasks = raw["tasks"] if isinstance(raw, dict) and "tasks" in raw else raw
    if args.limit > 0:
        all_tasks = all_tasks[: args.limit]

    api_doc = API_DOC_PATH.read_text(encoding="utf-8")
    seeds = BASE_SEEDS[: args.seeds]
    vllm_sem = threading.Semaphore(args.vllm_concurrency)
    grade_sem = threading.Semaphore(args.grade_workers)

    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.chip_workers) as pool:
        results = list(
            pool.map(
                lambda e: run_one_chip(
                    e,
                    out_root,
                    api_doc=api_doc,
                    base_url=args.base_url,
                    api_key=args.api_key,
                    model_name=args.model_name,
                    seeds=seeds,
                    max_rounds=args.rounds,
                    temperature=args.temperature,
                    thinking_mode=args.thinking_mode,
                    thinking_budget=args.thinking_budget,
                    vllm_sem=vllm_sem,
                    grade_sem=grade_sem,
                    leaf_workers=args.leaf_workers,
                ),
                all_tasks,
            )
        )

    summary = {
        "model_name": args.model_name,
        "tasks_json": str(args.tasks_json),
        "tasks_total": len(all_tasks),
        "leaves_passed": sum(r["leaves_passed"] for r in results),
        "leaves_total": sum(r["leaves_total"] for r in results),
        "all_leaves_passed": sum(1 for r in results if r["leaves_passed"] == r["leaves_total"]),
        "assembly_ok": sum(1 for r in results if r["assembly_ok"]),
        "drc_pass": sum(1 for r in results if r["drc_pass"]),
        "lvs_pass": sum(1 for r in results if r["lvs_match"]),
        "alw_pass": sum(1 for r in results if r["alw_pass"]),
        "full_pass": sum(1 for r in results if r["full_pass"]),
        "total_llm_calls": sum(r["leaf_total_llm_calls"] for r in results),
        "elapsed_seconds": round(time.monotonic() - t0, 2),
        "chips": results,
    }
    atomic_json(out_root / "SUMMARY_HIER.json", summary)
    print(
        f"\nHIER COMPLETE ({args.model_name}): "
        f"leaves={summary['leaves_passed']}/{summary['leaves_total']} "
        f"asm={summary['assembly_ok']}/{summary['tasks_total']} "
        f"FULL={summary['full_pass']}/{summary['tasks_total']} "
        f"calls={summary['total_llm_calls']} ({summary['elapsed_seconds']}s)",
        flush=True,
    )


if __name__ == "__main__":
    main()
