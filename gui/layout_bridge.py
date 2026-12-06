"""Sandboxed/isolated execution and GDS-to-JSON geometry bridge for TSUMIKI-GUI.

Supports:
  - Fail-closed bwrap + seccomp sandbox on local Linux hosts (when bwrap works)
  - Isolated AST-checked subprocess mode inside Docker / Hugging Face Spaces
"""
from __future__ import annotations

import json
import os
import resource
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import klayout.db as k

REPO_ROOT = Path(__file__).resolve().parent.parent
TSUMIKI_DIR = REPO_ROOT / "tsumiki"
INSPECTOR_ENTRY = Path(__file__).resolve().parent / "inspector_entry.py"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tsumiki.api import sandbox_v2  # noqa: E402

# SKY130 layer palette (bottom-to-top render order, Virtuoso-inspired colors)
LAYER_DEFS = [
    {"key": "nwell", "ld": (64, 20), "name": "nwell", "color": "#264f3b", "alpha": 0.35, "stroke": "#44a875"},
    {"key": "diff", "ld": (65, 20), "name": "diff", "color": "#2ea84e", "alpha": 0.55, "stroke": "#4cd96e"},
    {"key": "tap", "ld": (65, 44), "name": "tap", "color": "#55b86f", "alpha": 0.55, "stroke": "#7ae095"},
    {"key": "poly", "ld": (66, 20), "name": "poly", "color": "#e04848", "alpha": 0.70, "stroke": "#ff6b6b"},
    {"key": "res_id", "ld": (66, 13), "name": "poly_res", "color": "#ff884d", "alpha": 0.65, "stroke": "#ffaa75"},
    {"key": "licon", "ld": (66, 44), "name": "licon", "color": "#d8d8d8", "alpha": 0.85, "stroke": "#ffffff"},
    {"key": "li", "ld": (67, 20), "name": "li1", "color": "#b46ef0", "alpha": 0.60, "stroke": "#cf9eff"},
    {"key": "mcon", "ld": (67, 44), "name": "mcon", "color": "#e5e588", "alpha": 0.90, "stroke": "#ffffaa"},
    {"key": "m1", "ld": (68, 20), "name": "met1", "color": "#3c88f5", "alpha": 0.60, "stroke": "#70adff"},
    {"key": "via1", "ld": (68, 44), "name": "via1", "color": "#ffd24d", "alpha": 0.90, "stroke": "#ffe680"},
    {"key": "m2", "ld": (69, 20), "name": "met2", "color": "#f06896", "alpha": 0.60, "stroke": "#ff94b8"},
    {"key": "via2", "ld": (69, 44), "name": "via2", "color": "#5ce6e6", "alpha": 0.90, "stroke": "#99ffff"},
    {"key": "m3", "ld": (70, 20), "name": "met3", "color": "#3cd2b4", "alpha": 0.62, "stroke": "#6ef5da"},
    {"key": "via3", "ld": (70, 44), "name": "via3", "color": "#ff9e44", "alpha": 0.92, "stroke": "#ffc285"},
    {"key": "m4", "ld": (71, 20), "name": "met4", "color": "#f5b841", "alpha": 0.62, "stroke": "#ffd275"},
    {"key": "via4", "ld": (71, 44), "name": "via4", "color": "#ffffff", "alpha": 0.90, "stroke": "#ffffff"},
    {"key": "m5", "ld": (72, 20), "name": "met5", "color": "#b8b8ff", "alpha": 0.55, "stroke": "#dcdcff"},
    {"key": "capm", "ld": (89, 44), "name": "capm", "color": "#e6e65c", "alpha": 0.45, "stroke": "#ffff88"},
]

_BWRAP_PROBED: bool | None = None


