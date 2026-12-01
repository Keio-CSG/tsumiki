"""Linux mount/network/PID isolation with explicit allow-list; fail closed (M2/M3).

Fail-closed bwrap+seccomp sandbox for TSUMIKI API v1.0:
- Fail-closed if bwrap or seccomp are unavailable (no non-isolated fallback, B1)
- Exact symlink/hardlink checks on work/input/output and check_artifacts() quotas
- Vendored, hash-pinned native.py/pins.py mounted from this directory (F7)
- In-sandbox task enumeration queries banned at AST and runtime levels (B3)
- Non-empty diagnostic messages on CPU limit / wall timeout / signal kills (F5)
"""
from __future__ import annotations

import ast
import json
import os
import resource
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

PKG_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(os.environ.get("LAYOUT_SANDBOX_RUNTIME", sys.prefix))
VENDOR_NATIVE_DIR = PKG_ROOT / "backends/vendor/sky130_native"

CPU_LIMIT_SECONDS = int(os.environ.get("TSUMIKI_SANDBOX_CPU_LIMIT", "45"))
WALL_LIMIT_SECONDS = max(60, CPU_LIMIT_SECONDS + 15)
MEM_LIMIT_GIB = 3
FSIZE_LIMIT_MIB = 32


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_LIMIT_SECONDS, CPU_LIMIT_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT_GIB * 1024**3, MEM_LIMIT_GIB * 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (FSIZE_LIMIT_MIB * 1024**2, FSIZE_LIMIT_MIB * 1024**2))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # New PID namespace plus static ban on process creation; do not set a UID-wide
    # nproc quota that could interfere with other jobs of this lab account.
    # Applied after bwrap has created the isolated Python process.


def static_check(program: str, level: str = "L1") -> None:
    if not isinstance(program, str) or len(program) > 64000:
        raise ValueError("Program must be text of at most 64 kB")
    # Harness-only methods, wrong-level methods, and removed task-query APIs (B3/§45)
    forbidden = {
        "route_all",
        "finish",
        "pin",
        "label_ports",
        "save",
        "validate_complete",
        "devices",
        "device_spec",
        "nets",
        "task_ports",
        "unplaced_devices",
        "placed_devices",
    } | ({"route", "wire", "via"} if level == "L1" else set())
    internal = {
        "ly",
        "top",
        "k",
        "Path",
        "CATALOG",
        "heapq",
        "json",
        "itertools",
        "re",
        "builtins",
        "ports",
        "make",
        "schema",
        "mro",
        # R1: forbid format-string / exception / frame / code introspection routes
        "format",
        "format_map",
        "details",
        "args",
        "hint",
        "base_message",
        "with_traceback",
        "add_note",
        "f_back",
        "f_globals",
        "f_builtins",
        "f_locals",
        "f_code",
        "f_trace",
        "gi_frame",
        "gi_code",
        "gi_yieldfrom",
        "cr_frame",
        "cr_code",
        "cr_await",
        "ag_frame",
        "ag_code",
        "ag_await",
        "tb_frame",
        "tb_next",
        "tb_lasti",
        "tb_lineno",
        "co_consts",
        "co_names",
        "co_varnames",
        "co_code",
        "func_globals",
        "func_closure",
        "func_code",
        "im_self",
        "im_func",
    }
    try_nodes = (ast.Try, getattr(ast, "TryStar", ast.Try))
    t = ast.parse(program)
    for n in ast.walk(t):
        bindings = []
        if isinstance(n, ast.alias):
            bindings = [n.asname or n.name]
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.MatchAs, ast.MatchStar, ast.ExceptHandler)):
            bindings = [n.name] if n.name else []
        elif isinstance(n, ast.arg):
            bindings = [n.arg]
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            bindings = n.names
        if any(name.startswith("__") for name in bindings):
            raise ValueError("Reserved runtime bindings forbidden")
        if isinstance(n, try_nodes):
            raise ValueError("Exception handling (try/except) is outside the layout language")
        if isinstance(
            n,
            (ast.ClassDef, ast.With, ast.AsyncWith, ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom),
        ):
            raise ValueError("Classes, context managers and coroutine/generator functions are outside the layout language")
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""]
            if any(m.split(".")[0] not in ("math", "layout_api", "layout_api_v2") for m in mods):
                raise ValueError("Only math and Port imports from layout_api_v2/layout_api are allowed")
            if isinstance(n, ast.Import) and any(m != "math" for m in mods):
                raise ValueError("Only import math or from layout_api_v2 import Port is allowed")
            if isinstance(n, ast.ImportFrom):
                if n.level:
                    raise ValueError("Only absolute imports allowed")
                if n.module in ("layout_api", "layout_api_v2") and any(a.name != "Port" for a in n.names):
                    raise ValueError("Only Port may be imported from layout_api_v2/layout_api")
                if any(a.name.startswith("_") for a in n.names):
                    raise ValueError("Private imports forbidden")
        if isinstance(n, ast.Attribute) and (n.attr.startswith("_") or n.attr in internal | forbidden):
            raise ValueError("Harness-only, private, task-query or wrong-level attribute: " + n.attr)
        # Class patterns carry attribute names as strings, not ast.Attribute.
        # Never let structural pattern matching bypass the API boundary.
        if isinstance(n, ast.MatchClass) and any(a.startswith("_") or a in internal | forbidden for a in n.kwd_attrs):
            raise ValueError("Private or harness-only pattern attributes forbidden")
        if isinstance(n, ast.Name) and (
            (n.id.startswith("__") and n.id != "__name__")
            or n.id
            in {
                "__builtins__",
                "open",
                "eval",
                "exec",
                "compile",
                "format",
                "getattr",
                "setattr",
                "delattr",
                "globals",
                "locals",
                "vars",
                "__import__",
                "breakpoint",
                "input",
                "type",
                "object",
                "help",
                "dir",
            }
        ):
            raise ValueError("Forbidden builtin: " + n.id)


