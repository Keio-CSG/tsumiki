"""Portable SKY130 MIM1 extraction plane-order & ordered-axis helper.

Keeps original PDK files strictly read-only. For layouts containing sky130_fd_pr__cap_mim_m3_1,
writes a temporary copy of sky130A.tech with corrected cap1/metal4/metal5 extraction planeorder
(leaving the DRC section byte-identical) and restores ordered native MIM W/L axes via the
unmodified SKY130 PCell template.
"""
from __future__ import annotations

import hashlib
import json
import resource
import subprocess
from pathlib import Path

import klayout.db as k

from . import mim_orientation, mim_tech
from .pdk_config import get_pdk_config

VERSION = "sky130.mim1.extraction.1.0"


def sha(p: str | Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def scope(gds: str | Path) -> dict:
    ly = k.Layout()
    ly.read(str(gds))
    tops = ly.top_cells()
    if len(tops) != 1:
        raise ValueError("Exactly one physical GDS top required")
    top = tops[0]
    cap2 = k.Region(top.begin_shapes_rec(ly.layer(97, 44)))
    if not cap2.is_empty():
        raise ValueError("MIM2 corrected extraction unsupported")
    cap = k.Region(top.begin_shapes_rec(ly.layer(89, 44))).merged()
    return {
        "mode": "MIM1_corrected" if not cap.is_empty() else "no_MIM_original_byte_passthrough",
        "MIM1_count": cap.count(),
        "MIM2_supported": False,
        "top": top.name,
        "gds_sha256": sha(gds),
    }


def check_original_log(log: str, returncode: int) -> dict:
    check = mim_tech.check_log(log, "__original__", returncode)
    errors = [
        e
        for e in check["errors"]
        if not e.startswith(("Missing loaded tech identity marker", "Missing extraction style marker"))
    ]
    return {"pass": not errors, "errors": errors, "original_deck": True}


def _native_make(name: str, params: dict):
    from tsumiki.backends.sky130_backend import Sky130Backend

    backend = Sky130Backend()
    return backend.make_pcell(name, params)


def normalize(gds: str | Path, text: str, reference: str) -> tuple[str, dict]:
    context = scope(gds)
    actual = mim_orientation._instances(text)
    expected = mim_orientation._instances(reference)
    if context["MIM1_count"] != len(actual) or len(actual) != len(expected):
        raise ValueError("Physical CAPM / extracted / task unmerged MIM count mismatch")
    if not context["MIM1_count"]:
        return text, dict(context, changed=False, raw_sha256=hashlib.sha256(text.encode()).hexdigest())
    normalized, audit = mim_orientation.normalize_if_needed(gds, text, reference, _native_make)

    def unchanged(s: str):
        return [l for l in s.splitlines(keepends=True) if mim_orientation.MODEL not in l.split()]

    if unchanged(text) != unchanged(normalized):
        raise ValueError("Axis normalization altered a non-MIM line")
    return normalized, dict(audit, backend_version=VERSION, scope=context)


def run_corrected(
    gds: str | Path,
    work: str | Path,
    script: str,
    original_tech: str | Path,
    original_rcfile: str | Path,
    timeout: int = 45,
    existing_tech: str | Path | None = None,
    rc: bool = False,
) -> dict:
    cfg = get_pdk_config()
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=False)
    original_tech = Path(original_tech).resolve()
    if existing_tech is None:
        copied = work / "sky130A.planeorder_mim1.tech"
        mim_tech.build(original_tech, copied, expected_source_sha256=None)
    else:
        copied = Path(existing_tech).resolve()
    copied_sha = sha(copied)
    deps = mim_tech.dependencies(original_tech, copied)
    full_script = mim_tech.tcl_prefix(copied, copied_sha) + script
    (work / "magic.tcl").write_text(full_script)

    def limits():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if rc:
            resource.setrlimit(resource.RLIMIT_CPU, (180, 180))
            resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
            resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024**2, 64 * 1024**2))

    try:
        p = subprocess.run(
            mim_tech.magic_argv(cfg.magic_bin, original_rcfile, "magic.tcl"),
            cwd=work,
            capture_output=True,
            timeout=timeout,
            preexec_fn=limits,
        )
    except subprocess.TimeoutExpired as error:
        partial = (error.stdout or b"") + (error.stderr or b"")
        (work / "magic.log").write_bytes(partial)
        raise

    log = p.stdout + p.stderr
    (work / "magic.log").write_bytes(log)
    check = mim_tech.check_log(log.decode(errors="replace"), copied_sha, p.returncode)
    proof = {
        "backend_version": VERSION,
        "scope": scope(gds),
        "dependencies": deps,
        "log_check": check,
        "copied_tech_path": str(copied),
        "original_PDK_unchanged": True,
        "original_DRC_LVS_deck_used": True,
    }
    (work / "EXTRACTION_PROVENANCE.json").write_text(json.dumps(proof, indent=2))
    if not check["pass"]:
        raise ValueError("Corrected extraction technology/log rejected: " + str(check["errors"]))
    return proof


def extract_C(
    gds: str | Path,
    task: dict,
    work: str | Path,
    original_tech: str | Path,
    original_rcfile: str | Path,
) -> tuple[str, dict]:
    context = scope(gds)
    if not context["MIM1_count"]:
        raise ValueError("No-MIM must use original extraction, not corrected subprocess")
    path = Path(gds).resolve()
    if any(c in str(path) for c in "{}\\\n\r"):
        raise ValueError("Unsafe extraction GDS path")
    script = f"""gds readonly true
gds flatten false
gds read {{{path}}}
load {context['top']}
select top cell
extract do local
extract all
ext2spice lvs
ext2spice merge none
ext2spice hierarchy off
ext2spice subcircuit top on
ext2spice format ngspice
ext2spice cthresh 0
ext2spice rthresh infinite
ext2spice -o capacitance.raw.spice
quit -noprompt
"""
    proof = run_corrected(gds, work, script, original_tech, original_rcfile)
    raw = (Path(work) / "capacitance.raw.spice").read_text()
    text, axis = normalize(gds, raw, task["netlist"])
    (Path(work) / "capacitance.normalized.spice").write_text(text)
    from .verify import spice_devices, structural

    actual, _ = spice_devices(text, context["top"])
    expected, _ = spice_devices(task["netlist"], task.get("subckt", "TOP"))
    correspondence = structural(actual, expected, task["ports"])
    proof.update(
        axis=axis,
        structure=correspondence,
        raw_sha256=hashlib.sha256(raw.encode()).hexdigest(),
        normalized_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )
    (Path(work) / "EXTRACTION_PROVENANCE.json").write_text(json.dumps(proof, indent=2))
    if not correspondence["pass"]:
        raise ValueError("Corrected C extraction topology correspondence failed")
    return text, proof
