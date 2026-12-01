"""Structure-preserving API24 -> API v2 (1.0.0) program converter (B2, R3).

WARNING (R3 — Host Execution / Trust Boundary):
This converter EXECUTES input API24 programs ON THE HOST (outside bwrap+seccomp)
to trace geometry and rewrite calls into API v2. AST static checks, closure
isolation, and `timeout_s` are operational safeguards ONLY, NOT a security
sandbox. Use this utility STRICTLY OFFLINE on already-admitted, hash-pinned
validated legacy layout corpora. NEVER place this converter on any checker,
grader, evaluation CLI, or untrusted-input service path. Converting untrusted
code requires running inside the same bwrap+seccomp isolation as `run_v2`.

Three-tier conversion with exact pre-route mask & port verification:
1. Tier 1 (`ast_structured`): Direct AST rewriting of the API24 source program.
   Preserves original variable names, `c.row_footprint` / `c.footprint` /
   `c.floorplan` / `.bbox` / `c.bounds` / `c.placement_bounds` expressions,
   arithmetic, and non-placement loops, adding `c.snap(...)` only where API24
   silently rounded an off-grid coordinate.
2. Tier 2 (`trace_relative`): When a single AST call site inside a custom helper
   or placement loop emits multiple distinct devices, reconstructs clean relative
   v2 code (`c.floorplan` / `c.row_footprint` / `.bbox` / `c.bounds` /
   `c.placement_bounds`) from the recorded geometry.
3. Tier 3 (`trace_flat`): Fallback emitting grid-aligned coordinates (used for
   programs that originally had no relative placement, or if higher tiers do not
   achieve exact pre-route mask + port identity).
"""
from __future__ import annotations

import ast
import builtins
import collections
import contextlib
import copy
import hashlib
import math
import signal
import sys
import threading
import time
import types
from dataclasses import dataclass, field
from typing import Any

import klayout.db as k

from tsumiki.api.layout_api_v2 import LayoutV2, Port
from tsumiki.api.sandbox_v2 import static_check as static_check_v2
from tsumiki.api.task_binding import DeviceUnit, TaskBinding
from tsumiki.backends.sky130_backend import Sky130Backend


DEFAULT_CONVERTER_TIMEOUT_S = 15.0


class _ConversionTimeoutError(BaseException):
    """Internal BaseException raised when converter host execution exceeds timeout_s (R3)."""


@contextlib.contextmanager
def _converter_timeout(timeout_s: float | None):
    """Bound host execution wall time (SIGALRM on main thread; trace deadline fallback on worker threads)."""
    if timeout_s is None:
        yield
        return
    if (
        isinstance(timeout_s, bool)
        or not isinstance(timeout_s, (int, float))
        or not math.isfinite(timeout_s)
        or timeout_s <= 0
    ):
        raise ValueError(f"timeout_s must be a positive finite number or None, got {timeout_s!r}")
    t_lim = float(timeout_s)
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "setitimer"):
        def _on_alarm(_signum, _frame):
            raise _ConversionTimeoutError(f"Converter host execution exceeded {t_lim:.2f} s timeout")

        prev_handler = signal.getsignal(signal.SIGALRM)
        prev_rem, prev_itv = signal.getitimer(signal.ITIMER_REAL)
        t0 = time.monotonic()
        signal.signal(signal.SIGALRM, _on_alarm)
        signal.setitimer(signal.ITIMER_REAL, t_lim)
        try:
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0.0)
            signal.signal(signal.SIGALRM, prev_handler)
            if prev_rem > 0.0:
                elapsed = time.monotonic() - t0
                signal.setitimer(signal.ITIMER_REAL, max(0.001, prev_rem - elapsed), prev_itv)
    else:
        deadline = time.monotonic() + t_lim
        prev_trace = sys.gettrace()

        def _trace_deadline(frame, event, arg):
            if time.monotonic() > deadline:
                raise _ConversionTimeoutError(f"Converter host execution exceeded {t_lim:.2f} s timeout")
            return _trace_deadline

        sys.settrace(_trace_deadline)
        try:
            yield
        finally:
            sys.settrace(prev_trace)


_REL_ATTRS = frozenset({"row_footprint", "footprint", "bbox", "floorplan", "placement_bounds"})


def has_relative_placement(program: str) -> tuple[bool, list[str]]:
    """Detect whether a program uses relative placement constructs in its AST."""
    tree = ast.parse(program)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in _REL_ATTRS:
            found.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg == "anchor":
            if isinstance(node.value, ast.Constant) and node.value.value in ("ll", "center"):
                found.add(f"anchor_{node.value.value}")
    return bool(found), sorted(found)


def _static_check_api24(program: str) -> None:
    """AST allow-list check matching API24/v2 sandbox rules before executing offline host recorder."""
    if not isinstance(program, str) or len(program) > 64000:
        raise ValueError("Program must be text of at most 64 kB")
    forbidden = {"route_all", "finish", "pin", "label_ports", "save"}
    internal = {
        "ly", "top", "k", "Path", "CATALOG", "heapq", "json", "itertools", "re",
        "builtins", "ports", "make", "schema", "mro",
        "format", "format_map", "details", "args", "hint", "base_message",
        "with_traceback", "add_note",
        "f_back", "f_globals", "f_builtins", "f_locals", "f_code", "f_trace",
        "gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await",
        "ag_frame", "ag_code", "ag_await", "tb_frame", "tb_next", "tb_lasti", "tb_lineno",
        "co_consts", "co_names", "co_varnames", "co_code",
        "func_globals", "func_closure", "func_code", "im_self", "im_func",
    }
    try_nodes = (ast.Try, getattr(ast, "TryStar", ast.Try))
    tree = ast.parse(program)
    for node in ast.walk(tree):
        bindings: list[str] = []
        if isinstance(node, ast.alias):
            bindings = [node.asname or node.name]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.MatchAs, ast.MatchStar, ast.ExceptHandler)):
            bindings = [node.name] if node.name else []
        elif isinstance(node, ast.arg):
            bindings = [node.arg]
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bindings = list(node.names)
        if any(name.startswith("__") for name in bindings):
            raise ValueError("Reserved runtime bindings forbidden")
        if isinstance(node, try_nodes):
            raise ValueError("Exception handling (try/except) is outside the layout language")
        if isinstance(
            node,
            (ast.ClassDef, ast.With, ast.AsyncWith, ast.AsyncFunctionDef, ast.Await, ast.Yield, ast.YieldFrom),
        ):
            raise ValueError("Classes, context managers and coroutine/generator functions are outside the layout language")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(m.split(".")[0] not in ("math", "layout_api") for m in mods):
                raise ValueError("Only math/layout_api imports allowed")
            if isinstance(node, ast.Import) and any(m != "math" for m in mods):
                raise ValueError("Only import math or from layout_api import Port is allowed")
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    raise ValueError("Only absolute imports allowed")
                if node.module == "layout_api" and any(a.name != "Port" for a in node.names):
                    raise ValueError("Only Port may be imported from layout_api")
                if any(a.name.startswith("_") for a in node.names):
                    raise ValueError("Private imports forbidden")
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr in internal | forbidden):
            raise ValueError("Harness-only or private attribute: " + node.attr)
        if isinstance(node, ast.MatchClass) and any(
            a.startswith("_") or a in internal | forbidden for a in node.kwd_attrs
        ):
            raise ValueError("Private or harness-only pattern attributes forbidden")
        if isinstance(node, ast.Name) and (
            (node.id.startswith("__") and node.id != "__name__")
            or node.id
            in {
                "__builtins__", "open", "eval", "exec", "compile", "format", "getattr",
                "setattr", "delattr", "globals", "locals", "vars", "__import__",
                "breakpoint", "input", "type", "object", "help", "dir",
            }
        ):
            raise ValueError("Forbidden builtin: " + node.id)


@dataclass
class _RecInstance:
    rec_id: int
    pins: dict[str, Port]
    bbox: tuple[float, float, float, float]
    parameters: dict[str, Any]
    kind: str

    def terminal(self, name: str) -> Port:
        return self.pins[name]

    def pin(self, name: str) -> Port:
        return self.terminal(name)


@dataclass
class _RecRow:
    rec_id: int
    gates: list[Port]
    diffs: list[Port]
    body: Port | None
    bbox: tuple[float, float, float, float]

    def gate(self, i: int) -> Port:
        return self.gates[i]

    def diff(self, i: int) -> Port:
        return self.diffs[i]


def _grid(v: float, g: float = 0.005) -> float:
    if not math.isfinite(v) or abs(v) > 1000:
        raise ValueError("Coordinate range")
    return round(round(float(v) / g) * g, 6)


def _is_off_grid(v: float, g: float = 0.005) -> bool:
    return abs(float(v) - _grid(v, g)) > 1e-6


def _fmt_num(v: float) -> str:
    rv = round(float(v), 6)
    if rv == 0.0:
        return "0"
    if abs(rv - round(rv)) < 1e-9:
        return str(int(round(rv)))
    return f"{rv:g}"


def _layout_mask_hash(ly: k.Layout, top: k.Cell) -> str:
    """Exact pre-route layer-wise merged mask hash (includes DBU)."""
    dup = ly.dup()
    cell = dup.cell(top.cell_index())
    cell.flatten(-1)
    h = hashlib.sha256()
    h.update(f"dbu={dup.dbu:.9g};".encode())
    layers = sorted((dup.get_info(i).layer, dup.get_info(i).datatype, i) for i in dup.layer_indices())
    for lno, dt, idx in layers:
        reg = k.Region()
        texts = []
        for sh in cell.shapes(idx).each():
            if sh.is_text():
                texts.append((sh.text.string, sh.text.x, sh.text.y))
            elif sh.is_box():
                reg.insert(sh.box)
            elif sh.is_polygon():
                reg.insert(sh.polygon)
            elif sh.is_path():
                reg.insert(sh.path.polygon())
        reg.merge()
        if not reg.is_empty():
            h.update(f"L{lno}/{dt}:".encode())
            for ps in sorted(str(p) for p in reg.each()):
                h.update(ps.encode())
                h.update(b";")
        if texts:
            h.update(f"T{lno}/{dt}:".encode())
            for t in sorted(texts):
                h.update(repr(t).encode())
    return h.hexdigest()