def _resolve_pcell_dir() -> str | None:
    if os.environ.get("LAYOUT_PDK_PCELLS") and Path(os.environ["LAYOUT_PDK_PCELLS"]).is_dir():
        return os.environ["LAYOUT_PDK_PCELLS"]
    if os.environ.get("PDKPATH"):
        cand = Path(os.environ["PDKPATH"]) / "libs.tech/klayout/pymacros"
        if cand.is_dir():
            return str(cand)
    if os.environ.get("PDK_ROOT"):
        pdk = os.environ.get("PDK", "sky130A")
        cand = Path(os.environ["PDK_ROOT"]) / pdk / "libs.tech/klayout/pymacros"
        if cand.is_dir():
            return str(cand)
    for fallback in (
        Path("/opt/sky130_klayout_pdk/tech/sky130/python"),
        REPO_ROOT / "sky130_pymacros",
    ):
        if fallback.is_dir():
            return str(fallback)
    return None


def _can_use_bwrap() -> bool:
    global _BWRAP_PROBED
    mode = os.environ.get("TSUMIKI_GUI_SANDBOX", "auto").lower()
    if mode == "subprocess":
        return False
    if mode == "bwrap":
        return True
    if _BWRAP_PROBED is not None:
        return _BWRAP_PROBED
    bwrap_bin = os.environ.get("LAYOUT_BWRAP_BIN", "bwrap")
    if not shutil.which(bwrap_bin):
        _BWRAP_PROBED = False
        return False
    try:
        r = subprocess.run(
            [bwrap_bin, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"],
            capture_output=True,
            timeout=3,
        )
        _BWRAP_PROBED = (r.returncode == 0)
    except Exception:
        _BWRAP_PROBED = False
    return _BWRAP_PROBED


def _subproc_limits() -> None:
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    except Exception:
        pass
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024 * 1024, 128 * 1024 * 1024))
    except Exception:
        pass