def public_task_payload(
    task: dict[str, Any],
    *,
    level: str = "L1",
    route_order: list[str] | None = None,
    static: bool = True,
) -> dict[str, Any]:
    """Extract ONLY public task inputs needed for typed binding (M3: never answers/grader)."""
    if route_order is not None:
        nets = {n for d in task.get("devices", []) for n in d.get("nets", [])}
        if len(route_order) != len(set(route_order)) or set(route_order) != nets:
            raise ValueError("Route order must cover each task net exactly once")
    public_devices = [
        {
            "name": d["name"],
            "kind": d["kind"],
            "model": d.get("model", ""),
            "w": d["w"],
            "l": d["l"],
            "nf": d.get("nf", 1),
            "m": d.get("m", 1),
            "nets": list(d["nets"]),
        }
        for d in task.get("devices", [])
    ]
    return {
        "id": task.get("id", "task"),
        "ports": list(task.get("ports", [])),
        "devices": public_devices,
        "netlist": task.get("netlist", "") if not public_devices else "",
        "subckt": task.get("subckt", "TOP"),
        "allow_unit_diffusion_sharing": bool(task.get("allow_unit_diffusion_sharing", False)),
        "external_pins": dict(task.get("constraints", {}).get("external_pins", {})),
        "api_level": level,
        "route_order": route_order,
        "restricted_api": bool(static),
    }


def _check_regular_no_link(path: Path, label: str) -> None:
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symlink: {path}")
    if path.exists():
        st = path.lstat()
        if stat.S_ISREG(st.st_mode) and st.st_nlink != 1:
            raise ValueError(f"{label} must not be a hardlink: {path}")


def _cap_line(line: str, max_line: int = 1200) -> str:
    if len(line) <= max_line:
        return line
    suffix = f"... [line truncated, total {len(line)} chars]"
    keep = max(64, max_line - len(suffix))
    return line[:keep] + suffix


