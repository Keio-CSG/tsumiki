"""Isolated TSUMIKI API v1.0 runner entry that emits output.gds + layout_meta.json.

Works in BOTH:
  - Fail-closed bwrap + seccomp mode (mounted at /api, /input, /work)
  - Container/Docker subprocess mode (paths passed via TSUMIKI_GUI_* env vars)
"""
import builtins
import json
import os
import shutil
import sys
import tempfile
import types as _types
from pathlib import Path

_IS_BWRAP = os.environ.get("TSUMIKI_GUI_BWRAP", "1") == "1"
_INPUT_DIR = Path(os.environ.get("TSUMIKI_GUI_INPUT_DIR", "/input"))
_WORK_DIR = Path(os.environ.get("TSUMIKI_GUI_WORK_DIR", "/work"))
_REPO_ROOT = os.environ.get("TSUMIKI_GUI_REPO_ROOT")

if _REPO_ROOT:
    sys.path.insert(0, _REPO_ROOT)
else:
    sys.path.insert(0, "/api")
    if os.path.isdir("/deps"):
        sys.path.insert(0, "/deps")

from loguru import logger

_logger_add = logger.add


def _synchronous_add(*args, **kwargs):
    kwargs["enqueue"] = False
    return _logger_add(*args, **kwargs)


logger.add = _synchronous_add
try:
    if _REPO_ROOT:
        from tsumiki.api.layout_api_v2 import API_VERSION, LayoutV2, Port
        from tsumiki.backends.sky130_backend import Sky130Backend
    else:
        from api.layout_api_v2 import API_VERSION, LayoutV2, Port
        from backends.sky130_backend import Sky130Backend

    _backend = Sky130Backend()
    _backend._ensure_native()
finally:
    logger.add = _logger_add

_port_mod = _types.ModuleType("layout_api_v2")
_port_mod.Port = Port
sys.modules["layout_api_v2"] = _port_mod
sys.modules["layout_api"] = _port_mod

if _IS_BWRAP:
    import ctypes
    import resource

    resource.setrlimit(resource.RLIMIT_NPROC, (1, 1))
    lib = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    ctx = lib.seccomp_init(0x7FFF0000)
    if not ctx:
        raise RuntimeError("seccomp init failed")
    for name in [
        "clone", "clone3", "fork", "vfork", "execve", "execveat",
        "socket", "connect", "ptrace", "mount", "umount2", "unshare", "setns",
        "fsopen", "fsconfig", "fsmount", "fspick", "move_mount", "open_tree", "mount_setattr",
    ]:
        nr = lib.seccomp_syscall_resolve_name(name.encode())
        if nr >= 0 and lib.seccomp_rule_add(ctx, 0x00050001, nr, 0) != 0:
            raise RuntimeError("seccomp rule failed")
    if lib.seccomp_load(ctx) != 0:
        raise RuntimeError("seccomp load failed")
    lib.seccomp_release(ctx)

payload = json.load(open(_INPUT_DIR / "task.json", encoding="utf-8"))
_layout = LayoutV2(payload, backend=_backend)


def _make_public_view(lay, level):
    class _LayoutView:
        __slots__ = ()
        version = API_VERSION

        def place(self, *args, **kwargs):
            return lay.place(*args, **kwargs)

        def row(self, *args, **kwargs):
            return lay.row(*args, **kwargs)

        def footprint(self, *args, **kwargs):
            return lay.footprint(*args, **kwargs)

        def row_footprint(self, *args, **kwargs):
            return lay.row_footprint(*args, **kwargs)

        def bounds(self, *args, **kwargs):
            return lay.bounds(*args, **kwargs)

        def placement_bounds(self, *args, **kwargs):
            return lay.placement_bounds(*args, **kwargs)

        def floorplan(self, *args, **kwargs):
            return lay.floorplan(*args, **kwargs)

        def shared_guard(self, *args, **kwargs):
            return lay.shared_guard(*args, **kwargs)

        def external_pin(self, *args, **kwargs):
            return lay.external_pin(*args, **kwargs)

        def floorplan_rail(self, *args, **kwargs):
            return lay.floorplan_rail(*args, **kwargs)

        def net_rule(self, *args, **kwargs):
            return lay.net_rule(*args, **kwargs)

        def diff_pair(self, *args, **kwargs):
            return lay.diff_pair(*args, **kwargs)

        def shield_net(self, *args, **kwargs):
            return lay.shield_net(*args, **kwargs)

        def power_bus(self, *args, **kwargs):
            return lay.power_bus(*args, **kwargs)

        def power_ring(self, *args, **kwargs):
            return lay.power_ring(*args, **kwargs)

        def align_block(self, *args, **kwargs):
            return lay.align_block(*args, **kwargs)

        def pin_access(self, *args, **kwargs):
            return lay.pin_access(*args, **kwargs)

        def get(self, *args, **kwargs):
            return lay.get(*args, **kwargs)

        def snap(self, *args, **kwargs):
            return lay.snap(*args, **kwargs)

        def pcell(self, *args, **kwargs):
            return lay.pcell(*args, **kwargs)

        def cap(self, *args, **kwargs):
            return lay.cap(*args, **kwargs)

        def res(self, *args, **kwargs):
            return lay.res(*args, **kwargs)

    if level != "L1":
        def _route(self, *args, **kwargs):
            return lay.route(*args, **kwargs)

        _LayoutView.route = _route
    return _LayoutView()


