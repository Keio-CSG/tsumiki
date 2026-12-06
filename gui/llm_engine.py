"""Hybrid HF Hub / ZeroGPU / vLLM LoRA / Verified Showcase engine for TSUMIKI-GUI.

Supported providers:
  1. `hf_local`: Direct Hugging Face Hub (`Qwen/Qwen3.5-9B` + `keio-csg/tsumiki-9b-lora`,
     or `Qwen/Qwen3.8-27B` + `keio-csg/tsumiki-27b-lora`) via `transformers` + `peft`.
     Automatically uses Hugging Face ZeroGPU (`@spaces.GPU`) or local CUDA GPU when available,
     and falls back gracefully to curated verified TSUMIKI-27B replays on CPU-only Spaces.
  2. `tsumiki_27b` / `tsumiki_9b`: OpenAI-compatible vLLM endpoint serving standalone FP8 (`keio-csg/tsumiki-27b-fp8`) or HF LoRA adapters.
  3. `openai_compat` / `anthropic` / `gemini`: User-supplied endpoint (BYO API).
  4. `heuristic`: Always-available offline structured analog floorplanner.
"""
from __future__ import annotations

import concurrent.futures
import difflib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

import httpx

from gui.replay_store import get_recorded_best, get_recorded_candidates

REPO_ROOT = Path(__file__).resolve().parent.parent
API_DOC_PATH = REPO_ROOT / "tsumiki/docs/API_DOC.md"

DEFAULT_HF_9B_BASE = os.environ.get("TSUMIKI_9B_BASE_MODEL", "Qwen/Qwen3.5-9B")
DEFAULT_HF_9B_ADAPTER = os.environ.get("TSUMIKI_9B_ADAPTER", "keio-csg/tsumiki-9b-lora")
DEFAULT_TSUMIKI_9B_MODEL = os.environ.get("TSUMIKI_9B_MODEL", "tsumiki-9b")
DEFAULT_TSUMIKI_9B_BASE_URL = os.environ.get("TSUMIKI_9B_BASE_URL", "http://127.0.0.1:8000/v1")

DEFAULT_HF_27B_BASE = os.environ.get("TSUMIKI_27B_BASE_MODEL", "Qwen/Qwen3.8-27B")
DEFAULT_HF_27B_ADAPTER = os.environ.get("TSUMIKI_27B_ADAPTER", "keio-csg/tsumiki-27b-lora")
DEFAULT_TSUMIKI_27B_MODEL = os.environ.get("TSUMIKI_27B_MODEL", "tsumiki-27b")
DEFAULT_TSUMIKI_27B_BASE_URL = os.environ.get("TSUMIKI_27B_BASE_URL", "http://127.0.0.1:8000/v1")

# Backward-compatible aliases
DEFAULT_TSUMIKI_9B_BASE_MODEL = DEFAULT_HF_9B_BASE
DEFAULT_TSUMIKI_27B_BASE_MODEL = DEFAULT_HF_27B_BASE

BASE_SEEDS = [
    2026112701, 2026112702, 2026112703, 2026112704,
    2026112705, 2026112706, 2026112707, 2026112708,
]

_TSUMIKI_SYSTEM_HEADER = (
    "Write only the complete Python def build(c) program, with no reasoning or prose. "
    "Use the documented device-level placement API only (no macros, no task-query calls), "
    "pack devices compactly inside shared guard rings (keeping distinct PFET bulk nets in separate nwell guards) "
    "so total area stays well within limits and active density rho >= 0.12, "
    "place matched/differential pairs symmetrically and m>1 copies in clean horizontal rows, "
    "use c.align_block(...) to compose multi-block macros with clean aspect ratios, "
    "use c.power_ring('VDD', 'VSS', width=1.2, margin=0.9, via_size=1.0) or c.power_bus(...) for unmistakable bold wide macro power rails and multi-cut vias "
    "(or c.net_rule(net, width=0.65, via_size=0.8) for additional supply nets ONLY; keep signal, gate, and bias nets at default 0.30 um width), "
    "and use c.diff_pair(net_p, net_n) for differential signal pairs and c.shield_net(net, shield='VSS') for sensitive analog nodes when appropriate.\n\n"
)

# ---------------------------------------------------------------------------
# Direct Hugging Face Hub (`transformers` + `peft`) + ZeroGPU runtime helper
# ---------------------------------------------------------------------------
_HF_LOCK = threading.Lock()
_HF_LOADED: dict[str, Any] = {"key": None, "model": None, "tokenizer": None}

try:
    import spaces as _hf_spaces  # type: ignore
except Exception:
    _hf_spaces = None