def _extract_error_log(log_path: Path, max_chars: int = 4000) -> str:
    """Extract a bounded error log that flags excessive output and never hides the causal line."""
    try:
        file_size = log_path.stat().st_size
    except OSError:
        return ""
    if file_size == 0:
        return ""
    # Read bounded slices so even a multi-MiB log stays fast and memory-safe
    read_tail_bytes = 65536
    truncated_bytes = file_size > read_tail_bytes
    with log_path.open("rb") as f:
        if truncated_bytes:
            head_raw = f.read(1024)
            f.seek(max(0, file_size - read_tail_bytes))
            tail_raw = f.read(read_tail_bytes)
            head_text = head_raw.decode("utf-8", errors="replace")
            raw = tail_raw.decode("utf-8", errors="replace")
        else:
            head_text = ""
            raw = f.read().decode("utf-8", errors="replace")

    lines = [_cap_line(ln) for ln in raw.splitlines()]
    joined = "\n".join(lines)
    if not truncated_bytes and len(joined) <= max_chars:
        return joined

    # Preserve the causal Traceback / final error block intact
    tb_idx = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("Traceback (most recent call last):"):
            tb_idx = i
            break
    if tb_idx is not None:
        causal_lines = lines[tb_idx:]
        pre_lines = lines[:tb_idx]
    else:
        causal_lines = lines[-12:]
        pre_lines = lines[:-12]

    notice = f"[output truncated: {file_size} bytes total; excessive print/output suppressed]"
    causal_block = "\n".join(causal_lines)
    # Cap causal block itself (preserving first + last lines, especially final exception line)
    budget_causal = max_chars - len(notice) - 2
    if len(causal_block) > budget_causal:
        final_line = _cap_line(causal_lines[-1], max_line=min(1400, max(200, budget_causal - 200)))
        head_budget = max(0, budget_causal - len(final_line) - 40)
        head_part = causal_block[:head_budget].rstrip("\n")
        causal_block = f"{head_part}\n... [middle truncated] ...\n{final_line}" if head_part else final_line

    rem = max_chars - len(notice) - len(causal_block) - 2
    prefix_parts = [notice]
    if rem > 80:
        # Include any concise diagnostic summary / stdout-truncation lines if room
        useful_pre = head_text.splitlines()[:4] if truncated_bytes else pre_lines
        picked: list[str] = []
        used = 0
        for ln in useful_pre:
            ln_c = _cap_line(ln, max_line=240)
            if used + len(ln_c) + 1 > min(rem, 900):
                break
            picked.append(ln_c)
            used += len(ln_c) + 1
        if picked:
            prefix_parts.extend(picked)
    prefix_parts.append(causal_block)
    out = "\n".join(prefix_parts)
    if len(out) > max_chars:
        out = out[: max_chars - 32] + "... [error log truncated]"
    return out


def _format_abnormal_exit(rc: int, elapsed: float, raw_msg: str) -> str:
    """Guarantee a clear, non-empty error message for CPU/timeout/signal kills (F5)."""
    msg = raw_msg.strip()
    sig: int | None = None
    if rc < 0:
        sig = -rc
    elif rc >= 128:
        sig = rc - 128

    reason = None
    if sig == signal.SIGXCPU:
        reason = f"CPU time limit ({CPU_LIMIT_SECONDS} s) exceeded (signal SIGXCPU, rc={rc}, elapsed={elapsed:.1f} s)."
    elif sig == signal.SIGXFSZ:
        reason = f"Output file size limit ({FSIZE_LIMIT_MIB} MiB) exceeded (signal SIGXFSZ, rc={rc})."
    elif sig == signal.SIGKILL:
        if elapsed >= CPU_LIMIT_SECONDS - 5.0:
            reason = (
                f"CPU time limit ({CPU_LIMIT_SECONDS} s) or wall-clock limit ({WALL_LIMIT_SECONDS} s) exceeded "
                f"(killed by SIGKILL, rc={rc}, elapsed={elapsed:.1f} s)."
            )
        else:
            reason = (
                f"Sandbox process killed by SIGKILL (rc={rc}, elapsed={elapsed:.1f} s); "
                f"likely exceeded CPU ({CPU_LIMIT_SECONDS} s) or memory ({MEM_LIMIT_GIB} GiB) limit."
            )
    elif sig is not None:
        reason = f"Sandbox process terminated by signal {sig} (rc={rc}, elapsed={elapsed:.1f} s)."
    elif rc != 0 and not msg:
        reason = f"Sandbox exited with non-zero status rc={rc} (elapsed={elapsed:.1f} s) and produced no output."

    if reason and msg:
        return f"{msg}\n[{reason}]"
    return reason or msg or f"Sandbox failed to produce valid output.gds (rc={rc}, elapsed={elapsed:.1f} s)."