def run_layout_sandboxed(
    program: str,
    task: dict[str, Any],
    work: str | Path,
    *,
    level: str = "L1",
    wall_timeout: float = 60.0,
) -> dict[str, Any]:
    """Run build(c) inside fail-closed bwrap or AST-checked isolated subprocess."""
    work = Path(work).absolute()
    work.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()

    candidate = work / "output.gds"
    meta_out = work / "layout_meta.json"
    for fpath in (candidate, meta_out):
        if fpath.is_symlink():
            fpath.unlink()
        elif fpath.exists():
            fpath.unlink()

    try:
        sandbox_v2.static_check(program, level)
    except Exception as e:
        return {
            "exec": False,
            "error": "static: " + str(e),
            "stdout": "",
            "seconds": round(time.monotonic() - start, 3),
        }

    pcell_dir = _resolve_pcell_dir()
    if not pcell_dir:
        return {
            "exec": False,
            "error": "RuntimeError: SKY130 PCells not found. Set LAYOUT_PDK_PCELLS or PDKPATH.",
            "stdout": "",
            "seconds": round(time.monotonic() - start, 3),
        }

    inputs = work / "input"
    temporary = work / "runtime_tmp"
    log = work / "execution.log"
    inputs.mkdir(exist_ok=True)
    temporary.mkdir(exist_ok=True)
    (temporary / "shm").mkdir(exist_ok=True)

    (inputs / "program.py").write_text(program, encoding="utf-8")
    payload = sandbox_v2.public_task_payload(task, level=level, route_order=None, static=True)
    (inputs / "task.json").write_text(json.dumps(payload), encoding="utf-8")
    candidate.touch(exist_ok=False)
    meta_out.touch(exist_ok=False)

    use_bwrap = _can_use_bwrap() and sandbox_v2.RUNTIME.is_dir()
    if use_bwrap:
        native_py = TSUMIKI_DIR / "backends/vendor/sky130_native/native.py"
        pins_py = TSUMIKI_DIR / "backends/vendor/sky130_native/pins.py"
        bwrap_bin = os.environ.get("LAYOUT_BWRAP_BIN", "bwrap")
        cmd = [
            bwrap_bin,
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--tmpfs", "/",
            "--ro-bind", "/usr", "/usr",
            "--ro-bind", "/lib", "/lib",
            "--ro-bind", "/lib64", "/lib64",
            "--proc", "/proc",
            "--dev", "/dev",
            "--bind", str(temporary), "/tmp",
            "--bind", str(temporary / "shm"), "/dev/shm",
            "--ro-bind", str(sandbox_v2.RUNTIME), "/runtime",
            "--dir", "/api",
            "--ro-bind", str(native_py), "/api/native.py",
            "--ro-bind", str(pins_py), "/api/pins.py",
            "--ro-bind", str(TSUMIKI_DIR / "api"), "/api/api",
            "--ro-bind", str(TSUMIKI_DIR / "backends"), "/api/backends",
            "--ro-bind", str(pcell_dir), "/pdk/pymacros",
            "--ro-bind", str(INSPECTOR_ENTRY), "/entry.py",
            "--ro-bind", str(inputs), "/input",
            "--ro-bind", str(work), "/work",
            "--bind", str(candidate), "/work/output.gds",
            "--bind", str(meta_out), "/work/layout_meta.json",
            "--chdir", "/work",
            "--remount-ro", "/",
            "--remount-ro", "/dev",
            "--cap-drop", "ALL",
            "--setenv", "HOME", "/tmp",
            "--setenv", "TMPDIR", "/tmp",
            "--setenv", "XDG_CACHE_HOME", "/tmp",
            "--setenv", "LAYOUT_PDK_PCELLS", "/pdk/pymacros",
            "--setenv", "TSUMIKI_SKY130_NATIVE_DIR", "/api",
            "--setenv", "TSUMIKI_GUI_BWRAP", "1",
            "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
            "--setenv", "OPENBLAS_NUM_THREADS", "1",
            "--setenv", "MKL_NUM_THREADS", "1",
            "--setenv", "PYTHONNOUSERSITE", "1",
            "--setenv", "OMP_NUM_THREADS", "1",
            "/runtime/bin/python", "-B", "-I", "/entry.py",
        ]
        deps_env = os.environ.get("LAYOUT_PCELL_DEPS")
        if deps_env and Path(deps_env).is_dir():
            idx_pdk = cmd.index("--ro-bind")
            cmd[idx_pdk:idx_pdk] = ["--ro-bind", str(deps_env), "/deps", "--setenv", "LAYOUT_PCELL_DEPS", "/deps"]
        run_env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        preexec = sandbox_v2.limits
    else:
        cmd = [sys.executable, "-B", str(INSPECTOR_ENTRY)]
        run_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "HOME": str(temporary),
            "TMPDIR": str(temporary),
            "XDG_CACHE_HOME": str(temporary),
            "LAYOUT_PDK_PCELLS": str(pcell_dir),
            "TSUMIKI_GUI_BWRAP": "0",
            "TSUMIKI_GUI_INPUT_DIR": str(inputs),
            "TSUMIKI_GUI_WORK_DIR": str(work),
            "TSUMIKI_GUI_REPO_ROOT": str(REPO_ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
        }
        if os.environ.get("PYTHONPATH"):
            run_env["PYTHONPATH"] = os.environ["PYTHONPATH"]
        if os.environ.get("LD_LIBRARY_PATH"):
            run_env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
        preexec = _subproc_limits

    process = None
    try:
        with log.open("wb") as f:
            process = subprocess.Popen(
                cmd,
                stdout=f,
                stderr=subprocess.STDOUT,
                preexec_fn=preexec,
                start_new_session=True,
                env=run_env,
            )
            deadline = time.monotonic() + float(wall_timeout)
            while process.poll() is None:
                if time.monotonic() > deadline:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise subprocess.TimeoutExpired(cmd, wall_timeout)
                time.sleep(0.05)
            rc = process.returncode
        elapsed = time.monotonic() - start
        log_text = sandbox_v2._extract_error_log(log, max_chars=4000)
        st = candidate.lstat() if candidate.exists() else None
        okay = rc == 0 and st is not None and stat.S_ISREG(st.st_mode) and st.st_size > 0
        err = None if okay else sandbox_v2._format_abnormal_exit(rc, elapsed, log_text)
        meta = {}
        if okay and meta_out.is_file() and meta_out.stat().st_size > 0:
            try:
                meta = json.loads(meta_out.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        return {
            "exec": okay,
            "error": err,
            "stdout": log_text if okay else "",
            "seconds": round(elapsed, 3),
            "gds_path": str(candidate) if okay else None,
            "meta": meta,
            "sandbox_mode": "bwrap" if use_bwrap else "subprocess",
        }
    except subprocess.TimeoutExpired:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        return {
            "exec": False,
            "error": f"TimeoutExpired: Limit ({wall_timeout:.0f}s) exceeded",
            "stdout": "",
            "seconds": round(time.monotonic() - start, 3),
        }
    except Exception as e:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        return {
            "exec": False,
            "error": f"{type(e).__name__}: {e}",
            "stdout": "",
            "seconds": round(time.monotonic() - start, 3),
        }


def gds_to_viewer_json(gds_path: str | Path) -> dict[str, Any]:
    """Convert a GDS file into lightweight layer-by-layer rectangles/polygons for Web Canvas."""
    ly = k.Layout()
    ly.read(str(gds_path))
    tops = ly.top_cells()
    if not tops:
        raise ValueError("GDS has no top cell")
    top = tops[0]
    top.flatten(-1)
    scale = ly.dbu

    layers_out: list[dict[str, Any]] = []
    labels_out: list[dict[str, Any]] = []

    ld_to_idx: dict[tuple[int, int], int] = {}
    for li in ly.layer_indices():
        info = ly.get_info(li)
        ld_to_idx[(info.layer, info.datatype)] = li
        for sh in top.shapes(li).each():
            if sh.is_text():
                labels_out.append({
                    "name": sh.text.string,
                    "layer": int(info.layer),
                    "datatype": int(info.datatype),
                    "x": round(sh.text.x * scale, 4),
                    "y": round(sh.text.y * scale, 4),
                })

    for ldef in LAYER_DEFS:
        li = ld_to_idx.get(ldef["ld"])
        rects: list[list[float]] = []
        polys: list[list[list[float]]] = []
        if li is not None:
            reg = k.Region()
            for sh in top.shapes(li).each():
                if sh.is_text():
                    continue
                if sh.is_box():
                    reg.insert(sh.box)
                elif sh.is_polygon():
                    reg.insert(sh.polygon)
                elif sh.is_path():
                    reg.insert(sh.path.polygon())
            reg.merge()
            for poly in reg.each():
                if poly.is_box():
                    b = poly.bbox()
                    rects.append([
                        round(b.left * scale, 4),
                        round(b.bottom * scale, 4),
                        round(b.right * scale, 4),
                        round(b.top * scale, 4),
                    ])
                elif poly.holes() > 0:
                    hull = [[round(pt.x * scale, 4), round(pt.y * scale, 4)] for pt in poly.each_point_hull()]
                    holes = [
                        [[round(pt.x * scale, 4), round(pt.y * scale, 4)] for pt in poly.each_point_hole(hi)]
                        for hi in range(poly.holes())
                    ]
                    if hull:
                        polys.append({"hull": hull, "holes": [h for h in holes if h]})
                else:
                    pts = [[round(pt.x * scale, 4), round(pt.y * scale, 4)] for pt in poly.each_point_hull()]
                    if pts:
                        polys.append(pts)
        layers_out.append({
            "key": ldef["key"],
            "name": ldef["name"],
            "layer": ldef["ld"][0],
            "datatype": ldef["ld"][1],
            "color": ldef["color"],
            "alpha": ldef["alpha"],
            "stroke": ldef["stroke"],
            "rects": rects,
            "polys": polys,
        })

    tb = top.bbox()
    if tb.empty():
        bbox_um = [0.0, 0.0, 10.0, 10.0]
        area_um2 = 0.0
        aspect = 1.0
    else:
        x0 = round(tb.left * scale, 4)
        y0 = round(tb.bottom * scale, 4)
        x1 = round(tb.right * scale, 4)
        y1 = round(tb.top * scale, 4)
        bbox_um = [x0, y0, x1, y1]
        w = max(1e-6, x1 - x0)
        h = max(1e-6, y1 - y0)
        area_um2 = round(w * h, 3)
        aspect = round(max(w / h, h / w), 3)

    return {
        "bbox_um": bbox_um,
        "area_um2": area_um2,
        "aspect_ratio": aspect,
        "layers": layers_out,
        "labels": labels_out,
    }