def hf_gpu_status() -> dict[str, Any]:
    """Detect whether direct HF Hub transformers+peft GPU/ZeroGPU inference is available."""
    zero_gpu = bool(_hf_spaces is not None and os.environ.get("SPACES_ZERO_GPU", "").lower() in ("1", "true", "yes"))
    cuda_ok = False
    gpu_name = None
    has_peft = False
    try:
        import torch  # type: ignore
        cuda_ok = bool(torch.cuda.is_available())
        if cuda_ok:
            gpu_name = torch.cuda.get_device_name(0)
    except Exception:
        pass
    try:
        import peft  # noqa: F401
        import transformers  # noqa: F401
        has_peft = True
    except Exception:
        pass
    available = bool(has_peft and (zero_gpu or cuda_ok))
    return {
        "available": available,
        "zero_gpu": zero_gpu,
        "cuda": cuda_ok,
        "gpu_name": gpu_name,
        "has_peft": has_peft,
        "default_base": DEFAULT_HF_9B_BASE,
        "default_adapter": DEFAULT_HF_9B_ADAPTER,
    }


def _load_hf_model_and_tokenizer(base_model_id: str, adapter_id: str):
    key = (base_model_id, adapter_id)
    with _HF_LOCK:
        if _HF_LOADED["key"] == key and _HF_LOADED["model"] is not None:
            return _HF_LOADED["model"], _HF_LOADED["tokenizer"]
        import torch  # type: ignore
        from peft import PeftModel  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore

        hf_token = os.environ.get("HF_TOKEN") or None
        tok = AutoTokenizer.from_pretrained(base_model_id, token=hf_token, trust_remote_code=True)
        base = AutoModelForCausalLM.from_pretrained(
            base_model_id,
            torch_dtype=torch.bfloat16,
            device_map="auto",
            token=hf_token,
            trust_remote_code=True,
        )
        model = PeftModel.from_pretrained(base, adapter_id, token=hf_token)
        model.eval()
        _HF_LOADED.update({"key": key, "model": model, "tokenizer": tok})
        return model, tok


def _hf_generate_impl(
    base_model_id: str,
    adapter_id: str,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.6,
    max_new_tokens: int = 3072,
    use_adapter: bool = True,
    seed: int | None = None,
) -> str:
    import torch  # type: ignore

    if seed is not None:
        torch.manual_seed(int(seed) & 0x7FFFFFFF)
    model, tok = _load_hf_model_and_tokenizer(base_model_id, adapter_id)
    try:
        prompt_txt = tok.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
    except TypeError:
        prompt_txt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)

    inputs = tok(prompt_txt, return_tensors="pt").to(model.device)
    gen_kwargs: dict[str, Any] = {
        "max_new_tokens": int(max_new_tokens),
        "do_sample": temperature > 0.05,
        "pad_token_id": tok.eos_token_id,
    }
    if temperature > 0.05:
        gen_kwargs.update({"temperature": float(temperature), "top_p": 0.8, "top_k": 20})

    with torch.inference_mode():
        if use_adapter:
            out_ids = model.generate(**inputs, **gen_kwargs)
        else:
            with model.disable_adapter():
                out_ids = model.generate(**inputs, **gen_kwargs)
    new_ids = out_ids[0][inputs["input_ids"].shape[-1] :]
    return tok.decode(new_ids, skip_special_tokens=True)


if _hf_spaces is not None and os.environ.get("SPACES_ZERO_GPU", "").lower() in ("1", "true", "yes"):
    _hf_generate_gpu = _hf_spaces.GPU(duration=90)(_hf_generate_impl)
else:
    _hf_generate_gpu = _hf_generate_impl


def _get_tsumiki_system_prompt() -> str:
    doc = API_DOC_PATH.read_text(encoding="utf-8") if API_DOC_PATH.is_file() else ""
    return _TSUMIKI_SYSTEM_HEADER + doc


def strip_thinking(text: str) -> str:
    if "</think>" in text:
        return text.rsplit("</think>", 1)[-1].strip()
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    if "<think>" in cleaned:
        cleaned = cleaned.split("<think>", 1)[0].strip()
    return cleaned


def extract_python_code(text: str) -> tuple[str, str]:
    cleaned = strip_thinking(text)
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    code = ""
    for blk in reversed(blocks):
        if "def build(" in blk:
            code = blk.strip() + "\n"
            break
    if not code and blocks:
        code = blocks[-1].strip() + "\n"
    if not code:
        m = re.search(r"((?:^(?:import|from)\s+.*\n)*def\s+build\s*\([^)]*\)\s*:.*)", cleaned, flags=re.DOTALL | re.MULTILINE)
        code = (m.group(1) if m else cleaned).strip() + "\n"

    prose = re.sub(r"```(?:python|py)?.*?```", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()
    if prose.startswith("def build("):
        prose = ""
    return code, prose


def build_tsumiki_task_user_prompt(task: dict[str, Any]) -> str:
    public_task = {
        "id": task.get("id", "custom"),
        "tier": task.get("tier", "custom"),
        "family": task.get("family", "custom"),
        "subckt": task.get("subckt", "TOP"),
        "ports": task.get("ports", []),
        "devices": task.get("devices", []),
        "netlist": task.get("netlist", ""),
        "constraints": task.get("constraints", {}),
        "area_bound_um2": task.get("area_bound_um2"),
        "area_ratio_limit": task.get("area_ratio_limit", 1.5),
    }
    return (
        "Implement this fixed SKY130 task. Keep every device and connection exact, meet all constraints and area limits.\n"
        "TASK_JSON=" + json.dumps(public_task, separators=(",", ":"), ensure_ascii=False)
    )


def _base_task_messages(task: dict[str, Any], sys_prompt: str) -> list[dict[str, str]]:
    canonical_msgs = task.get("canonical_messages")
    if isinstance(canonical_msgs, list) and canonical_msgs:
        messages = []
        saw_sys = False
        for m in canonical_msgs:
            if m.get("role") == "system":
                messages.append({"role": "system", "content": sys_prompt})
                saw_sys = True
            else:
                messages.append({"role": m.get("role", "user"), "content": m.get("content", "")})
        if not saw_sys:
            messages.insert(0, {"role": "system", "content": sys_prompt})
        return messages
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": build_tsumiki_task_user_prompt(task)},
    ]


