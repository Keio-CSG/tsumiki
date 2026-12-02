"""Curated verified TSUMIKI trajectory store for offline / CPU-Space showcase replay."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPLAY_JSON = Path(__file__).resolve().parent / "replays/verified_replays.json"
_CACHE: dict[str, list[dict[str, Any]]] | None = None


def _load_store() -> dict[str, list[dict[str, Any]]]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    if not REPLAY_JSON.is_file():
        _CACHE = {}
        return _CACHE
    try:
        raw = json.loads(REPLAY_JSON.read_text(encoding="utf-8"))
        tasks = raw.get("tasks", raw) if isinstance(raw, dict) else {}
        _CACHE = tasks if isinstance(tasks, dict) else {}
    except Exception:
        _CACHE = {}
    return _CACHE


def list_recorded_trials(task_id: str) -> list[dict[str, Any]]:
    """Return curated verified layouts for task_id sorted by quality (full_pass first)."""
    store = _load_store()
    entries = store.get(task_id)
    if not entries:
        # Support legacy pex_v23_ / pex20_ prefixes cleanly
        alt = task_id.replace("pex_v23_", "pex_").replace("pex20_", "pex_")
        entries = store.get(alt, [])
    return list(entries)


def get_recorded_best(task_id: str, *, round_no: int | None = None) -> dict[str, Any] | None:
    trials = list_recorded_trials(task_id)
    if not trials:
        return None
    best = trials[0]
    return {
        "model": best.get("model", "keio-csg/tsumiki-27b-lora"),
        "seed": best.get("seed", "seed0"),
        "round": best.get("round", 1),
        "total_rounds": best.get("total_rounds", 1),
        "full_pass": bool(best.get("full_pass", True)),
        "code": best["code"],
    }


def get_recorded_candidates(task_id: str, k: int = 4) -> list[dict[str, Any]]:
    trials = list_recorded_trials(task_id)
    return [
        {
            "model": t.get("model", "keio-csg/tsumiki-27b-lora"),
            "seed": t.get("seed", f"cand{i}"),
            "round": t.get("round", 1),
            "full_pass": bool(t.get("full_pass", True)),
            "code": t["code"],
        }
        for i, t in enumerate(trials[:k])
    ]