def run_v2(
    program: str,
    task: dict[str, Any],
    work: str | Path,
    *,
    level: str = "L1",
    static: bool = True,
    route_order: list[str] | None = None,
    wall_timeout: float = WALL_LIMIT_SECONDS,
) -> dict[str, Any]:
    """Execute a v2 layout program in a strictly fail-closed bwrap+seccomp sandbox."""
    work = Path(work).absolute()
    if any(p.is_symlink() for p in [work, *work.parents]):
        raise ValueError("Sandbox work path must not contain symlinks")
    work.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()

    candidate = work / "output.gds"
    if candidate.is_symlink():
        candidate.unlink()
    elif candidate.exists():
        if not candidate.is_file():
            raise ValueError("Output must be a regular file")
        candidate.unlink()

    if static:
        try:
            static_check(program, level)
        except Exception as e:
            return {"exec": False, "error": "static: " + str(e), "seconds": time.monotonic() - start, "bwrap": False}

    inputs = work / "input"
    temporary = work / "runtime_tmp"
    log = work / "execution.log"
    for p in (inputs, temporary, log):
        _check_regular_no_link(p, "Sandbox artifact")
    inputs.mkdir(exist_ok=True)
    temporary.mkdir(exist_ok=True)
    for p in (inputs / "program.py", inputs / "task.json", temporary / "shm"):
        _check_regular_no_link(p, "Sandbox input/temp")
    (temporary / "shm").mkdir(exist_ok=True)

    (inputs / "program.py").write_text(program, encoding="utf-8")
    payload = public_task_payload(task, level=level, route_order=route_order, static=static)
    (inputs / "task.json").write_text(json.dumps(payload), encoding="utf-8")
    candidate.touch(exist_ok=False)

    # Verify vendored native.py / pins.py exist
    native_py = VENDOR_NATIVE_DIR / "native.py"
    pins_py = VENDOR_NATIVE_DIR / "pins.py"
    if not native_py.is_file() or not pins_py.is_file():
        return {
            "exec": False,
            "error": f"RuntimeError: Vendored SKY130 native.py/pins.py missing under {VENDOR_NATIVE_DIR}",
            "seconds": time.monotonic() - start,
            "bwrap": False,
        }

    pdk_path = os.environ.get("PDKPATH")
    if not pdk_path and os.environ.get("PDK_ROOT"):
        pdk_path = str(Path(os.environ["PDK_ROOT"]) / os.environ.get("PDK", "sky130A"))
    pymacros_dir = Path(
        os.environ.get("SKY130_KLAYOUT_PYMACROS")
        or os.environ.get("LAYOUT_PDK_PCELLS")
        or (str(Path(pdk_path) / "libs.tech/klayout/pymacros") if pdk_path else "")
    )
    if not str(pymacros_dir) or not pymacros_dir.is_dir():
        return {
            "exec": False,
            "error": "RuntimeError: Set PDK_ROOT (or PDKPATH / SKY130_KLAYOUT_PYMACROS) pointing to a valid sky130A installation",
            "seconds": time.monotonic() - start,
            "bwrap": False,
        }
    deps_env = os.environ.get("LAYOUT_PCELL_DEPS", "").strip()
    deps_dir = Path(deps_env) if deps_env and Path(deps_env).is_dir() else (temporary / "empty_deps")
    deps_dir.mkdir(exist_ok=True)

    # A fresh root. /share, HOME, repository, references and grader do not exist.
    # Strictly fail-closed: NEVER fall back to non-isolated host execution (B1/M3).
    bwrap_bin = os.environ.get("LAYOUT_BWRAP_BIN", "bwrap")
    cmd = [
        bwrap_bin,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--tmpfs",
        "/",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind",
        "/lib",
        "/lib",
        "--ro-bind",
        "/lib64",
        "/lib64",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--bind",
        str(temporary),
        "/tmp",
        "--bind",
        str(temporary / "shm"),
        "/dev/shm",
        "--ro-bind",
        str(RUNTIME),
        "/runtime",
        "--dir",
        "/api",
        "--ro-bind",
        str(native_py),
        "/api/native.py",
        "--ro-bind",
        str(pins_py),
        "/api/pins.py",
        "--ro-bind",
        str(PKG_ROOT / "api"),
        "/api/api",
        "--ro-bind",
        str(PKG_ROOT / "backends"),
        "/api/backends",
        "--ro-bind",
        str(deps_dir),
        "/deps",
        "--ro-bind",
        str(pymacros_dir),
        "/pdk/pymacros",
        "--ro-bind",
        str(PKG_ROOT / "api/sandbox_entry_v2.py"),
        "/entry.py",
        "--ro-bind",
        str(inputs),
        "/input",
        "--ro-bind",
        str(work),
        "/work",
        "--bind",
        str(candidate),
        "/work/output.gds",
        "--chdir",
        "/work",
        "--remount-ro",
        "/",
        "--remount-ro",
        "/dev",
        "--cap-drop",
        "ALL",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "TMPDIR",
        "/tmp",
        "--setenv",
        "XDG_CACHE_HOME",
        "/tmp",
        "--setenv",
        "LAYOUT_PCELL_DEPS",
        "/deps",
        "--setenv",
        "LAYOUT_PDK_PCELLS",
        "/pdk/pymacros",
        "--setenv",
        "TSUMIKI_SKY130_NATIVE_DIR",
        "/api",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "OPENBLAS_NUM_THREADS",
        "1",
        "--setenv",
        "MKL_NUM_THREADS",
        "1",
        "--setenv",
        "PYTHONNOUSERSITE",
        "1",
        "--setenv",
        "OMP_NUM_THREADS",
        "1",
        "/runtime/bin/python",
        "-B",
        "-I",
        "/entry.py",
    ]


    process = None
    try:
        def check_artifacts():
            count = 0
            total = 0
            for q in work.rglob("*"):
                try:
                    st = q.lstat()
                except FileNotFoundError:
                    continue
                count += 1
                if stat.S_ISREG(st.st_mode):
                    total += st.st_size
                if stat.S_ISLNK(st.st_mode) or (stat.S_ISREG(st.st_mode) and st.st_nlink != 1):
                    raise RuntimeError("Sandbox link artifact forbidden")
            if count > 256 or total > 64 * 1024**2:
                raise RuntimeError("Sandbox disk quota exceeded")

        with log.open("wb") as f:
            process = subprocess.Popen(
                cmd,
                stdout=f,
                stderr=subprocess.STDOUT,
                preexec_fn=limits,
                start_new_session=True,
                env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            )
            deadline = time.monotonic() + float(wall_timeout)
            while process.poll() is None:
                check_artifacts()
                if time.monotonic() > deadline:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise subprocess.TimeoutExpired(cmd, wall_timeout)
                time.sleep(0.25)
            rc = process.returncode
        check_artifacts()
        elapsed = time.monotonic() - start
        msg = _extract_error_log(log, max_chars=4000)
        candidate = work / "output.gds"
        st = candidate.lstat() if candidate.exists() or candidate.is_symlink() else None
        okay = rc == 0 and st is not None and stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size > 0
        err = None if okay else _format_abnormal_exit(rc, elapsed, msg)
        return {
            "exec": okay,
            "error": err,
            "seconds": elapsed,
            "returncode": rc,
            "bwrap": True,
        }
    except subprocess.TimeoutExpired:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        elapsed = time.monotonic() - start
        return {
            "exec": False,
            "error": f"TimeoutExpired: Sandbox wall-clock limit ({wall_timeout:.0f} s) exceeded (elapsed={elapsed:.1f} s).",
            "seconds": elapsed,
            "returncode": -signal.SIGKILL,
            "bwrap": True,
        }
    except FileNotFoundError as e:
        return {
            "exec": False,
            "error": f"SandboxUnavailableError: Isolation binary {bwrap_bin!r} unavailable ({e}); fail-closed.",
            "seconds": time.monotonic() - start,
            "bwrap": False,
        }
    except Exception as e:
        if process is not None and process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        return {
            "exec": False,
            "error": f"{type(e).__name__}: {e}",
            "seconds": time.monotonic() - start,
            "bwrap": False,
        }


# Alias matching frozen sandbox.py signature convenience
run = run_v2