def build_verifier_feedback_dict(grade_result: dict[str, Any] | None, exec_error: str | None) -> dict[str, Any]:
    rr: dict[str, Any] = {"exec": exec_error is None, "execution_error": exec_error}
    if grade_result:
        rr.update({
            "DRC_count": grade_result.get("drc_count"),
            "DRC_errors": (grade_result.get("drc_errors_raw") or "")[:1500] or None,
            "KLayout_pass": (grade_result.get("klayout") or {}).get("pass"),
            "LVS_match": grade_result.get("lvs_match"),
            "LVS_detail": grade_result.get("lvs_detail"),
            "LVS_summary": None if grade_result.get("lvs_detail") else (grade_result.get("lvs_summary") or "")[:1200],
            "structure": grade_result.get("structure"),
            "constraints": grade_result.get("constraints"),
            "area_pass": (grade_result.get("stages") or {}).get("area"),
            "area_ratio": grade_result.get("area_ratio"),
            "rho": grade_result.get("rho"),
            "aspect_ratio": grade_result.get("aspect_ratio"),
            "ALW_eligibility": (grade_result.get("stages") or {}).get("ALW_eligibility"),
        })
        pex_elec = grade_result.get("pex_electrical")
        if isinstance(pex_elec, dict) and pex_elec.get("ran"):
            failed = [x for x in (pex_elec.get("items") or []) if not x.get("pass")]
            rr["PEX_electrical"] = {
                "passed_count": pex_elec.get("passed_count", 0),
                "total_count": pex_elec.get("total_count", 0),
                "pass": bool(pex_elec.get("pass")),
                "failed_metrics": failed[:10],
            }
    return {
        "round_result": rr,
        "instructions": (
            "Use these deterministic verifier results to revise the layout. "
            "Return a complete replacement Python program defining build(c), and keep every task device and connection unchanged."
        ),
    }


