"""Portable ngspice direct linear solver selection (KLU for op/dc/tran/ac, SPARSE otherwise)."""
from __future__ import annotations

import hashlib
import os
import re

POLICY = {
    "version": "solver.klu-supported.1.0",
    "supported": ["op", "dc", "tran", "ac"],
    "unsupported": ["noise", "pz", "sens", "tf", "disto"],
    "supported_solver": "KLU",
    "unsupported_solver": "SPARSE",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def render_solver(bench: str) -> tuple[str, dict]:
    if re.search(r"(?im)^\s*(?:\.options?|option)\b[^\n]*\b(?:klu|sparse)\b", bench):
        raise ValueError("Task bench already selects solver")
    force_sparse = os.environ.get("TSUMIKI_NGSPICE_SPARSE", "0") == "1"
    commands = {
        m.group(1).lower()
        for m in re.finditer(r"(?im)^\s*\.?(op|dc|tran|ac|noise|pz|sens|tf|disto)\b", bench)
    }
    selected = (
        "SPARSE"
        if force_sparse
        else ("KLU" if commands and commands <= set(POLICY["supported"]) else "SPARSE")
    )
    line = f".options {selected.lower()}\n"
    m = re.search(r"(?im)^\s*\.control\s*$", bench)
    index = m.start() if m else bench.find("\n") + 1
    if index <= 0:
        raise ValueError("Bench lacks title newline")
    rendered = bench[:index] + line + bench[index:]
    return rendered, {
        "policy": POLICY,
        "selected": selected,
        "analyses": sorted(commands),
        "only_added_line": line.strip(),
        "original_render_sha256": digest(bench.encode()),
        "rendered_sha256": digest(rendered.encode()),
    }


def verify_solver(text: str, selected: str) -> dict:
    lines = [l for l in text.splitlines() if l.startswith("Using ") and "Direct Linear Solver" in l]
    return {
        "selection_lines": lines,
        "requested": selected,
        "verified": bool(lines),
        "log_sha256": digest(text.encode()),
    }