class _API24Recorder:
    """Exact API24-compatible recording proxy using unmodified vendored SKY130 PCells."""

    def __init__(self, backend: Sky130Backend):
        self._backend = backend
        self._ly = k.Layout()
        self._ly.dbu = backend.dbu_um
        self._top = self._ly.create_cell("TOP")
        self._ports: list[Port] = []
        self._escapes: dict[int, tuple[float, float]] = {}
        self._external_pins: dict[str, Port] = {}
        self.ops: list[dict[str, Any]] = []
        self.fp_ops: list[dict[str, Any]] = []
        self.floorplan_ops: list[dict[str, Any]] = []
        self.bounds_ops: list[dict[str, Any]] = []
        self._bounds_map: dict[tuple[float, float, float, float], list[int]] = {}
        self._handle_bboxes: dict[int, tuple[float, float, float, float]] = {}
        self._next_id = 0
        self._call_stack: list[int] = []

    def _cur_stack(self) -> tuple[int, ...]:
        return tuple(self._call_stack)

    def parameters(self, device: str):
        return self._backend.pcell_schema(device)

    def _transform(self, x: float, y: float, rotation: int = 0, mirror: bool = False) -> k.Trans:
        if rotation not in (0, 90, 180, 270):
            raise ValueError("Rotation must be 0/90/180/270")
        scale = round(1.0 / self._backend.dbu_um)
        return k.Trans((rotation // 90 + (2 if mirror else 0)) % 4, bool(mirror), round(x * scale), round(y * scale))

    def _insert(self, src, cell, x, y, rotation=0, mirror=False):
        tr = self._transform(x, y, rotation, mirror)
        for idx in src.layer_indices():
            self._top.shapes(self._ly.layer(src.get_info(idx))).insert(
                k.Region(cell.begin_shapes_rec(idx)).transformed(tr)
            )

    def _raw_pcell(self, device, params, x=0.0, y=0.0, nets=None, rotation=0, mirror=False):
        x, y = _grid(x), _grid(y)
        tr = self._transform(x, y, rotation, mirror)
        linear = self._transform(0, 0, rotation, mirror)
        src, cell = self._backend.make_pcell(device, params)
        graph, roots = self._backend.discover_pins(src, cell, device)
        nets = nets or {}
        pins: dict[str, Port] = {}
        local_anchors: dict[str, tuple[float, float]] = {}
        dbu = self._backend.dbu_um
        scale = round(1.0 / dbu)
        active = k.Region(cell.begin_shapes_rec(src.layer(65, 20))).bbox()
        for name, root in roots.items():
            layer, reg = graph.shapes(root)
            lev = int(layer[1:]) if layer.startswith("m") else 0
            rects = list(reg.decompose_trapezoids_to_region().each())
            b = max(rects, key=lambda p: p.area()).bbox()
            px, py = b.center().x * dbu, b.center().y * dbu
            if device in ("nfet", "pfet"):
                if name.startswith("G"):
                    px = graph.channels[int(name[1:])][0] * dbu
                elif name.startswith("SD"):
                    py = active.bottom * dbu + 0.15 if int(name[2:]) % 2 == 0 else active.top * dbu - 0.15
                    if (
                        len(graph.channels) > 1
                        and params.get("gate_con_pos") == "bottom"
                        and params.get("inter_sd_l", 0.3) >= 0.75
                    ):
                        py = active.top * dbu - 0.15
                    if (
                        len(graph.channels) > 1
                        and params.get("gate_con_pos") == "top"
                        and params.get("inter_sd_l", 0.3) >= 0.75
                    ):
                        py = active.bottom * dbu + 0.15
                elif name == "B":
                    bb = reg.bbox()
                    px, py = (bb.left + 150) * dbu, (bb.bottom + 150) * dbu
            if device == "guard_ring_gen":
                bb = reg.bbox()
                px, py = (bb.left + 150) * dbu, (bb.bottom + 150) * dbu
            if name in nets:
                net = nets[name]
            elif device in ("nfet", "pfet") and name.startswith("G") and "G" in nets:
                net = nets["G"]
            elif device in ("nfet", "pfet") and name.startswith("SD"):
                net = nets.get("D" if int(name[2:]) % 2 == 0 else "S", name)
            else:
                net = name
            local_anchors[name] = (px, py)
            world = tr * k.Point(round(px * scale), round(py * scale))
            world_rects = [poly.transformed(tr) for poly in rects]
            boxes = tuple(
                tuple(v * dbu for v in (p.bbox().left, p.bbox().bottom, p.bbox().right, p.bbox().top))
                for p in world_rects
            )
            polygons = tuple(
                tuple((pt.x * dbu, pt.y * dbu) for pt in poly.each_point_hull())
                for poly in world_rects
            )
            pins[name] = Port(net, _grid(world.x * dbu), _grid(world.y * dbu), lev, boxes, polygons)
        self._insert(src, cell, x, y, rotation, mirror)
        for name, p in pins.items():
            self._ports.append(p)
            if device in ("nfet", "pfet") and len(graph.channels) > 1 and params.get("w", 1.0) < 0.6 and name.startswith("G"):
                side = -1 if local_anchors[name][1] < (active.bottom + active.top) * 0.0005 else 1
                delta = linear * k.Vector(0, 350 * side)
                self._escapes[id(p)] = (_grid(p.x + delta.x * dbu), _grid(p.y + delta.y * dbu))
            elif device in ("nfet", "pfet") and len(graph.channels) == 1 and name.startswith("SD"):
                delta = linear * k.Vector(-700 if name == "SD0" else 700, 0)
                self._escapes[id(p)] = (_grid(p.x + delta.x * dbu), _grid(p.y + delta.y * dbu))
            elif (
                device in ("nfet", "pfet")
                and len(graph.channels) > 1
                and params.get("gate_con_pos") in ("bottom", "top")
                and params.get("inter_sd_l", 0.3) >= 0.75
                and name in ("SD0", "SD" + str(len(graph.channels)))
            ):
                delta = linear * k.Vector(-300 if name == "SD0" else 300, 0)
                self._escapes[id(p)] = (_grid(p.x + delta.x * dbu), _grid(p.y + delta.y * dbu))
        bb = cell.bbox().transformed(tr)
        bbox = tuple(v * dbu for v in (bb.left, bb.bottom, bb.right, bb.top))
        return pins, bbox

    def footprint(self, device, params, rotation=0, mirror=False, _from_row_fp: bool = False):
        params_d = dict(params)
        _, c = self._backend.make_pcell(device, params_d)
        b = c.bbox().transformed(self._transform(0, 0, rotation, mirror))
        bbox = tuple(v * self._backend.dbu_um for v in (b.left, b.bottom, b.right, b.top))
        if not _from_row_fp:
            rec_entry: dict[str, Any] = {
                "op": "footprint",
                "call_stack": self._cur_stack(),
                "device": device,
                "rotation": int(rotation),
                "mirror": bool(mirror),
                "bbox": bbox,
                "raw_params": params_d,
            }
            if device in ("nfet", "pfet"):
                default_model = "sky130_fd_pr__nfet_01v8" if device == "nfet" else "sky130_fd_pr__pfet_01v8"
                bulk = params_d.get("bulk", "None")
                guard = bulk == "guard ring"
                extra_opts = {}
                for opt_k in ("bulk", "grw", "gate_con_pos", "sd_con_col", "inter_sd_l", "con_bet_fin", "interdig", "patt"):
                    if opt_k in params_d:
                        if opt_k == "bulk" and params_d[opt_k] in ("None", None, "guard ring"):
                            continue
                        extra_opts[opt_k] = params_d[opt_k]
                if "grw" not in params_d and guard:
                    extra_opts["grw"] = 0.17
                rec_entry.update(
                    kind=device,
                    model=params_d.get("type", default_model),
                    w=float(params_d.get("w", 0.42)),
                    l=float(params_d.get("l", 0.15)),
                    nf=int(params_d.get("nf", 1)),
                    guard=guard,
                    extra_opts=extra_opts,
                )
            elif device == "mim_cap":
                rec_entry.update(
                    kind="mim",
                    model="sky130_fd_pr__cap_mim_m3_1",
                    w=float(params_d.get("w", 2.0)),
                    l=float(params_d.get("l", 2.0)),
                    nf=1,
                    guard=True,
                    extra_opts={},
                )
            elif device == "res_poly":
                extra_len = self._backend.res_extra_len_um()
                model_name = params_d.get("type", "sky130_fd_pr__res_high_po_0p35")
                default_w = 0.35
                if "__res_high_po_" in model_name or "__res_xhigh_po_" in model_name:
                    try:
                        default_w = float(model_name.rsplit("_", 1)[-1].replace("p", "."))
                    except ValueError:
                        default_w = 0.35
                extra_opts = {"grw": params_d["grw"]} if "grw" in params_d else {}
                rec_entry.update(
                    kind="res",
                    model=model_name,
                    w=float(params_d.get("w", default_w)),
                    l=round(float(params_d.get("len", 2.0)) + extra_len, 6),
                    nf=1,
                    guard=bool(int(params_d.get("gr", 0))),
                    extra_opts=extra_opts,
                )
            self.fp_ops.append(rec_entry)
        return bbox

    def row_footprint(self, kind, nf, w=1.0, l=0.15, guard=True, rotation=0, mirror=False, **options):
        params = dict(
            w=w,
            l=l,
            nf=nf,
            bulk="guard ring" if guard else "None",
            gate_con_pos="alternating",
            interdig=False,
            grw=0.3,
        )
        params.update(options)
        bbox = self.footprint(kind, params, rotation, mirror, _from_row_fp=True)
        default_model = "sky130_fd_pr__nfet_01v8" if kind == "nfet" else "sky130_fd_pr__pfet_01v8"
        extra_opts = {k_: v_ for k_, v_ in options.items() if k_ != "type"}
        self.fp_ops.append(
            {
                "op": "row_footprint",
                "call_stack": self._cur_stack(),
                "kind": kind,
                "model": params.get("type", default_model),
                "w": float(w),
                "l": float(l),
                "nf": int(nf),
                "guard": bool(guard),
                "rotation": int(rotation),
                "mirror": bool(mirror),
                "extra_opts": extra_opts,
                "bbox": bbox,
            }
        )
        return bbox

    def row(self, kind, gates, diffs, body, x, y, w=1.0, l=0.15, guard=True, mirror=False, rotation=0, **options):
        n = len(gates)
        if len(diffs) != n + 1:
            raise ValueError("diffs length must be nf+1")
        gates = list(gates)
        diffs = list(diffs)
        raw_x, raw_y = float(x), float(y)
        params = dict(
            w=w,
            l=l,
            nf=n,
            bulk="guard ring" if guard else "None",
            gate_con_pos="alternating",
            interdig=False,
            grw=0.3,
        )
        params.update(options)
        nets = {**{f"G{i}": v for i, v in enumerate(gates)}, **{f"SD{i}": v for i, v in enumerate(diffs)}, "B": body}
        pins, bbox = self._raw_pcell(kind, params, raw_x, raw_y, nets, rotation=rotation, mirror=mirror)
        rec_id = self._next_id
        self._next_id += 1
        default_model = "sky130_fd_pr__nfet_01v8" if kind == "nfet" else "sky130_fd_pr__pfet_01v8"
        extra_opts = {k_: v_ for k_, v_ in options.items() if k_ != "type"}
        self.ops.append(
            {
                "op": "fet_row",
                "source_method": "row",
                "call_stack": self._cur_stack(),
                "rec_id": rec_id,
                "kind": kind,
                "model": params.get("type", default_model),
                "w": float(w),
                "l": float(l),
                "gates": gates,
                "diffs": diffs,
                "body": body,
                "raw_x": raw_x,
                "raw_y": raw_y,
                "x": _grid(raw_x),
                "y": _grid(raw_y),
                "guard": bool(guard),
                "rotation": int(rotation),
                "mirror": bool(mirror),
                "extra_opts": extra_opts,
                "bbox": bbox,
            }
        )
        self._handle_bboxes[rec_id] = bbox
        gs = [pins[f"G{i}"] for i in range(n)]
        ds = [pins[f"SD{i}"] for i in range(n + 1)]
        return _RecRow(rec_id, gs, ds, pins.get("B"), bbox)

    def pcell(self, device, params, x=0.0, y=0.0, nets=None, rotation=0, mirror=False, _source_method: str = "pcell"):
        params = dict(params)
        nets = dict(nets or {})
        raw_x, raw_y = float(x), float(y)
        pins, bbox = self._raw_pcell(device, params, raw_x, raw_y, nets, rotation=rotation, mirror=mirror)
        rec_id = self._next_id
        self._next_id += 1
        self._handle_bboxes[rec_id] = bbox
        if device in ("nfet", "pfet"):
            nf = int(params.get("nf", 1))
            gates = [pins[f"G{i}"].net for i in range(nf)]
            diffs = [pins[f"SD{i}"].net for i in range(nf + 1)]
            body = pins["B"].net if "B" in pins else nets.get("B")
            default_model = "sky130_fd_pr__nfet_01v8" if device == "nfet" else "sky130_fd_pr__pfet_01v8"
            bulk = params.get("bulk", "None")
            guard = bulk == "guard ring"
            extra_opts = {}
            for opt_k in ("bulk", "grw", "gate_con_pos", "sd_con_col", "inter_sd_l", "con_bet_fin", "interdig", "patt"):
                if opt_k in params:
                    if opt_k == "bulk" and params[opt_k] in ("None", None, "guard ring"):
                        continue
                    extra_opts[opt_k] = params[opt_k]
            if "grw" not in params and guard:
                extra_opts["grw"] = 0.17
            self.ops.append(
                {
                    "op": "fet_row",
                    "source_method": _source_method,
                    "call_stack": self._cur_stack(),
                    "rec_id": rec_id,
                    "kind": device,
                    "model": params.get("type", default_model),
                    "w": float(params.get("w", 0.42)),
                    "l": float(params.get("l", 0.15)),
                    "gates": gates,
                    "diffs": diffs,
                    "body": body,
                    "raw_x": raw_x,
                    "raw_y": raw_y,
                    "x": _grid(raw_x),
                    "y": _grid(raw_y),
                    "guard": guard,
                    "rotation": int(rotation),
                    "mirror": bool(mirror),
                    "extra_opts": extra_opts,
                    "bbox": bbox,
                }
            )
        elif device == "mim_cap":
            t_param = params.get("type", "sky130_fd_pr__model__cap_mim")
            spice_model = (
                "sky130_fd_pr__cap_mim_m3_2"
                if t_param == "sky130_fd_pr__model__cap_mim_m4"
                else "sky130_fd_pr__cap_mim_m3_1"
            )
            self.ops.append(
                {
                    "op": "mim",
                    "source_method": _source_method,
                    "call_stack": self._cur_stack(),
                    "rec_id": rec_id,
                    "kind": "mim",
                    "model": spice_model,
                    "w": float(params.get("w", 2.0)),
                    "l": float(params.get("l", 2.0)),
                    "p_net": pins["P"].net,
                    "n_net": pins["N"].net,
                    "raw_x": raw_x,
                    "raw_y": raw_y,
                    "x": _grid(raw_x),
                    "y": _grid(raw_y),
                    "rotation": int(rotation),
                    "mirror": bool(mirror),
                    "extra_opts": {},
                    "bbox": bbox,
                }
            )
        elif device == "res_poly":
            extra_len = self._backend.res_extra_len_um()
            l_elec = round(float(params.get("len", 2.0)) + extra_len, 6)
            gr = int(params.get("gr", 0))
            model_name = params.get("type", "sky130_fd_pr__res_high_po_0p35")
            default_w = 0.35
            if "__res_high_po_" in model_name or "__res_xhigh_po_" in model_name:
                try:
                    default_w = float(model_name.rsplit("_", 1)[-1].replace("p", "."))
                except ValueError:
                    default_w = 0.35
            extra_opts = {}
            if "grw" in params:
                extra_opts["grw"] = params["grw"]
            self.ops.append(
                {
                    "op": "res",
                    "source_method": _source_method,
                    "call_stack": self._cur_stack(),
                    "rec_id": rec_id,
                    "kind": "res",
                    "model": model_name,
                    "w": float(params.get("w", default_w)),
                    "l": l_elec,
                    "p_net": pins["P"].net,
                    "n_net": pins["N"].net,
                    "body": pins["B"].net if "B" in pins else nets.get("B"),
                    "raw_x": raw_x,
                    "raw_y": raw_y,
                    "x": _grid(raw_x),
                    "y": _grid(raw_y),
                    "guard": bool(gr),
                    "rotation": int(rotation),
                    "mirror": bool(mirror),
                    "extra_opts": extra_opts,
                    "bbox": bbox,
                }
            )
        else:
            self.ops.append({"op": "unsupported_pcell", "call_stack": self._cur_stack(), "device": device, "params": params})
        return _RecInstance(rec_id, pins, bbox, dict(params), device)

    def cap(self, p, n, x, y, size=2):
        inst = self.pcell("mim_cap", {"w": size, "l": size}, x, y, {"P": p, "N": n}, _source_method="cap")
        return [inst.pins["P"], inst.pins["N"]]

    def res(self, p, n, body, x, y, length=2, type="sky130_fd_pr__res_high_po_0p35", w=0.35):
        extra = self._backend.res_extra_len_um()
        inst = self.pcell(
            "res_poly",
            {"type": type, "len": _grid(length - extra), "w": w, "gr": 1},
            x,
            y,
            {"P": p, "N": n, "B": body},
            _source_method="res",
        )
        return list(inst.pins.values())

    def shared_guard(self, kind, body, bounds, margin=0.5, grw=0.3):
        x0, y0, x1, y1 = [float(v) for v in bounds]
        bkey = tuple(round(v, 6) for v in (x0, y0, x1, y1))
        scale = round(1.0 / self._backend.dbu_um)
        params = {
            "in_w": _grid(x1 - x0 + 2 * margin),
            "in_l": _grid(y1 - y0 + 2 * margin),
            "grw": grw,
            "con_lev": "metal1",
            "implant_type": "psdm" if kind == "nfet" else "nsdm",
        }
        pins, bbox = self._raw_pcell("guard_ring_gen", params, _grid(x0 - margin), _grid(y0 - margin), {"B": body})
        if kind == "pfet":
            self._top.shapes(self._ly.layer(64, 20)).insert(
                k.Box(
                    round((bbox[0] - 0.18) * scale),
                    round((bbox[1] - 0.18) * scale),
                    round((bbox[2] + 0.18) * scale),
                    round((bbox[3] + 0.18) * scale),
                )
            )
        # Apply exact same guard body anchor selection as LayoutV2/API24 so pre-route ports match 1:1
        old = pins["B"]
        targets = [self._escapes.get(id(p), (p.x, p.y)) for p in self._ports if p.net == body and p is not old]
        if targets:
            bx0 = min(b[0] for b in old.boxes)
            by0 = min(b[1] for b in old.boxes)
            bx1 = max(b[2] for b in old.boxes)
            by1 = max(b[3] for b in old.boxes)
            xx = [bx0 + 0.15, (bx0 + bx1) / 2.0, bx1 - 0.15]
            yy = [by0 + 0.15, (by0 + by1) / 2.0, by1 - 0.15]
            candidates = [(x, y) for x in xx for y in yy if x != xx[1] or y != yy[1]]
            for tx, ty in targets:
                candidates.extend(
                    [
                        (max(xx[0], min(tx, xx[2])), yy[0]),
                        (max(xx[0], min(tx, xx[2])), yy[2]),
                        (xx[0], max(yy[0], min(ty, yy[2]))),
                        (xx[2], max(yy[0], min(ty, yy[2]))),
                    ]
                )
            valid = []
            for cx, cy in candidates:
                cx, cy = _grid(cx), _grid(cy)
                if not any(
                    k.Polygon([k.Point(round(a * scale), round(b * scale)) for a, b in poly]).inside(
                        k.Point(round(cx * scale), round(cy * scale))
                    )
                    for poly in old.polygons
                ):
                    continue
                clear = True
                for p in self._ports:
                    if p.net == body:
                        continue
                    px, py = self._escapes.get(id(p), (p.x, p.y))
                    dx = max(0.0, abs(cx - px) - 0.6)
                    dy = max(0.0, abs(cy - py) - 0.4)
                    if math.hypot(dx, dy) < 0.3 - 1e-6:
                        clear = False
                        break
                if clear:
                    valid.append((min(abs(cx - a) + abs(cy - b) for a, b in targets), cx, cy))
            if valid:
                _, nx, ny = min(valid)
                new_p = Port(old.net, nx, ny, old.layer, old.boxes, old.polygons)
                pins["B"] = new_p
                self._ports = [new_p if p is old else p for p in self._ports]
        rec_id = self._next_id
        self._next_id += 1
        self._handle_bboxes[rec_id] = bbox
        self.ops.append(
            {
                "op": "shared_guard",
                "call_stack": self._cur_stack(),
                "rec_id": rec_id,
                "kind": kind,
                "body": body,
                "raw_bounds": (x0, y0, x1, y1),
                "bounds": bkey,
                "bounds_handles": self._bounds_map.get(bkey),
                "margin": float(margin),
                "grw": float(grw),
                "bbox": bbox,
            }
        )
        return _RecInstance(rec_id, pins, bbox, params, "guard_ring_gen")

    def bounds(self, items):
        bb = (
            min(a.bbox[0] for a in items),
            min(a.bbox[1] for a in items),
            max(a.bbox[2] for a in items),
            max(a.bbox[3] for a in items),
        )
        bkey = tuple(round(float(v), 6) for v in bb)
        ids = [a.rec_id for a in items if hasattr(a, "rec_id")]
        if len(ids) == len(items):
            self._bounds_map[bkey] = ids
            self.bounds_ops.append({"call_stack": self._cur_stack(), "handles": ids, "bbox": bb})
        return bb

    def placement_bounds(self):
        b = self._top.bbox()
        if b.empty():
            return (0.0, 0.0, 0.0, 0.0)
        return tuple(v * self._backend.dbu_um for v in (b.left, b.bottom, b.right, b.top))

    def floorplan(self, items, columns=3, gap=0.7):
        raw_gap = float(gap)
        result = []
        y = 0.0
        for start in range(0, len(items), columns):
            x = 0.0
            row = items[start : start + columns]
            height = max(v[3] - v[1] for v in row)
            for b in row:
                result.append((_grid(x - b[0]), _grid(y - b[1])))
                x += b[2] - b[0] + gap
            y += height + gap
        self.floorplan_ops.append(
            {
                "call_stack": self._cur_stack(),
                "items": [tuple(float(v) for v in b) for b in items],
                "columns": int(columns),
                "raw_gap": raw_gap,
                "gap": _grid(raw_gap),
                "result": list(result),
            }
        )
        return result

    def external_pin(self, net, x, y, layer=3):
        raw_x, raw_y = float(x), float(y)
        p = Port(net, _grid(raw_x), _grid(raw_y), layer)
        scale = round(1.0 / self._backend.dbu_um)
        box = k.Box(
            round((p.x - 0.3) * scale),
            round((p.y - 0.2) * scale),
            round((p.x + 0.3) * scale),
            round((p.y + 0.2) * scale),
        )
        self._top.shapes(self._ly.layer(*self._backend.metal_gds_layer(layer))).insert(box)
        self._ports.append(p)
        self._external_pins[net] = p
        self.ops.append(
            {
                "op": "external_pin",
                "call_stack": self._cur_stack(),
                "net": net,
                "raw_x": raw_x,
                "raw_y": raw_y,
                "x": p.x,
                "y": p.y,
                "layer": int(layer),
            }
        )
        return p

    def floorplan_rail(self, net, x0, y0, x1, y1, width=1.0, layer=4):
        raw_vals = tuple(float(v) for v in (x0, y0, x1, y1, width))
        x0, y0, x1, y1, width = [_grid(v) for v in raw_vals]
        scale = round(1.0 / self._backend.dbu_um)
        b = k.Box(
            round((min(x0, x1) - width / 2) * scale),
            round((min(y0, y1) - width / 2) * scale),
            round((max(x0, x1) + width / 2) * scale),
            round((max(y0, y1) + width / 2) * scale),
        )
        self._top.shapes(self._ly.layer(*self._backend.metal_gds_layer(layer))).insert(b)
        a = Port(net, x0, y0, layer)
        z = Port(net, x1, y1, layer)
        self._ports[0:0] = [a, z]
        self.ops.append(
            {
                "op": "floorplan_rail",
                "call_stack": self._cur_stack(),
                "net": net,
                "raw_vals": raw_vals,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "width": width,
                "layer": int(layer),
            }
        )
        return a, z

    def route(self, net, ports=None, waypoints=None, margin=2.8):
        self.ops.append(
            {
                "op": "route",
                "call_stack": self._cur_stack(),
                "net": net,
                "waypoints": waypoints,
                "margin": float(margin),
            }
        )


def _make_recorder_view(rec: _API24Recorder):
    """Closure-isolated facade over _API24Recorder with zero attribute path to _backend."""
    class _RecorderView:
        __slots__ = ()

        def parameters(self, *a, **kw):
            return rec.parameters(*a, **kw)

        def footprint(self, *a, **kw):
            return rec.footprint(*a, **kw)

        def row_footprint(self, *a, **kw):
            return rec.row_footprint(*a, **kw)

        def row(self, *a, **kw):
            return rec.row(*a, **kw)

        def pcell(self, *a, **kw):
            return rec.pcell(*a, **kw)

        def cap(self, *a, **kw):
            return rec.cap(*a, **kw)

        def res(self, *a, **kw):
            return rec.res(*a, **kw)

        def shared_guard(self, *a, **kw):
            return rec.shared_guard(*a, **kw)

        def bounds(self, *a, **kw):
            return rec.bounds(*a, **kw)

        def placement_bounds(self, *a, **kw):
            return rec.placement_bounds(*a, **kw)

        def floorplan(self, *a, **kw):
            return rec.floorplan(*a, **kw)

        def external_pin(self, *a, **kw):
            return rec.external_pin(*a, **kw)

        def floorplan_rail(self, *a, **kw):
            return rec.floorplan_rail(*a, **kw)

        def route(self, *a, **kw):
            return rec.route(*a, **kw)

    return _RecorderView()


def _tag_calls_ast(tree: ast.AST) -> tuple[ast.AST, dict[int, ast.Call]]:
    """Return an instrumented AST copy wrapping every Call with __trace_call__(cid, fn, ...)."""
    call_map: dict[int, ast.Call] = {}
    orig_calls: list[ast.Call] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            orig_calls.append(node)
    for cid, node in enumerate(orig_calls):
        call_map[cid] = node

    # Assign identical DFS order IDs on a deep copy for execution instrumentation
    inst_tree = copy.deepcopy(tree)
    inst_calls: list[ast.Call] = [n for n in ast.walk(inst_tree) if isinstance(n, ast.Call)]
    id_by_obj = {id(n): cid for cid, n in enumerate(inst_calls)}

    class _Instrumenter(ast.NodeTransformer):
        def visit_Call(self, node: ast.Call) -> ast.AST:
            cid = id_by_obj.get(id(node))
            self.generic_visit(node)
            if cid is None:
                return node
            return ast.Call(
                func=ast.Name(id="__trace_call__", ctx=ast.Load()),
                args=[ast.Constant(value=cid), node.func, *node.args],
                keywords=node.keywords,
            )

    inst_tree = _Instrumenter().visit(inst_tree)
    ast.fix_missing_locations(inst_tree)
    return inst_tree, call_map


@dataclass
class ConversionResult:
    ok: bool
    v2_program: str | None = None
    reason: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)


def _match_fet_row_to_units(
    op: dict[str, Any],
    remaining: list[DeviceUnit],
    binding: TaskBinding,
) -> tuple[list[DeviceUnit], list[DeviceUnit]] | None:
    """Match a recorded API24 FET row to exact remaining TaskBinding units."""
    gates = op["gates"]
    diffs = op["diffs"]
    nf_row = len(gates)
    kind = op["kind"]
    model = op["model"]
    w = round(float(op["w"]), 4)
    l = round(float(op["l"]), 4)
    body = op["body"]

    finger_sigs = []
    for i in range(nf_row):
        sd = tuple(sorted([diffs[i], diffs[i + 1]]))
        finger_sigs.append((kind, model, w, l, gates[i], sd, body))

    needed_by_sig = collections.Counter(finger_sigs)
    chosen_units: dict[tuple[Any, ...], list[DeviceUnit]] = {}
    used_base_names: set[str] = set()

    for sig, req_count in needed_by_sig.items():
        s_kind, s_model, s_w, s_l, s_g, s_sd, s_body = sig
        candidates = [
            u
            for u in remaining
            if u.is_fet
            and u.kind == s_kind
            and u.model == s_model
            and abs(round(u.w, 4) - s_w) <= 1e-4
            and abs(round(u.l, 4) - s_l) <= 1e-4
            and u.gate == s_g
            and tuple(sorted([u.drain, u.source])) == s_sd
            and (s_body is None or u.body == s_body)
            and u.base_name not in used_base_names
        ]
        picked: list[DeviceUnit] | None = None
        exact = [u for u in candidates if u.nf == req_count]
        if exact:
            picked = [exact[0]]
        elif binding.allow_unit_diffusion_sharing:
            unit1 = [u for u in candidates if u.nf == 1 and u.m_total == 1]
            if len(unit1) >= req_count:
                picked = unit1[:req_count]
        if picked is None:
            return None
        for u in picked:
            used_base_names.add(u.base_name)
        chosen_units[sig] = picked

    slot_pool: dict[tuple[Any, ...], list[DeviceUnit]] = {}
    for sig, units in chosen_units.items():
        pool: list[DeviceUnit] = []
        for u in units:
            pool.extend([u] * u.nf)
        slot_pool[sig] = pool

    finger_units: list[DeviceUnit] = []
    for sig in finger_sigs:
        finger_units.append(slot_pool[sig].pop(0))

    seen_uids: set[str] = set()
    distinct_units: list[DeviceUnit] = []
    for u in finger_units:
        if u.unit_id not in seen_uids:
            seen_uids.add(u.unit_id)
            distinct_units.append(u)
    return finger_units, distinct_units


def _exec_api24_recorder(program: str, backend: Sky130Backend) -> tuple[_API24Recorder, ast.Module, dict[int, ast.Call]]:
    _static_check_api24(program)
    orig_tree = ast.parse(program)
    inst_tree, call_map = _tag_calls_ast(orig_tree)
    rec = _API24Recorder(backend)
    view = _make_recorder_view(rec)
    port_mod = types.ModuleType("layout_api")
    port_mod.Port = Port
    safe_names = [
        "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float",
        "frozenset", "int", "isinstance", "len", "list", "map", "max", "min", "next",
        "pow", "print", "range", "reversed", "round", "set", "slice", "sorted", "str",
        "sum", "tuple", "zip", "Exception", "ValueError", "RuntimeError", "AssertionError",
    ]
    safe = {name: getattr(builtins, name) for name in safe_names}

    def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "math":
            return math
        if name == "layout_api" and tuple(fromlist) == ("Port",):
            return port_mod
        raise ImportError(f"Blocked import in API24 recorder: {name}")

    def _trace_call(cid, fn, *args, **kwargs):
        rec._call_stack.append(cid)
        try:
            return fn(*args, **kwargs)
        finally:
            rec._call_stack.pop()

    safe["__import__"] = restricted_import
    ns: dict[str, Any] = {
        "__name__": "__api24_convert__",
        "__builtins__": safe,
        "__trace_call__": _trace_call,
    }
    exec(compile(inst_tree, "<api24_program>", "exec"), ns)
    if "build" not in ns:
        raise ValueError("API24 program does not define build(c)")
    ns["build"](view)
    return rec, orig_tree, call_map


def _compact_device_list_expr(finger_units: list[DeviceUnit]) -> tuple[bool, list[str]]:
    """Determine if finger_units is contiguous whole-device list or explicit per-finger pattern."""
    distinct = list(dict.fromkeys(u.unit_id for u in finger_units))
    if len(distinct) == 1:
        return True, [distinct[0]]
    expanded_whole = []
    seen = set()
    for u in finger_units:
        if u.unit_id not in seen:
            seen.add(u.unit_id)
            expanded_whole.extend([u.unit_id] * u.nf)
    if [u.unit_id for u in finger_units] == expanded_whole:
        return False, distinct
    return False, [u.unit_id for u in finger_units]


def _const_ast(val: Any) -> ast.AST:
    if isinstance(val, list):
        return ast.List(elts=[_const_ast(x) for x in val], ctx=ast.Load())
    if isinstance(val, tuple):
        return ast.Tuple(elts=[_const_ast(x) for x in val], ctx=ast.Load())
    return ast.Constant(value=val)


def _snap_ast(expr: ast.AST, layout_var: str = "c") -> ast.AST:
    return ast.Call(
        func=ast.Attribute(value=ast.Name(id=layout_var, ctx=ast.Load()), attr="snap", ctx=ast.Load()),
        args=[copy.deepcopy(expr)],
        keywords=[],
    )


def _kw_ast(name: str, val: Any) -> ast.keyword:
    return ast.keyword(arg=name, value=_const_ast(val))


def _filter_fet_kwargs(
    guard: bool,
    rotation: int,
    mirror: bool,
    flip_flag: bool,
    start_net_arg: str | None,
    extra_opts: dict[str, Any],
) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if not guard:
        out.append(("guard", False))
    if rotation:
        out.append(("rotation", int(rotation)))
    if mirror:
        out.append(("mirror", True))
    if start_net_arg is not None:
        out.append(("start_net", start_net_arg))
    elif flip_flag:
        out.append(("flip", True))
    defaults = {"gate_con_pos": "alternating", "interdig": False, "grw": 0.3}
    for opt_k, opt_v in sorted(extra_opts.items()):
        if opt_k in defaults and opt_v == defaults[opt_k]:
            continue
        if opt_k == "bulk" and opt_v == ("guard ring" if guard else "None"):
            continue
        out.append((opt_k, opt_v))
    return out


def _filter_passive_kwargs(
    kind: str,
    guard: bool,
    rotation: int,
    mirror: bool,
    flip_flag: bool,
    extra_opts: dict[str, Any],
) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    if kind == "res" and not guard:
        out.append(("guard", False))
    if rotation:
        out.append(("rotation", int(rotation)))
    if mirror:
        out.append(("mirror", True))
    if flip_flag:
        out.append(("flip", True))
    for opt_k, opt_v in sorted(extra_opts.items()):
        out.append((opt_k, opt_v))
    return out


def _match_all_ops(rec: _API24Recorder, binding: TaskBinding) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Bijectively match every recorded op against TaskBinding units."""
    remaining: list[DeviceUnit] = [binding.units[uid] for uid in binding.unit_order]
    matched_ops: list[dict[str, Any]] = []

    for op in rec.ops:
        kind_op = op["op"]
        if kind_op == "unsupported_pcell":
            return None, f"unsupported_pcell: {op.get('device')}"

        if kind_op == "fet_row":
            matched = _match_fet_row_to_units(op, remaining, binding)
            if matched is None:
                return None, (
                    f"unmatched_fet_row: kind={op['kind']} model={op['model']} "
                    f"w={op['w']} l={op['l']} gates={op['gates']} diffs={op['diffs']} body={op['body']}"
                )
            finger_units, distinct_units = matched
            for u in distinct_units:
                remaining.remove(u)

            _, diffs_default = binding.solve_diffusion_sharing(finger_units, flip=False)
            flip_flag = False
            start_net_arg: str | None = None
            if diffs_default != op["diffs"]:
                _, diffs_flipped = binding.solve_diffusion_sharing(finger_units, flip=True)
                if diffs_flipped == op["diffs"]:
                    flip_flag = True
                else:
                    try:
                        _, diffs_sn = binding.solve_diffusion_sharing(finger_units, start_net=op["diffs"][0])
                        if diffs_sn == op["diffs"]:
                            start_net_arg = op["diffs"][0]
                        else:
                            return None, f"diffs_mismatch: api24={op['diffs']} vs v2_solved={diffs_sn}"
                    except Exception as e:
                        return None, f"diffs_unsolvable: {e}"

            is_single, dev_list = _compact_device_list_expr(finger_units)
            v2_kw = _filter_fet_kwargs(
                op["guard"], op["rotation"], op["mirror"], flip_flag, start_net_arg, op["extra_opts"]
            )
            entry = dict(op)
            entry.update(
                is_single=is_single,
                dev_list=dev_list,
                nf=len(finger_units),
                flip_flag=flip_flag,
                start_net_arg=start_net_arg,
                v2_kwargs=v2_kw,
            )
            matched_ops.append(entry)

        elif kind_op in ("mim", "res"):
            cands = [
                u
                for u in remaining
                if u.kind == op["kind"]
                and u.model == op["model"]
                and abs(round(u.w, 4) - round(op["w"], 4)) <= 1e-4
                and abs(round(u.l, 4) - round(op["l"], 4)) <= 1e-4
                and {op["p_net"], op["n_net"]} == {u.terminals["P"], u.terminals["N"]}
                and (op["kind"] != "res" or op.get("body") is None or op["body"] == u.body)
            ]
            if not cands:
                return None, (
                    f"unmatched_{kind_op}: model={op['model']} w={op['w']} l={op['l']} "
                    f"P={op['p_net']} N={op['n_net']} B={op.get('body')}"
                )
            u = cands[0]
            remaining.remove(u)
            flip_flag = (op["p_net"], op["n_net"]) != (u.terminals["P"], u.terminals["N"])
            v2_kw = _filter_passive_kwargs(
                kind_op, op.get("guard", True), op["rotation"], op["mirror"], flip_flag, op.get("extra_opts", {})
            )
            entry = dict(op)
            entry.update(
                is_single=True,
                dev_list=[u.unit_id],
                nf=1,
                flip_flag=flip_flag,
                start_net_arg=None,
                v2_kwargs=v2_kw,
            )
            matched_ops.append(entry)
        else:
            matched_ops.append(dict(op))

    if remaining:
        return None, f"missing_task_devices: {[u.unit_id for u in remaining]}"
    return matched_ops, None


def _match_fp_op(
    fp: dict[str, Any],
    matched_ops: list[dict[str, Any]],
    binding: TaskBinding,
) -> tuple[bool, list[str], list[tuple[str, Any]]] | None:
    """Match a recorded row_footprint/footprint call to a task device/row + layout kwargs."""
    kind = fp.get("kind")
    if not kind:
        return None
    model = fp.get("model", "")
    w = round(float(fp.get("w", 0.0)), 4)
    l = round(float(fp.get("l", 0.0)), 4)
    nf = int(fp.get("nf", 1))
    guard = bool(fp.get("guard", True))
    rot = int(fp.get("rotation", 0))
    mir = bool(fp.get("mirror", False))
    extra = dict(fp.get("extra_opts", {}))

    def _make_kw(is_fet: bool) -> list[tuple[str, Any]]:
        if is_fet:
            return _filter_fet_kwargs(guard, rot, mir, False, None, extra)
        return _filter_passive_kwargs(kind, guard, rot, mir, False, extra)

    if kind in ("nfet", "pfet"):
        # 1) Exact match against a matched fet_row (same kind, model, w, l, nf, guard, rot, mir, extra)
        for m in matched_ops:
            if m["op"] != "fet_row":
                continue
            if (
                m["kind"] == kind
                and m["model"] == model
                and abs(round(m["w"], 4) - w) <= 1e-4
                and abs(round(m["l"], 4) - l) <= 1e-4
                and m["nf"] == nf
                and m["guard"] == guard
                and m["rotation"] == rot
                and m["mirror"] == mir
                and m["extra_opts"] == extra
            ):
                return m["is_single"], list(m["dev_list"]), _make_kw(True)
        # 2) Relaxed match against a matched fet_row (same kind, model, w, l, nf)
        for m in matched_ops:
            if m["op"] != "fet_row":
                continue
            if (
                m["kind"] == kind
                and m["model"] == model
                and abs(round(m["w"], 4) - w) <= 1e-4
                and abs(round(m["l"], 4) - l) <= 1e-4
                and m["nf"] == nf
            ):
                return m["is_single"], list(m["dev_list"]), _make_kw(True)
        # 3) Match any single task unit with exact (kind, model, w, l, nf)
        for uid in binding.unit_order:
            u = binding.units[uid]
            if (
                u.kind == kind
                and u.model == model
                and abs(round(u.w, 4) - w) <= 1e-4
                and abs(round(u.l, 4) - l) <= 1e-4
                and u.nf == nf
            ):
                return True, [u.unit_id], _make_kw(True)
        # 4) Fallback ignoring model subtype when API24 row_footprint omitted type= (e.g. hvt)
        for m in matched_ops:
            if m["op"] != "fet_row":
                continue
            if (
                m["kind"] == kind
                and abs(round(m["w"], 4) - w) <= 1e-4
                and abs(round(m["l"], 4) - l) <= 1e-4
                and m["nf"] == nf
            ):
                return m["is_single"], list(m["dev_list"]), _make_kw(True)
        return None

    # Passive (mim / res)
    for m in matched_ops:
        if m["op"] == kind and abs(round(m["w"], 4) - w) <= 1e-4 and abs(round(m["l"], 4) - l) <= 1e-4:
            if kind == "res" and m["model"] != model:
                continue
            return True, list(m["dev_list"]), _make_kw(False)
    for uid in binding.unit_order:
        u = binding.units[uid]
        if u.kind == kind and abs(round(u.w, 4) - w) <= 1e-4 and abs(round(u.l, 4) - l) <= 1e-4:
            return True, [u.unit_id], _make_kw(False)
    return None


def _extract_xy_from_call(call: ast.Call, method: str) -> tuple[ast.AST, ast.AST] | None:
    """Extract original (x_expr, y_expr) AST nodes from an API24 placement Call."""
    kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    if method == "row":
        # row(kind, gates, diffs, body, x, y, ...)
        x_expr = call.args[4] if len(call.args) > 4 else kw_map.get("x")
        y_expr = call.args[5] if len(call.args) > 5 else kw_map.get("y")
    elif method == "pcell":
        # pcell(device, params, x=0, y=0, ...)
        x_expr = call.args[2] if len(call.args) > 2 else kw_map.get("x", ast.Constant(value=0))
        y_expr = call.args[3] if len(call.args) > 3 else kw_map.get("y", ast.Constant(value=0))
    elif method == "cap":
        # cap(p, n, x, y, size=2)
        x_expr = call.args[2] if len(call.args) > 2 else kw_map.get("x")
        y_expr = call.args[3] if len(call.args) > 3 else kw_map.get("y")
    elif method == "res":
        # res(p, n, body, x, y, ...)
        x_expr = call.args[3] if len(call.args) > 3 else kw_map.get("x")
        y_expr = call.args[4] if len(call.args) > 4 else kw_map.get("y")
    else:
        return None
    if x_expr is None or y_expr is None:
        return None
    return x_expr, y_expr


def _prune_dead_code(tree: ast.Module) -> ast.Module:
    """Remove unused pure assignments and unused helper defs inside build(c)."""
    build_fn = next(
        (s for s in tree.body if isinstance(s, ast.FunctionDef) and s.name == "build"),
        None,
    )
    if build_fn is None:
        return tree

    def _is_pure_rhs(node: ast.AST) -> bool:
        if isinstance(node, (ast.Constant, ast.Name)):
            return True
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return all(_is_pure_rhs(e) for e in node.elts)
        if isinstance(node, ast.Dict):
            return all((k_ is None or _is_pure_rhs(k_)) and _is_pure_rhs(v_) for k_, v_ in zip(node.keys, node.values))
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            return True
        if isinstance(node, (ast.BinOp, ast.UnaryOp)):
            return all(_is_pure_rhs(ch) for ch in ast.iter_child_nodes(node) if isinstance(ch, ast.expr))
        if isinstance(node, (ast.ListComp, ast.DictComp, ast.SetComp)):
            # Pure only if no Call inside
            return not any(isinstance(sub, ast.Call) for sub in ast.walk(node))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("dict", "list", "tuple", "set", "range"):
            return all(_is_pure_rhs(a) for a in node.args) and all(_is_pure_rhs(kw.value) for kw in node.keywords)
        return False

    changed = True
    while changed:
        changed = False
        # Collect all loaded names in build_fn
        load_counts: collections.Counter[str] = collections.Counter()
        for n in ast.walk(build_fn):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                load_counts[n.id] += 1

        new_body: list[ast.stmt] = []
        for stmt in build_fn.body:
            if isinstance(stmt, ast.FunctionDef) and load_counts[stmt.name] == 0:
                changed = True
                continue
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                tgt = stmt.targets[0]
                if isinstance(tgt, ast.Name) and load_counts[tgt.id] == 0 and _is_pure_rhs(stmt.value):
                    changed = True
                    continue
                if isinstance(tgt, ast.Tuple) and all(isinstance(e, ast.Name) for e in tgt.elts):
                    if all(load_counts[e.id] == 0 for e in tgt.elts) and _is_pure_rhs(stmt.value):
                        changed = True
                        continue
            # Also drop pure dead `nets.update(...)` if `nets` is never loaded anywhere else!
            if (
                isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Call)
                and isinstance(stmt.value.func, ast.Attribute)
                and stmt.value.func.attr == "update"
                and isinstance(stmt.value.func.value, ast.Name)
            ):
                var = stmt.value.func.value.id
                if load_counts[var] == 1:
                    changed = True
                    continue
            new_body.append(stmt)
        if new_body:
            build_fn.body = new_body
    ast.fix_missing_locations(tree)
    return tree


def _try_ast_rewrite(
    orig_tree: ast.Module,
    rec: _API24Recorder,
    matched_ops: list[dict[str, Any]],
    binding: TaskBinding,
) -> str | None:
    """Tier 1: Directly rewrite API24 AST into idiomatic structure-preserving API v2."""
    # Find layout parameter name of build(c)
    build_fn = next((s for s in orig_tree.body if isinstance(s, ast.FunctionDef) and s.name == "build"), None)
    if build_fn is None or not build_fn.args.args:
        return None
    layout_var = build_fn.args.args[0].arg

    # Build a mapping from DFS call_id -> AST node on a fresh deep copy
    tree = copy.deepcopy(orig_tree)
    calls_list: list[ast.Call] = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    cid_by_node_id = {id(n): cid for cid, n in enumerate(calls_list)}

    # Group placement ops by innermost call_id
    place_by_cid: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    extpin_by_cid: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    rail_by_cid: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    guard_by_cid: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    fp_by_cid: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    flp_by_cid: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)

    for op in matched_ops:
        stack = op.get("call_stack", ())
        if not stack:
            return None
        cid = stack[-1]
        if op["op"] in ("fet_row", "mim", "res"):
            place_by_cid[cid].append(op)
        elif op["op"] == "external_pin":
            extpin_by_cid[cid].append(op)
        elif op["op"] == "floorplan_rail":
            rail_by_cid[cid].append(op)
        elif op["op"] == "shared_guard":
            guard_by_cid[cid].append(op)

    for fp in rec.fp_ops:
        stack = fp.get("call_stack", ())
        if not stack:
            return None
        fp_by_cid[stack[-1]].append(fp)

    for flp in rec.floorplan_ops:
        stack = flp.get("call_stack", ())
        if stack:
            flp_by_cid[stack[-1]].append(flp)

    # Check if every placement call site executed exactly once.
    # If a placement call site executed >1 times inside a helper function `def helper(...)`,
    # check if its parent call site in call_stack executed once!
    replacements: dict[int, ast.AST] = {}

    # Detect local helper function definitions inside build(c)
    local_helpers = {
        s.name: s for s in build_fn.body if isinstance(s, ast.FunctionDef)
    }

    # Handle placement call sites
    for cid, ops_here in place_by_cid.items():
        if len(ops_here) == 1:
            op = ops_here[0]
            call_node = calls_list[cid]
            xy = _extract_xy_from_call(call_node, op["source_method"])
            if xy is None:
                return None
            x_expr, y_expr = xy
            if _is_off_grid(op["raw_x"]):
                x_expr = _snap_ast(x_expr, layout_var)
            if _is_off_grid(op["raw_y"]):
                y_expr = _snap_ast(y_expr, layout_var)
            method_name = "place" if op["is_single"] else "row"
            dev_arg = _const_ast(op["dev_list"][0] if op["is_single"] else op["dev_list"])
            keywords = [_kw_ast(k_, v_) for k_, v_ in op["v2_kwargs"]]
            replacements[cid] = ast.Call(
                func=ast.Attribute(value=ast.Name(id=layout_var, ctx=ast.Load()), attr=method_name, ctx=ast.Load()),
                args=[dev_arg, copy.deepcopy(x_expr), copy.deepcopy(y_expr)],
                keywords=keywords,
            )
        else:
            # Multi-invocation placement site: check if it's inside a simple helper function
            # where each outer call site in build(c) executed exactly once!
            outer_cids = [op["call_stack"][-2] if len(op["call_stack"]) >= 2 else None for op in ops_here]
            if any(oc is None for oc in outer_cids) or len(set(outer_cids)) != len(ops_here):
                return None
            # Check whether helper simply returns the placed handle (possibly shifted by -f[0], -f[1] i.e. anchor='ll')
            outer_call_0 = calls_list[outer_cids[0]]
            if not isinstance(outer_call_0.func, ast.Name) or outer_call_0.func.id not in local_helpers:
                return None
            helper_fn = local_helpers[outer_call_0.func.id]
            # Verify all outer calls call the same helper and helper returns a single call to c.row / c.pcell
            if not all(
                isinstance(calls_list[oc].func, ast.Name) and calls_list[oc].func.id == helper_fn.name
                for oc in outer_cids
            ):
                return None
            # Check if helper takes (..., x, y, ...) and returns ONLY the placed handle (not a tuple)
            ret_stmts = [n for n in ast.walk(helper_fn) if isinstance(n, ast.Return)]
            if len(ret_stmts) != 1 or not isinstance(ret_stmts[0].value, ast.Call):
                return None
            ret_call_cid = cid_by_node_id.get(id(ret_stmts[0].value))
            if ret_call_cid != cid:
                return None
            # Map parameter names of helper_fn to see which outer arg gives x, y (or llx, lly)
            param_names = [a.arg for a in helper_fn.args.args]
            inner_xy = _extract_xy_from_call(calls_list[cid], ops_here[0]["source_method"])
            if inner_xy is None:
                return None
            ix, iy = inner_xy
            # Pattern A: direct x, y params -> anchor='origin'
            # Pattern B: llx - f[0], lly - f[1] -> anchor='ll'
            def _extract_param_and_anchor(expr: ast.AST) -> tuple[str | None, bool]:
                if isinstance(expr, ast.Name) and expr.id in param_names:
                    return expr.id, False
                if (
                    isinstance(expr, ast.BinOp)
                    and isinstance(expr.op, ast.Sub)
                    and isinstance(expr.left, ast.Name)
                    and expr.left.id in param_names
                    and isinstance(expr.right, ast.Subscript)
                ):
                    return expr.left.id, True
                return None, False

            px_name, x_ll = _extract_param_and_anchor(ix)
            py_name, y_ll = _extract_param_and_anchor(iy)
            if px_name is None or py_name is None or x_ll != y_ll:
                return None
            px_idx = param_names.index(px_name)
            py_idx = param_names.index(py_name)
            use_ll = x_ll

            for oc, op in zip(outer_cids, ops_here):
                ocall = calls_list[oc]
                okw = {kw.arg: kw.value for kw in ocall.keywords if kw.arg is not None}
                ox_expr = ocall.args[px_idx] if len(ocall.args) > px_idx else okw.get(px_name)
                oy_expr = ocall.args[py_idx] if len(ocall.args) > py_idx else okw.get(py_name)
                if ox_expr is None or oy_expr is None:
                    return None
                if use_ll:
                    # With anchor='ll', check whether raw bbox llx/lly is off-grid
                    ox_expr = _snap_ast(ox_expr, layout_var)
                    oy_expr = _snap_ast(oy_expr, layout_var)
                else:
                    if _is_off_grid(op["raw_x"]):
                        ox_expr = _snap_ast(ox_expr, layout_var)
                    if _is_off_grid(op["raw_y"]):
                        oy_expr = _snap_ast(oy_expr, layout_var)
                method_name = "place" if op["is_single"] else "row"
                dev_arg = _const_ast(op["dev_list"][0] if op["is_single"] else op["dev_list"])
                kws = list(op["v2_kwargs"])
                if use_ll:
                    kws.append(("anchor", "ll"))
                replacements[oc] = ast.Call(
                    func=ast.Attribute(value=ast.Name(id=layout_var, ctx=ast.Load()), attr=method_name, ctx=ast.Load()),
                    args=[dev_arg, copy.deepcopy(ox_expr), copy.deepcopy(oy_expr)],
                    keywords=[_kw_ast(k_, v_) for k_, v_ in kws],
                )

    # Handle row_footprint / footprint call sites
    for cid, fps_here in fp_by_cid.items():
        # Skip fp calls inside a helper that has already been inlined at its outer calls
        if all(len(fp["call_stack"]) >= 2 and fp["call_stack"][-2] in replacements for fp in fps_here):
            continue
        matched_fps = [_match_fp_op(fp, matched_ops, binding) for fp in fps_here]
        if any(m is None for m in matched_fps):
            return None
        unique_targets = {
            (m[0], tuple(m[1]), tuple((k_, repr(v_)) for k_, v_ in m[2]))
            for m in matched_fps
            if m is not None
        }
        if len(unique_targets) == 1:
            is_single, dev_list, kw_list = matched_fps[0]
            method_name = "footprint" if is_single else "row_footprint"
            dev_arg = _const_ast(dev_list[0] if is_single else dev_list)
            replacements[cid] = ast.Call(
                func=ast.Attribute(value=ast.Name(id=layout_var, ctx=ast.Load()), attr=method_name, ctx=ast.Load()),
                args=[dev_arg],
                keywords=[_kw_ast(k_, v_) for k_, v_ in kw_list],
            )
        else:
            # Multi-invocation fp call inside a list comprehension or helper
            # Check if parent is a ListComp (`[c.row_footprint(...) for ... in ...]`)!
            parent_listcomp = None
            for node in ast.walk(tree):
                if isinstance(node, ast.ListComp) and node.elt is calls_list[cid]:
                    parent_listcomp = node
                    break
            if parent_listcomp is not None:
                # Replace the entire ListComp with an explicit list of v2 footprint calls!
                elts = []
                for m in matched_fps:
                    is_single, dev_list, kw_list = m
                    method_name = "footprint" if is_single else "row_footprint"
                    dev_arg = _const_ast(dev_list[0] if is_single else dev_list)
                    elts.append(
                        ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id=layout_var, ctx=ast.Load()), attr=method_name, ctx=ast.Load()
                            ),
                            args=[dev_arg],
                            keywords=[_kw_ast(k_, v_) for k_, v_ in kw_list],
                        )
                    )
                replacements[id(parent_listcomp)] = ast.List(elts=elts, ctx=ast.Load())
            else:
                # Check if each outer call site in a helper executed once (e.g. `def fp(...): return c.row_footprint(...)` or `wd(...)`/`ht(...)`)
                outer_cids = [fp["call_stack"][-2] if len(fp["call_stack"]) >= 2 else None for fp in fps_here]
                if any(oc is None for oc in outer_cids) or len(set(outer_cids)) != len(fps_here):
                    return None
                oc0 = calls_list[outer_cids[0]]
                if not isinstance(oc0.func, ast.Name) or oc0.func.id not in local_helpers:
                    return None
                hfn = local_helpers[oc0.func.id]
                ret_stmts = [n for n in ast.walk(hfn) if isinstance(n, ast.Return)]
                if len(ret_stmts) != 1:
                    return None
                rval = ret_stmts[0].value
                if cid_by_node_id.get(id(rval)) == cid:
                    for oc, m in zip(outer_cids, matched_fps):
                        is_single, dev_list, kw_list = m
                        method_name = "footprint" if is_single else "row_footprint"
                        dev_arg = _const_ast(dev_list[0] if is_single else dev_list)
                        replacements[oc] = ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id=layout_var, ctx=ast.Load()), attr=method_name, ctx=ast.Load()
                            ),
                            args=[dev_arg],
                            keywords=[_kw_ast(k_, v_) for k_, v_ in kw_list],
                        )
                else:
                    return None

    # Snap off-grid expressions in external_pin, floorplan_rail, shared_guard, floorplan
    for cid, ops_here in extpin_by_cid.items():
        node = calls_list[cid]
        need_snap_x = any(_is_off_grid(o["raw_x"]) for o in ops_here)
        need_snap_y = any(_is_off_grid(o["raw_y"]) for o in ops_here)
        if need_snap_x or need_snap_y:
            new_call = copy.deepcopy(node)
            if need_snap_x:
                if len(new_call.args) > 1:
                    new_call.args[1] = _snap_ast(new_call.args[1], layout_var)
                else:
                    for kw in new_call.keywords:
                        if kw.arg == "x":
                            kw.value = _snap_ast(kw.value, layout_var)
            if need_snap_y:
                if len(new_call.args) > 2:
                    new_call.args[2] = _snap_ast(new_call.args[2], layout_var)
                else:
                    for kw in new_call.keywords:
                        if kw.arg == "y":
                            kw.value = _snap_ast(kw.value, layout_var)
            replacements[cid] = new_call

    for cid, ops_here in rail_by_cid.items():
        node = calls_list[cid]
        needs = [any(_is_off_grid(o["raw_vals"][i]) for o in ops_here) for i in range(5)]
        if any(needs):
            new_call = copy.deepcopy(node)
            names = ("x0", "y0", "x1", "y1", "width")
            for idx, (nm, flag) in enumerate(zip(names, needs)):
                if not flag:
                    continue
                arg_pos = idx + 1
                if len(new_call.args) > arg_pos:
                    new_call.args[arg_pos] = _snap_ast(new_call.args[arg_pos], layout_var)
                else:
                    for kw in new_call.keywords:
                        if kw.arg == nm:
                            kw.value = _snap_ast(kw.value, layout_var)
            replacements[cid] = new_call

    for cid, ops_here in guard_by_cid.items():
        node = calls_list[cid]
        if any(any(_is_off_grid(v) for v in o["raw_bounds"]) for o in ops_here):
            new_call = copy.deepcopy(node)
            if len(new_call.args) > 2 and isinstance(new_call.args[2], (ast.Tuple, ast.List)):
                new_call.args[2] = ast.Tuple(
                    elts=[_snap_ast(e, layout_var) for e in new_call.args[2].elts],
                    ctx=ast.Load(),
                )
                replacements[cid] = new_call

    for cid, ops_here in flp_by_cid.items():
        node = calls_list[cid]
        if any(_is_off_grid(o["raw_gap"]) for o in ops_here):
            new_call = copy.deepcopy(node)
            if len(new_call.args) > 2:
                new_call.args[2] = _snap_ast(new_call.args[2], layout_var)
            else:
                for kw in new_call.keywords:
                    if kw.arg == "gap":
                        kw.value = _snap_ast(kw.value, layout_var)
            replacements[cid] = new_call

    class _Rewriter(ast.NodeTransformer):
        def visit_ListComp(self, node: ast.ListComp) -> ast.AST:
            if id(node) in replacements:
                return replacements[id(node)]
            return self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> ast.AST:
            cid = cid_by_node_id.get(id(node))
            if cid is not None and cid in replacements:
                return replacements[cid]
            return self.generic_visit(node)

    tree = _Rewriter().visit(tree)
    tree = _prune_dead_code(tree)
    ast.fix_missing_locations(tree)
    return ast.unparse(tree) + "\n"


def _fmt_kwargs(kw_list: list[tuple[str, Any]]) -> str:
    if not kw_list:
        return ""
    return ", " + ", ".join(f"{k_}={v_!r}" for k_, v_ in kw_list)


def _find_relative_coord_expr(
    coord: float,
    axis: int,
    placed_vars: list[tuple[str, tuple[float, float, float, float]]],
    fp_bbox: tuple[float, float, float, float] | None = None,
) -> str | None:
    """Express `coord` relative to an earlier handle's bbox when clean and exact."""
    # axis=0 -> x (compare against prev.bbox[2] + gap, or prev.bbox[0])
    # axis=1 -> y (compare against prev.bbox[3] + gap, or prev.bbox[1])
    lo_idx = 0 if axis == 0 else 1
    hi_idx = 2 if axis == 0 else 3
    if not placed_vars:
        return None
    # Check exact alignment with earlier handle's lo edge (e.g. same x0 or y0)
    for vname, bb in reversed(placed_vars):
        if fp_bbox is not None and abs(coord - (bb[lo_idx] - fp_bbox[lo_idx])) < 1e-6:
            return None  # wait for direct check below
        if abs(coord - bb[lo_idx]) < 1e-6 and abs(coord) > 1e-6:
            return f"c.snap({vname}.bbox[{lo_idx}])" if _is_off_grid(bb[lo_idx]) else f"{vname}.bbox[{lo_idx}]"
    # Check positive gap from earlier handle's hi edge (most recent first)
    best: tuple[float, str] | None = None
    for vname, bb in reversed(placed_vars):
        gap = round(coord - bb[hi_idx], 6)
        if 0.0 <= gap <= 40.0:
            # Prefer clean gaps (multiples of 0.05 um) and smaller gaps
            is_clean = abs(gap - round(gap / 0.05) * 0.05) < 1e-6
            score = gap + (0.0 if is_clean else 5.0)
            expr = f"c.snap({vname}.bbox[{hi_idx}] + {_fmt_num(gap)})" if gap > 0 else f"c.snap({vname}.bbox[{hi_idx}])"
            if best is None or score < best[0]:
                best = (score, expr)
    return best[1] if best is not None else None


def _emit_trace(
    rec: _API24Recorder,
    matched_ops: list[dict[str, Any]],
    binding: TaskBinding,
    *,
    relative: bool,
) -> str:
    """Tier 2 (`relative=True`) or Tier 3 (`relative=False`) trace-based v2 emitter."""
    rec_id_to_var: dict[int, str] = {}
    referenced_ids: set[int] = set()
    for op in matched_ops:
        if op["op"] == "shared_guard" and op.get("bounds_handles"):
            referenced_ids.update(op["bounds_handles"])

    # In relative mode, check if floorplan() results were used to position placements
    flp_lookup: dict[tuple[float, float], tuple[str, int]] = {}
    lines = ["def build(c):"]

    if relative and rec.floorplan_ops:
        for flp_i, flp in enumerate(rec.floorplan_ops):
            # Try to map each floorplan item bbox to a matched fp_op
            fp_exprs: list[str] = []
            ok_flp = True
            for item_bb in flp["items"]:
                found_fp = None
                for fp in rec.fp_ops:
                    if all(abs(a - b) < 1e-5 for a, b in zip(fp["bbox"], item_bb)):
                        m = _match_fp_op(fp, matched_ops, binding)
                        if m is not None:
                            found_fp = m
                            break
                if found_fp is None:
                    ok_flp = False
                    break
                is_s, dlist, kwl = found_fp
                kw_s = _fmt_kwargs(kwl)
                if is_s:
                    fp_exprs.append(f"c.footprint({dlist[0]!r}{kw_s})")
                else:
                    fp_exprs.append(f"c.row_footprint({dlist!r}{kw_s})")
            if ok_flp and fp_exprs:
                fp_var = f"fps{flp_i}" if flp_i else "fps"
                pt_var = f"pts{flp_i}" if flp_i else "pts"
                lines.append(f"    {fp_var} = [{', '.join(fp_exprs)}]")
                lines.append(
                    f"    {pt_var} = c.floorplan({fp_var}, columns={flp['columns']}, gap={_fmt_num(flp['gap'])})"
                )
                for idx, pt in enumerate(flp["result"]):
                    flp_lookup.setdefault((round(pt[0], 6), round(pt[1], 6)), (pt_var, idx))

    placed_vars: list[tuple[str, tuple[float, float, float, float]]] = []
    var_idx = 0
    pb_emitted = False

    for op in matched_ops:
        kind_op = op["op"]
        if kind_op in ("fet_row", "mim", "res"):
            kw_str = _fmt_kwargs(op["v2_kwargs"])
            pt_key = (round(op["x"], 6), round(op["y"], 6))
            if relative and pt_key in flp_lookup:
                pt_var, idx = flp_lookup[pt_key]
                x_s = f"{pt_var}[{idx}][0]"
                y_s = f"{pt_var}[{idx}][1]"
            elif relative and placed_vars:
                rx = _find_relative_coord_expr(op["x"], 0, placed_vars)
                ry = _find_relative_coord_expr(op["y"], 1, placed_vars)
                x_s = rx if rx is not None else _fmt_num(op["x"])
                y_s = ry if ry is not None else _fmt_num(op["y"])
            else:
                x_s, y_s = _fmt_num(op["x"]), _fmt_num(op["y"])

            if op["is_single"]:
                call_str = f"c.place({op['dev_list'][0]!r}, {x_s}, {y_s}{kw_str})"
            else:
                call_str = f"c.row({op['dev_list']!r}, {x_s}, {y_s}{kw_str})"

            need_var = relative or (op["rec_id"] in referenced_ids)
            if need_var:
                prefix = "r" if kind_op == "fet_row" else "d"
                vname = f"{prefix}{var_idx}"
                var_idx += 1
                rec_id_to_var[op["rec_id"]] = vname
                lines.append(f"    {vname} = {call_str}")
                placed_vars.append((vname, op["bbox"]))
            else:
                lines.append(f"    {call_str}")

        elif kind_op == "shared_guard":
            h_ids = op.get("bounds_handles")
            if h_ids and all(rid in rec_id_to_var for rid in h_ids):
                bounds_expr = f"c.bounds([{', '.join(rec_id_to_var[rid] for rid in h_ids)}])"
            else:
                b = op["bounds"]
                bounds_expr = f"({_fmt_num(b[0])}, {_fmt_num(b[1])}, {_fmt_num(b[2])}, {_fmt_num(b[3])})"
            extra = []
            if abs(op["margin"] - 0.5) > 1e-6:
                extra.append(f"margin={_fmt_num(op['margin'])}")
            if abs(op["grw"] - 0.3) > 1e-6:
                extra.append(f"grw={_fmt_num(op['grw'])}")
            extra_str = (", " + ", ".join(extra)) if extra else ""
            call_str = f"c.shared_guard({op['kind']!r}, {op['body']!r}, {bounds_expr}{extra_str})"
            if relative or op["rec_id"] in referenced_ids:
                vname = f"g{var_idx}"
                var_idx += 1
                rec_id_to_var[op["rec_id"]] = vname
                lines.append(f"    {vname} = {call_str}")
                placed_vars.append((vname, op["bbox"]))
            else:
                lines.append(f"    {call_str}")

        elif kind_op == "floorplan_rail":
            lines.append(
                f"    c.floorplan_rail({op['net']!r}, {_fmt_num(op['x0'])}, {_fmt_num(op['y0'])}, "
                f"{_fmt_num(op['x1'])}, {_fmt_num(op['y1'])}, width={_fmt_num(op['width'])}, layer={op['layer']})"
            )

        elif kind_op == "external_pin":
            layer_str = f", layer={op['layer']}" if op["layer"] != 3 else ""
            lines.append(
                f"    c.external_pin({op['net']!r}, {_fmt_num(op['x'])}, {_fmt_num(op['y'])}{layer_str})"
            )

        elif kind_op == "route":
            wp_str = f", waypoints={op['waypoints']!r}" if op.get("waypoints") else ""
            m_str = f", margin={_fmt_num(op['margin'])}" if abs(op["margin"] - 2.8) > 1e-6 else ""
            lines.append(f"    c.route({op['net']!r}{wp_str}{m_str})")

    return "\n".join(lines) + "\n"


def _verify_v2_candidate(
    v2_code: str,
    task: dict[str, Any],
    backend: Sky130Backend,
    ref_mask_hash: str,
    ref_ports: list[tuple[str, float, float, int]],
    level: str,
) -> tuple[bool, str | None]:
    try:
        static_check_v2(v2_code, level=level)
        lay = LayoutV2(task, backend=backend)
        ns: dict[str, Any] = {}
        exec(compile(v2_code, "<v2_converted>", "exec"), ns)
        ns["build"](lay)
        lay.validate_complete()
        got_ports = [
            (p.net, round(p.x, 6), round(p.y, 6), int(p.layer))
            for p in lay.ports
            if not (p.terminal or "").startswith("B_")
        ]
        if got_ports != ref_ports:
            return False, f"port_mismatch (got {len(got_ports)} vs ref {len(ref_ports)})"
        got_hash = _layout_mask_hash(lay.ly, lay.top)
        if got_hash != ref_mask_hash:
            return False, "pre_route_mask_hash_mismatch"
        return True, None
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def convert_api24_to_v2(
    program: str,
    task: dict[str, Any],
    *,
    backend: Sky130Backend | None = None,
    verify_v2: bool = True,
    level: str = "L1",
    preserve_structure: bool = True,
    timeout_s: float | None = DEFAULT_CONVERTER_TIMEOUT_S,
) -> ConversionResult:
    """Convert an admitted API24 layout program + task JSON into a structure-preserving API v2 program.

    NOTE (R3): Executes `program` on the host (bounded by `timeout_s`); offline migration tool
    for already-admitted, hash-pinned corpora ONLY — never call on any checker/CLI/untrusted path.
    """
    backend = backend if backend is not None else Sky130Backend()
    binding = TaskBinding(task)
    try:
        orig_has_rel, orig_rel_feats = has_relative_placement(program)
    except Exception as e:
        return ConversionResult(ok=False, reason=f"api24_parse_error: {type(e).__name__}: {e}")

    t_start = time.monotonic()
    try:
        with _converter_timeout(timeout_s):
            rec, orig_tree, _ = _exec_api24_recorder(program, backend)
    except _ConversionTimeoutError as e:
        return ConversionResult(ok=False, reason=f"converter_timeout: {e}")
    except Exception as e:
        return ConversionResult(ok=False, reason=f"api24_exec_error: {type(e).__name__}: {e}")

    matched_ops, err = _match_all_ops(rec, binding)
    if matched_ops is None:
        return ConversionResult(ok=False, reason=err)

    ref_mask_hash = _layout_mask_hash(rec._ly, rec._top)
    ref_ports = [(p.net, round(p.x, 6), round(p.y, 6), int(p.layer)) for p in rec._ports]

    candidates: list[tuple[str, str]] = []
    if preserve_structure:
        ast_code = _try_ast_rewrite(orig_tree, rec, matched_ops, binding)
        if ast_code is not None:
            candidates.append(("ast_structured", ast_code))
        if orig_has_rel:
            candidates.append(("trace_relative", _emit_trace(rec, matched_ops, binding, relative=True)))
    candidates.append(("trace_flat", _emit_trace(rec, matched_ops, binding, relative=False)))

    last_err = None
    for mode, v2_code in candidates:
        if verify_v2:
            rem_timeout = None if timeout_s is None else max(0.5, float(timeout_s) - (time.monotonic() - t_start))
            try:
                with _converter_timeout(rem_timeout):
                    ok, verr = _verify_v2_candidate(v2_code, task, backend, ref_mask_hash, ref_ports, level)
            except _ConversionTimeoutError as e:
                return ConversionResult(ok=False, reason=f"converter_timeout: {e}")
            if not ok:
                last_err = f"{mode}: {verr}"
                continue
        conv_has_rel, conv_rel_feats = has_relative_placement(v2_code)
        return ConversionResult(
            ok=True,
            v2_program=v2_code,
            stats={
                "conversion_mode": mode,
                "original_has_relative": orig_has_rel,
                "original_relative_features": orig_rel_feats,
                "converted_has_relative": conv_has_rel,
                "converted_relative_features": conv_rel_feats,
                "relative_preserved": bool(orig_has_rel and conv_has_rel),
                "converted_ops": len(matched_ops),
                "api24_chars": len(program),
                "v2_chars": len(v2_code),
                "api24_lines": len(program.splitlines()),
                "v2_lines": len(v2_code.splitlines()),
            },
        )

    return ConversionResult(
        ok=False,
        v2_program=candidates[-1][1] if candidates else None,
        reason=f"v2_verify_failed: {last_err}",
    )