def probe_openai_endpoint(base_url: str, api_key: str = "") -> dict[str, Any]:
    url = base_url.rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    models_url = url + "/models"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        with httpx.Client(timeout=2.0) as client:
            r = client.get(models_url, headers=headers)
            r.raise_for_status()
            data = r.json()
            models = [m.get("id") for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
            return {"reachable": True, "url": base_url, "models": models}
    except Exception as exc:
        return {"reachable": False, "url": base_url, "models": [], "error": f"{type(exc).__name__}: {exc}"}


def summarize_code_diff(old_code: str, new_code: str) -> str:
    if not old_code.strip():
        return f"New layout program ({len(new_code.splitlines())} lines)."
    diff = list(
        difflib.unified_diff(old_code.splitlines(), new_code.splitlines(), fromfile="before", tofile="after", n=1, lineterm="")
    )
    if not diff:
        return "No code changes."
    added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
    preview = [ln for ln in diff if ln.startswith(("+", "-")) and not ln.startswith(("+++", "---"))][:8]
    head = f"Code diff: +{added} / -{removed} lines"
    return (head + "\n" + "\n".join(preview)) if preview else head


def build_heuristic_layout(task: dict[str, Any], *, feedback: str = "", grade_result: dict[str, Any] | None = None, lang: str = "en") -> tuple[str, str]:
    devices = list(task.get("devices", []))
    ports = list(task.get("ports", []))
    cons = task.get("constraints", {})

    gap = 0.9
    domain_gap = 2.6
    low_fb = feedback.lower()
    if any(k in low_fb for k in ("wider", "spread", "広", "離", "余裕", "spacing")) or (
        grade_result and (grade_result.get("drc_count") or 0) > 0
    ):
        gap = 1.4
        domain_gap = 3.2
    elif any(k in low_fb for k in ("compact", "dense", "小さ", "狭", "詰")):
        gap = 0.7
        domain_gap = 2.6

    use_power_ring = any(k in low_fb for k in ("ring", "リング", "電源", "power"))
    port_set = set(ports)
    has_vdd = "VDD" in port_set or any(d["nets"][3] == "VDD" for d in devices if d["kind"] in ("nfet", "pfet"))
    has_vss = "VSS" in port_set or any(d["nets"][3] == "VSS" for d in devices if d["kind"] in ("nfet", "pfet"))

    nfet_by_body: dict[str, list[str]] = {}
    pfet_by_body: dict[str, list[str]] = {}
    res_by_body: dict[str, list[str]] = {}
    mims: list[str] = []

    for d in devices:
        m = int(d.get("m", 1))
        uids = [d["name"]] if m == 1 else [f"{d['name']}[{i}]" for i in range(m)]
        kind = d["kind"]
        nets = d["nets"]
        if kind == "nfet":
            nfet_by_body.setdefault(nets[3], []).extend(uids)
        elif kind == "pfet":
            pfet_by_body.setdefault(nets[3], []).extend(uids)
        elif kind == "res":
            res_by_body.setdefault(nets[2], []).extend(uids)
        elif kind == "mim":
            mims.extend(uids)

    lines: list[str] = ["def build(c):", "    # Auto-generated TSUMIKI API v1.0 structured floorplan", "    guards = []"]

    def _emit_domain_group(var_prefix: str, kind: str, body: str, uids: list[str], y_expr: str) -> str:
        cols = min(len(uids), 4)
        lines.append(f"    {var_prefix}_ids = {uids!r}")
        lines.append(f"    {var_prefix}_fps = [c.footprint(u, guard=False) for u in {var_prefix}_ids]")
        lines.append(f"    {var_prefix}_pts = c.floorplan({var_prefix}_fps, columns={cols}, gap={gap})")
        if y_expr != "0.0":
            lines.append(f"    _, {var_prefix}_y0 = {y_expr}")
        else:
            lines.append(f"    {var_prefix}_y0 = 0.0")
        obj_vars = []
        for k_idx, u in enumerate(uids):
            vname = f"{var_prefix}_{k_idx}"
            obj_vars.append(vname)
            lines.append(
                f"    {vname} = c.place({u!r}, {var_prefix}_pts[{k_idx}][0], "
                f"c.snap({var_prefix}_y0 + {var_prefix}_pts[{k_idx}][1]), guard=False)"
            )
        lines.append(f"    {var_prefix}_objs = [{', '.join(obj_vars)}]")
        gvar = f"g_{var_prefix}"
        gkind = kind if kind in ("nfet", "pfet") else "nfet"
        lines.append(f"    {gvar} = c.shared_guard({gkind!r}, {body!r}, {var_prefix}_objs, margin=0.5, grw=0.6)")
        lines.append(f"    guards.append({gvar})")
        return gvar

    idx = 0
    for body, uids in nfet_by_body.items():
        y_expr = "0.0" if idx == 0 else f"c.align_block([guards[-1]], side='top', gap={domain_gap})"
        _emit_domain_group(f"n{idx}", "nfet", body, uids, y_expr)
        idx += 1

    pidx = 0
    for body, uids in pfet_by_body.items():
        y_expr = "0.0" if (idx == 0 and pidx == 0) else f"c.align_block([guards[-1]], side='top', gap={domain_gap})"
        _emit_domain_group(f"p{pidx}", "pfet", body, uids, y_expr)
        pidx += 1

    ridx = 0
    for body, uids in res_by_body.items():
        y_expr = "0.0" if (idx == 0 and pidx == 0 and ridx == 0) else f"c.align_block([guards[-1]], side='top', gap={domain_gap})"
        _emit_domain_group(f"r{ridx}", "nfet", body, uids, y_expr)
        ridx += 1

    if mims:
        cols = min(len(mims), 4)
        lines.append(f"    mim_ids = {mims!r}")
        lines.append("    mim_fps = [c.footprint(u) for u in mim_ids]")
        lines.append(f"    mim_pts = c.floorplan(mim_fps, columns={cols}, gap={max(1.2, gap)})")
        if idx + pidx + ridx > 0:
            lines.append(f"    _, mim_y0 = c.align_block(guards, side='top', gap={domain_gap})")
        else:
            lines.append("    mim_y0 = 0.0")
        for k_idx, u in enumerate(mims):
            lines.append(f"    mim_{k_idx} = c.place({u!r}, mim_pts[{k_idx}][0], c.snap(mim_y0 + mim_pts[{k_idx}][1]))")

    if ports:
        lines.append("    cbx0, cby0, cbx1, cby1 = c.placement_bounds()")
        lines.append("    cx = c.snap(0.5 * (cbx0 + cbx1))")
        lines.append("    cy = c.snap(0.5 * (cby0 + cby1))")

    for pair in cons.get("differential_nets", []):
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            lines.append(f"    c.diff_pair({pair[0]!r}, {pair[1]!r})")

    use_ring_final = bool((has_vdd and has_vss) and (use_power_ring or len(devices) >= 4))
    if use_ring_final:
        vdd_name = "VDD" if "VDD" in port_set else next((p for p in ports if "VDD" in p.upper()), "VDD")
        vss_name = "VSS" if "VSS" in port_set else next((p for p in ports if "VSS" in p.upper()), "VSS")
        lines.append(f"    c.power_ring(vdd={vdd_name!r}, vss={vss_name!r}, width=1.2, margin=0.9, via_size=1.0)")

    if ports:
        non_pwr = [p for p in ports if p.upper() not in ("VDD", "VSS", "GND", "AVDD", "AVSS", "DVDD", "DVSS")]
        pwr = [p for p in ports if p not in non_pwr]
        left_pins = [p for k, p in enumerate(non_pwr) if k % 2 == 0]
        right_pins = [p for k, p in enumerate(non_pwr) if k % 2 == 1]
        for k, p in enumerate(left_pins):
            off = round((k - (len(left_pins) - 1) / 2.0) * 1.4, 3)
            lines.append(f"    c.external_pin({p!r}, c.snap(cbx0 - 1.2), c.snap(cy + {off}), layer=3)")
        for k, p in enumerate(right_pins):
            off = round((k - (len(right_pins) - 1) / 2.0) * 1.4, 3)
            lines.append(f"    c.external_pin({p!r}, c.snap(cbx1 + 1.2), c.snap(cy + {off}), layer=3)")
        for k, p in enumerate(pwr):
            x_off = round((k - (len(pwr) - 1) / 2.0) * 1.6, 3)
            py_expr = (
                ("c.snap(cby1 + 1.5)" if "VDD" in p.upper() else "c.snap(cby0 - 1.5)")
                if use_ring_final
                else ("c.snap(cby1 + 0.6)" if "VDD" in p.upper() else "c.snap(cby0 - 0.6)")
            )
            lines.append(f"    c.external_pin({p!r}, c.snap(cx + {x_off}), {py_expr}, layer=3)")

    explanation = (
        "Generated structured floorplan using Built-in TSUMIKI Heuristic."
        if lang == "en"
        else "Built-in TSUMIKI Heuristic でレイアウトを生成しました。"
    )
    return "\n".join(lines) + "\n", explanation


def _call_openai_messages(
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.6,
    max_tokens: int = 4096,
    seed: int | None = None,
    is_tsumiki_vllm: bool = False,
) -> str:
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if seed is not None:
        body["seed"] = seed
    if is_tsumiki_vllm:
        body["top_p"] = 0.8
        body["top_k"] = 20
        body["chat_template_kwargs"] = {"enable_thinking": False}
    with httpx.Client(timeout=180.0) as client:
        r = client.post(url, headers=headers, json=body)
        r.raise_for_status()
        data = r.json()
    return data["choices"][0]["message"]["content"]


def _call_anthropic(base_url: str, api_key: str, model: str, system_prompt: str, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
    url = (base_url or "https://api.anthropic.com").rstrip("/")
    if not url.endswith("/v1/messages"):
        url += "/v1/messages"
    headers = {"Content-Type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"}
    body = {
        "model": model,
        "system": system_prompt,
        "messages": [m for m in messages if m["role"] != "system"],
        "temperature": temperature,
        "max_tokens": 4096,
    }
    with httpx.Client(timeout=180.0) as client:
        r = client.post(url, headers=headers, json=body)
        r.raise_for_status()
        data = r.json()
    return "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _call_gemini(api_key: str, model: str, system_prompt: str, user_prompt: str, temperature: float = 0.2) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 4096},
    }
    with httpx.Client(timeout=180.0) as client:
        r = client.post(url, json=body)
        r.raise_for_status()
        data = r.json()
    cands = data.get("candidates", [])
    parts = cands[0]["content"]["parts"] if cands else []
    return "\n".join(p.get("text", "") for p in parts)


def _replay_or_heuristic_fallback(
    task: dict[str, Any],
    *,
    mode: str,
    current_code: str,
    feedback: str,
    grade_result: dict[str, Any] | None,
    lang: str,
    reason: str,
    requested_model: str,
) -> dict[str, Any]:
    if mode == "generate":
        rec = get_recorded_best(task.get("id", ""))
        if rec:
            diff_txt = summarize_code_diff(current_code, rec["code"])
            msg = (
                f"[Verified TSUMIKI Showcase · {rec['model']} · R{rec['round']}/{rec['total_rounds']}] "
                f"{reason} Loaded verified passing layout & compiled live through SKY130 API v1.0.\n\n{diff_txt}"
            )
            return {
                "ok": True,
                "provider": "verified_replay",
                "model": rec["model"],
                "fallback": True,
                "replay": True,
                "code": rec["code"],
                "message": msg,
            }
    code, hmsg = build_heuristic_layout(task, feedback=feedback, grade_result=grade_result, lang=lang)
    diff_txt = summarize_code_diff(current_code, code)
    return {
        "ok": True,
        "provider": "heuristic_fallback",
        "model": requested_model,
        "fallback": True,
        "code": code,
        "message": f"[{reason}] Auto-fallback to Built-in Heuristic.\n{hmsg}\n\n{diff_txt}",
    }


def _build_revision_messages(
    task: dict[str, Any],
    sys_prompt: str,
    mode: str,
    current_code: str,
    feedback: str,
    selection: dict[str, Any] | None,
    grade_result: dict[str, Any] | None,
    exec_error: str | None,
    stage1_plan: str = "",
) -> list[dict[str, str]]:
    messages = _base_task_messages(task, sys_prompt)
    if mode == "feedback" and current_code.strip():
        fb_dict = build_verifier_feedback_dict(grade_result, exec_error)
        if selection:
            fb_dict["gui_selected"] = selection
        if stage1_plan:
            fb_dict["designer_edit_plan"] = stage1_plan
        if feedback.strip():
            fb_dict["user_instruction"] = feedback.strip()
        rev_user = (
            "Verifier feedback from the previous submission (deterministic):\n"
            + json.dumps(fb_dict, ensure_ascii=False)
            + "\n\nRevise and return the complete replacement program."
        )
        if stage1_plan or feedback.strip():
            rev_user += f"\nApply this designer edit plan cleanly while keeping all devices/nets exact: {stage1_plan or feedback.strip()}"
        messages.append({"role": "assistant", "content": current_code.strip()})
        messages.append({"role": "user", "content": rev_user})
    return messages


def generate_or_revise_layout(
    *,
    task: dict[str, Any],
    mode: str,  # "generate" | "feedback" | "ask"
    current_code: str = "",
    feedback: str = "",
    chat_history: list[dict[str, str]] | None = None,
    selection: dict[str, Any] | None = None,
    grade_result: dict[str, Any] | None = None,
    exec_error: str | None = None,
    llm_cfg: dict[str, Any] | None = None,
    lang: str = "en",
    seed: int | None = None,
) -> dict[str, Any]:
    cfg = dict(llm_cfg or {})
    provider = cfg.get("provider") or os.environ.get("TSUMIKI_LLM_PROVIDER", "hf_local")
    fallback_heuristic = bool(cfg.get("fallback_heuristic", True))
    recent_chat = [
        {"role": m["role"], "content": str(m["content"])[:800]}
        for m in (chat_history or [])[-8:]
        if m.get("role") in ("user", "assistant") and m.get("content")
    ]

    if mode == "ask" and provider == "heuristic":
        lines = [f"Circuit: {task.get('id')} ({len(task.get('devices', []))} devices, {len(task.get('ports', []))} ports)"]
        if grade_result:
            st = grade_result.get("stages") or {}
            lines.append(f"Area={grade_result.get('area_um2')} um^2, rho={grade_result.get('rho')}, DRC={grade_result.get('drc_count')}, LVS={grade_result.get('lvs_match')}, PEX={st.get('PEX')}")
        lines.append("Enable ZeroGPU/CUDA or connect a vLLM / OpenAI-compatible endpoint in Settings for live engineering Q&A.")
        return {"ok": True, "provider": "heuristic", "model": "heuristic", "code": None, "message": "\n".join(lines)}

    if provider == "heuristic":
        code, msg = build_heuristic_layout(task, feedback=feedback, grade_result=grade_result, lang=lang)
        return {"ok": True, "provider": "heuristic", "model": "heuristic", "code": code, "message": f"{msg}\n\n{summarize_code_diff(current_code, code)}"}

    # --- Direct Hugging Face Hub (`transformers` + `peft`, ZeroGPU or local CUDA) ---
    if provider == "hf_local":
        base_id = cfg.get("base_model") or DEFAULT_HF_9B_BASE
        adapter_id = cfg.get("model") or DEFAULT_HF_9B_ADAPTER
        gpu_st = hf_gpu_status()
        if not gpu_st["available"]:
            if mode == "ask":
                return {
                    "ok": True,
                    "provider": "hf_cpu_info",
                    "model": adapter_id,
                    "code": None,
                    "message": (
                        f"CPU Demo Mode (no GPU attached for {adapter_id}). "
                        "Switch this Space to ZeroGPU / GPU hardware or enter an OpenAI-compatible vLLM URL in ⚙ Settings for live LLM Q&A and synthesis. "
                        "You can still edit Python code, drag/rotate devices, and recompile live SKY130 GDS on CPU!"
                    ),
                }
            return _replay_or_heuristic_fallback(
                task,
                mode=mode,
                current_code=current_code,
                feedback=feedback,
                grade_result=grade_result,
                lang=lang,
                reason="CPU Space Mode (attach ZeroGPU/GPU or configure endpoint in ⚙ for live generation).",
                requested_model=adapter_id,
            )

        temp = float(cfg.get("temperature", 0.7 if mode == "feedback" else 0.6))
        if mode == "ask":
            reply_lang = "English" if lang == "en" else "Japanese"
            msgs = [
                {"role": "system", "content": f"You are an analog IC layout assistant for TSUMIKI (SKY130A). Answer concisely in {reply_lang}."},
                *recent_chat,
                {"role": "user", "content": f"Circuit: {task.get('id')}\nCode:\n```python\n{current_code[:2400]}\n```\nQuestion: {feedback}"},
            ]
            raw = _hf_generate_gpu(base_id, adapter_id, msgs, temperature=0.3, max_new_tokens=512, use_adapter=False, seed=seed)
            return {"ok": True, "provider": "hf_local_base", "model": base_id, "code": None, "message": strip_thinking(raw)}

        sys_prompt = _get_tsumiki_system_prompt()
        msgs = _build_revision_messages(task, sys_prompt, mode, current_code, feedback, selection, grade_result, exec_error)
        raw = _hf_generate_gpu(base_id, adapter_id, msgs, temperature=temp, max_new_tokens=3072, use_adapter=True, seed=seed)
        code, prose = extract_python_code(raw)
        diff_txt = summarize_code_diff(current_code, code)
        header = prose or f"Live HF inference ({adapter_id}) synthesized the layout."
        return {"ok": True, "provider": "hf_local", "model": adapter_id, "code": code, "message": f"{header}\n\n{diff_txt}", "raw": raw}

    # --- Local vLLM LoRA server (TSUMIKI 27B / 9B) ---
    if provider in ("tsumiki_27b", "tsumiki_9b"):
        is_27b = provider == "tsumiki_27b"
        tag_lora = "TSUMIKI-27B" if is_27b else "TSUMIKI-9B"
        base_url = cfg.get("base_url") or (DEFAULT_TSUMIKI_27B_BASE_URL if is_27b else DEFAULT_TSUMIKI_9B_BASE_URL)
        api_key = cfg.get("api_key") or os.environ.get("TSUMIKI_LLM_API_KEY", "")
        lora_model = cfg.get("model") or (DEFAULT_TSUMIKI_27B_MODEL if is_27b else DEFAULT_TSUMIKI_9B_MODEL)
        base_model = cfg.get("base_model") or (DEFAULT_HF_27B_BASE if is_27b else DEFAULT_HF_9B_BASE)
        temp = float(cfg.get("temperature", 0.7 if mode == "feedback" else 0.6))

        if mode == "ask":
            reply_lang = "English" if lang == "en" else "Japanese"
            msgs = [
                {"role": "system", "content": f"You are an analog IC layout assistant for TSUMIKI (SKY130A). Answer concisely in {reply_lang}."},
                *recent_chat,
                {"role": "user", "content": f"Circuit: {task.get('id')}\nCode:\n```python\n{current_code[:2400]}\n```\nQuestion: {feedback}"},
            ]
            try:
                raw = _call_openai_messages(base_url, api_key, base_model, msgs, temperature=0.3, max_tokens=512, is_tsumiki_vllm=True)
                return {"ok": True, "provider": f"{provider}_base", "model": base_model, "code": None, "message": strip_thinking(raw)}
            except Exception as exc:
                return {"ok": False, "error": f"{tag_lora} vLLM unreachable ({base_url}): {exc}"}

        sys_prompt = _get_tsumiki_system_prompt()
        messages = _build_revision_messages(task, sys_prompt, mode, current_code, feedback, selection, grade_result, exec_error)
        try:
            raw = _call_openai_messages(base_url, api_key, lora_model, messages, temperature=temp, seed=seed, is_tsumiki_vllm=True)
            code, prose = extract_python_code(raw)
            diff_txt = summarize_code_diff(current_code, code)
            header = prose or f"{tag_lora} ({lora_model}) synthesized the layout."
            return {"ok": True, "provider": provider, "model": lora_model, "code": code, "message": f"{header}\n\n{diff_txt}", "raw": raw}
        except Exception as exc:
            if fallback_heuristic:
                return _replay_or_heuristic_fallback(
                    task,
                    mode=mode,
                    current_code=current_code,
                    feedback=feedback,
                    grade_result=grade_result,
                    lang=lang,
                    reason=f"{tag_lora} vLLM offline at {base_url} ({type(exc).__name__}).",
                    requested_model=lora_model,
                )
            return {"ok": False, "error": f"{tag_lora} endpoint unreachable ({base_url}): {exc}"}

    # --- Generic OpenAI-compatible / Anthropic / Gemini ---
    api_doc = API_DOC_PATH.read_text(encoding="utf-8") if API_DOC_PATH.is_file() else ""
    reply_lang = "English" if lang == "en" else "Japanese"
    if mode == "ask":
        system_prompt = f"You are an expert analog IC layout engineer using TSUMIKI API v1.0 (SKY130A). Discuss concisely in {reply_lang}."
    else:
        system_prompt = (
            "You are an expert analog/mixed-signal IC layout engineer using TSUMIKI API v1.0 (SKY130A).\n"
            + api_doc
            + f"\n\n1. Output complete Python `def build(c):` in ```python ... ```.\n2. Include 1-2 short {reply_lang} bullets explaining changes.\n"
        )

    parts = ["## Target Task\n" + build_tsumiki_task_user_prompt(task)]
    if mode in ("feedback", "ask") and current_code.strip():
        parts.append("## Current Python `build(c)`\n```python\n" + current_code.strip() + "\n```")
    if selection:
        parts.append("## Selected in GUI\n" + json.dumps(selection, ensure_ascii=False))
    if exec_error:
        parts.append("## Execution Error\n" + exec_error[:2000])
    if grade_result:
        parts.append("## Latest Verification\n" + json.dumps(build_verifier_feedback_dict(grade_result, exec_error), indent=2, ensure_ascii=False))
    if feedback.strip():
        parts.append("## Designer Message\n" + feedback.strip())
    user_prompt = "\n\n".join(parts)

    base_url = cfg.get("base_url") or DEFAULT_TSUMIKI_9B_BASE_URL
    api_key = cfg.get("api_key") or os.environ.get("TSUMIKI_LLM_API_KEY", "")
    model = cfg.get("model") or DEFAULT_TSUMIKI_9B_MODEL
    temp = float(cfg.get("temperature", 0.2))

    msgs = [{"role": "system", "content": system_prompt}, *recent_chat, {"role": "user", "content": user_prompt}]
    if provider == "openai_compat":
        raw = _call_openai_messages(base_url, api_key, model, msgs, temperature=temp, is_tsumiki_vllm=False)
    elif provider == "anthropic":
        raw = _call_anthropic(base_url, api_key, model, system_prompt, msgs, temperature=temp)
    elif provider == "gemini":
        hist_text = "\n".join(f"[{m['role']}]: {m['content']}" for m in recent_chat)
        full_u = (f"## Recent Conversation\n{hist_text}\n\n" + user_prompt) if hist_text else user_prompt
        raw = _call_gemini(api_key, model, system_prompt, full_u, temperature=temp)
    else:
        return {"ok": False, "error": f"Unknown LLM provider: {provider!r}"}

    if mode == "ask" and "def build(" not in raw:
        return {"ok": True, "provider": provider, "model": model, "code": None, "message": raw.strip(), "raw": raw}

    code, prose = extract_python_code(raw)
    diff_txt = summarize_code_diff(current_code, code)
    return {"ok": True, "provider": provider, "model": model, "code": code, "message": f"{prose or 'Updated layout.'}\n\n{diff_txt}", "raw": raw}


def generate_k_candidates(
    *,
    task: dict[str, Any],
    k: int = 4,
    llm_cfg: dict[str, Any] | None = None,
    lang: str = "en",
) -> list[dict[str, Any]]:
    """Generate K candidates (parallel on vLLM, sequential on single GPU, or verified showcase offline)."""
    cfg = dict(llm_cfg or {})
    provider = cfg.get("provider") or "hf_local"
    k = max(1, min(8, int(k)))

    if provider == "hf_local" and not hf_gpu_status()["available"]:
        recs = get_recorded_candidates(task.get("id", ""), k=k)
        if recs:
            return [
                {
                    "idx": i + 1,
                    "ok": True,
                    "provider": "verified_replay",
                    "replay": True,
                    "seed": r["seed"],
                    "code": r["code"],
                    "message": f"[Verified Showcase · {r['model']} · {r['seed']}]",
                }
                for i, r in enumerate(recs)
            ]
        code, msg = build_heuristic_layout(task, lang=lang)
        return [{"idx": 1, "ok": True, "provider": "heuristic_fallback", "fallback": True, "code": code, "message": msg}]

    if provider in ("tsumiki_27b", "tsumiki_9b"):
        default_url = DEFAULT_TSUMIKI_27B_BASE_URL if provider == "tsumiki_27b" else DEFAULT_TSUMIKI_9B_BASE_URL
        base_url = cfg.get("base_url") or default_url
        st = probe_openai_endpoint(base_url, cfg.get("api_key", ""))
        if not st.get("reachable"):
            recs = get_recorded_candidates(task.get("id", ""), k=k)
            if recs:
                return [
                    {
                        "idx": i + 1,
                        "ok": True,
                        "provider": "verified_replay",
                        "replay": True,
                        "seed": r["seed"],
                        "code": r["code"],
                        "message": f"[Verified Showcase · {r['model']} · {r['seed']}]",
                    }
                    for i, r in enumerate(recs)
                ]
            code, msg = build_heuristic_layout(task, lang=lang)
            return [{"idx": 1, "ok": True, "provider": "heuristic_fallback", "fallback": True, "code": code, "message": msg}]

    run_cfg = dict(cfg)
    if provider in ("tsumiki_27b", "tsumiki_9b", "hf_local"):
        run_cfg["temperature"] = float(cfg.get("temperature", 0.7))

    def _one(i: int) -> dict[str, Any]:
        seed = BASE_SEEDS[i % len(BASE_SEEDS)]
        res = generate_or_revise_layout(task=task, mode="generate", llm_cfg=run_cfg, lang=lang, seed=seed)
        res["idx"] = i + 1
        res["seed"] = seed
        return res

    # Single-GPU transformers runs sequentially; vLLM batches in parallel
    max_workers = 1 if provider == "hf_local" else k
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
        return list(ex.map(_one, range(k)))
