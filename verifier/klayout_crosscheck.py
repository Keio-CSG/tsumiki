"""Optional independent SKY130 KLayout FEOL/BEOL/OFFGRID DRC crosscheck."""
from __future__ import annotations

import collections
import json
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .pdk_config import get_pdk_config


def check(path: str | Path, work: str | Path) -> dict:
    cfg = get_pdk_config()
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    report = work / "report.lyrdb"
    start = time.monotonic()
    if not cfg.klayout_bin or cfg.klayout_drc is None or not cfg.klayout_drc.is_file():
        r = {
            "gds": str(path),
            "pass": True,
            "not_run": "klayout_cli_or_drc_deck_unavailable",
            "seconds": time.monotonic() - start,
        }
        (work / "result.json").write_text(json.dumps(r, indent=2))
        return r
    cmd = [
        cfg.klayout_bin,
        "-b",
        "-r",
        str(cfg.klayout_drc),
        "-rd",
        "input=" + str(Path(path).resolve()),
        "-rd",
        "top_cell=TOP",
        "-rd",
        "report=" + str(report.resolve()),
        "-rd",
        "feol=true",
        "-rd",
        "beol=true",
        "-rd",
        "offgrid=true",
        "-rd",
        "thr=1",
    ]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=120)
        (work / "tool.log").write_bytes(p.stdout + p.stderr)
        if p.returncode or not report.exists():
            raise RuntimeError("KLayout deck did not complete")
        root = ET.parse(report).getroot()
        cats = collections.Counter(i.findtext("category") for i in root.find("items"))
        r = {
            "gds": str(path),
            "count": sum(cats.values()),
            "rules": dict(cats),
            "pass": not cats,
            "seconds": time.monotonic() - start,
        }
    except Exception as e:
        r = {"gds": str(path), "error": str(e), "pass": False, "seconds": time.monotonic() - start}
    (work / "result.json").write_text(json.dumps(r, indent=2))
    return r
