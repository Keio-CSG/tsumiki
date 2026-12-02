"""Subprocess launcher for TSUMIKI DRC/LVS/RC-PEX or lightweight geometric verification."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

WORKER = Path(__file__).resolve().parent / "grade_worker.py"


def run_grade(
    gds_path: str | Path,
    task: dict[str, Any],
    out_dir: str | Path,
    *,
    run_pex: bool = True,
    timeout: float = 180.0,
) -> dict[str, Any]:
    out = Path(out_dir).absolute()
    out.mkdir(parents=True, exist_ok=True)
    req_path = out / "grade_req.json"
    req_path.write_text(
        json.dumps({
            "gds_path": str(Path(gds_path).absolute()),
            "task": task,
            "out_dir": str(out),
            "run_pex": bool(run_pex),
            "manifest_path": task.get("manifest_path"),
            "package_dir": task.get("package_dir"),
        }),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", str(WORKER), str(req_path)],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )
    res_file = out / "GRADE_GUI.json"
    if proc.returncode != 0 or not res_file.is_file():
        return {
            "ok": False,
            "error": (proc.stderr or proc.stdout or f"Grader exited rc={proc.returncode}")[-2000:],
        }
    return json.loads(res_file.read_text(encoding="utf-8"))