_view = _make_public_view(_layout, payload["api_level"])
ns = {"__name__": "__layout_program__"}
if payload.get("restricted_api", True):
    safe_names = [
        "abs", "all", "any", "bool", "dict", "divmod", "enumerate", "filter", "float",
        "frozenset", "int", "isinstance", "len", "list", "map", "max", "min", "next",
        "pow", "range", "reversed", "round", "set", "slice", "sorted", "str",
        "sum", "tuple", "zip", "Exception", "ValueError", "RuntimeError", "AssertionError",
    ]
    safe = {name: getattr(builtins, name) for name in safe_names}
    _MAX_USER_STDOUT = 2000
    _stdout_state = [0, False]

    def _bounded_print(*args, **kwargs):
        if _stdout_state[1]:
            return
        sep = " " if kwargs.get("sep") is None else str(kwargs.get("sep"))
        end = "\n" if kwargs.get("end") is None else str(kwargs.get("end"))
        text = sep.join(str(a) for a in args) + end
        rem = _MAX_USER_STDOUT - _stdout_state[0]
        if len(text) <= rem:
            sys.stdout.write(text)
            _stdout_state[0] += len(text)
        else:
            if rem > 0:
                sys.stdout.write(text[:rem].rstrip("\n") + "\n")
            sys.stdout.write("[stdout truncated]\n")
            _stdout_state[0] = _MAX_USER_STDOUT
            _stdout_state[1] = True
        sys.stdout.flush()

    safe["print"] = _bounded_print

    def restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level or not (name == "math" or (name in ("layout_api", "layout_api_v2") and tuple(fromlist) == ("Port",))):
            raise ImportError("Only math and layout_api_v2.Port are exposed")
        return builtins.__import__(name, globals, locals, fromlist, level)

    safe["__import__"] = restricted_import
    ns["__builtins__"] = safe

prog_file = _INPUT_DIR / "program.py"
exec(compile(prog_file.read_text(encoding="utf-8"), str(prog_file), "exec"), ns)
if "build" not in ns:
    raise ValueError("Define build(c)")
try:
    ns["build"](_view)
finally:
    sys.stdout.flush()

LayoutV2.validate_complete(_layout)
_layout._external_pin_rules = payload.get("external_pins", {})
if payload["api_level"] == "L1":
    LayoutV2.route_all(_layout, order=payload.get("route_order"))
else:
    LayoutV2.finish(_layout)
LayoutV2.label_ports(_layout, payload["ports"])


def _port_dict(name, port):
    return {
        "name": name,
        "net": port.net,
        "x": round(float(port.x), 4),
        "y": round(float(port.y), 4),
        "layer": int(port.layer),
    }


placed_items = []
seen_handles = set()
for uid in _layout._binding.unit_order:
    h = _layout._placed_handles.get(uid)
    if h is None or id(h) in seen_handles:
        continue
    seen_handles.add(id(h))
    is_row = hasattr(h, "devices")
    units = list(h.devices) if is_row else [h.device_id]
    terms = [_port_dict(k, v) for k, v in h.terminals.items()]
    placed_items.append({
        "id": units[0] if len(units) == 1 else "+".join(units),
        "is_row": is_row,
        "units": units,
        "finger_devices": list(h.finger_devices) if is_row else [h.device_id],
        "kind": h.kind,
        "bbox": [round(float(v), 4) for v in h.bbox],
        "rotation": int(getattr(h, "rotation", 0)),
        "mirror": bool(getattr(h, "mirror", False)),
        "flip": bool(getattr(h, "flip", False)),
        "body_net": h.body.net if getattr(h, "body", None) else None,
        "terminals": terms,
    })

guards = [
    {
        "bbox": [round(float(v), 4) for v in g.bbox],
        "body": g.body.net if g.body else None,
    }
    for g in _layout._guards
]
ext_pins = [
    {"net": net, "x": round(float(p.x), 4), "y": round(float(p.y), 4), "layer": int(p.layer)}
    for net, p in _layout._external_pins.items()
]
routed_segs = {
    net: [[int(s[0]), round(float(s[1]), 4), round(float(s[2]), 4), round(float(s[3]), 4), round(float(s[4]), 4)] for s in segs]
    for net, segs in _layout._routed_segments.items()
}
meta = {
    "api_version": API_VERSION,
    "placed": placed_items,
    "guards": guards,
    "external_pins": ext_pins,
    "routed_segments": routed_segs,
    "bbox_um": [round(float(v), 4) for v in _layout._layout_bbox_um()],
}

with tempfile.TemporaryDirectory(prefix="gds-") as stage:
    gds_path = os.path.join(stage, "output.gds")
    LayoutV2.save(_layout, gds_path)
    shutil.copyfile(gds_path, str(_WORK_DIR / "output.gds"))
    meta_path = os.path.join(stage, "layout_meta.json")
    with open(meta_path, "w", encoding="utf-8") as mf:
        json.dump(meta, mf)
    shutil.copyfile(meta_path, str(_WORK_DIR / "layout_meta.json"))
