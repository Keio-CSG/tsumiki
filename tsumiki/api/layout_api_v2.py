"""TSUMIKI Layout API v1.0 (typed binding).

Core design:
- Task-bound device IDs, terminal names, and net IDs come from the task netlist;
  models never re-type PDK model strings, per-finger W/L, or per-diffusion net
  lists, yet still own all placement, grouping, ordering, orientation, dummy,
  guard-ring, floorplan, pin/rail, and L2 routing decisions (M8 preserved).
- Construction-time validation catches unknown devices, duplicate placements,
  incompatible rows, finger-count mismatches, unmerged nf/m violations,
  impossible diffusion sharing, wrong terminals/nets, off-grid coordinates, and
  missing devices with actionable fix hints.
- Pin-access query c.pin_access(...) and detailed RoutingError diagnostics name
  the net, pins, blocking geometry/location, and missing clearance.
- PDK-agnostic core delegating process rules & PCells to PDKBackend (§16).
"""
from __future__ import annotations

import collections
import hashlib
import heapq
import itertools
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import klayout.db as k
import numpy as np

from .diagnostics import (
    find_blockers,
    find_nearest_foreign,
    inspect_pin_access,
    make_access_error,
    make_route_error,
)
from .errors import (
    DeviceOverlapError,
    DuplicateDeviceError,
    InvalidOptionError,
    LegacyAPIError,
    MissingDeviceError,
    OffGridError,
    RoutingError,
    TaskSpecOverrideError,
    UnknownDeviceError,
    UnknownTerminalError,
    WrongConnectionError,
    short_repr,
)
from .task_binding import DeviceUnit, TaskBinding

API_VERSION = "1.0.0"

_ELECTRICAL_OVERRIDE_KEYS = frozenset(
    {"w", "l", "nf", "m", "type", "model", "len", "length", "size", "gates", "diffs", "body"}
)


@dataclass(frozen=True)
class Port:
    net: str
    x: float
    y: float
    layer: int
    boxes: tuple = ()
    polygons: tuple = ()
    device: str | None = None
    terminal: str | None = None

    def __getitem__(self, key):
        raise TypeError(
            f"Port is not subscriptable (attempted port[{key!r}]). "
            "Use attributes .x, .y, .layer, .net, .device, .terminal."
        )


@dataclass
class PlacedDevice:
    """Uniform handle returned by c.place(...) for passive/non-row devices."""

    device_id: str
    kind: str
    bbox: tuple[float, float, float, float]
    pins: dict[str, Port]
    parameters: dict[str, Any]
    rotation: int = 0
    mirror: bool = False
    flip: bool = False

    @property
    def body(self) -> Port | None:
        return self.pins.get("B")

    @property
    def terminals(self) -> dict[str, Port]:
        return dict(self.pins)

    def terminal(self, name: str) -> Port:
        if name not in self.pins:
            raise UnknownTerminalError(
                f"Unknown terminal {name!r} on device {self.device_id!r} (kind={self.kind!r}).",
                details={"device": self.device_id, "terminal": name, "valid_terminals": sorted(self.pins)},
                hint=f"Valid terminal names for {self.device_id!r}: {sorted(self.pins)}.",
            )
        return self.pins[name]

    def __getitem__(self, key):
        raise TypeError(
            f"PlacedDevice is not subscriptable (attempted handle[{key!r}]). "
            "Use .bbox (tuple x0,y0,x1,y1), .terminal(name), or .body."
        )


@dataclass
class PlacedRow:
    """Uniform handle returned by c.row(...) and FET c.place(...)."""

    devices: tuple[str, ...]        # distinct unit IDs placed in this row
    finger_devices: tuple[str, ...] # per-finger unit ID sequence (length nf_total)
    kind: str
    gates: list[Port]
    diffs: list[Port]
    body: Port | None
    bbox: tuple[float, float, float, float]
    pins: dict[str, Port]
    parameters: dict[str, Any]
    rotation: int = 0
    mirror: bool = False
    flip: bool = False
    _device_term_map: dict[str, dict[str, Any]] | None = None

    @property
    def device_id(self) -> str:
        return self.devices[0]

    @property
    def terminals(self) -> dict[str, Port]:
        return dict(self.pins)

    def gate(self, i: int) -> Port:
        if not isinstance(i, int) or isinstance(i, bool) or not (-len(self.gates) <= i < len(self.gates)):
            raise IndexError(
                f"Gate index {i!r} out of range for row {list(self.devices)} with {len(self.gates)} fingers "
                f"(valid indices: 0..{len(self.gates) - 1})."
            )
        return self.gates[i]

    def diff(self, i: int) -> Port:
        if not isinstance(i, int) or isinstance(i, bool) or not (-len(self.diffs) <= i < len(self.diffs)):
            raise IndexError(
                f"Diffusion index {i!r} out of range for row {list(self.devices)} with {len(self.diffs)} diffusions "
                f"(valid indices: 0..{len(self.diffs) - 1})."
            )
        return self.diffs[i]

    def terminal(self, name: str) -> Port:
        if name in self.pins:
            return self.pins[name]
        # Allow logical aliases 'G', 'D', 'S' when unambiguous for single-device rows
        if len(self.devices) == 1 and self._device_term_map and self.devices[0] in self._device_term_map:
            tmap = self._device_term_map[self.devices[0]]
            if name in ("G", "D", "S") and tmap.get(name):
                return tmap[name][0]
        valid = sorted(self.pins)
        if len(self.devices) == 1:
            valid = sorted(set(valid) | {"D", "G", "S"})
        raise UnknownTerminalError(
            f"Unknown terminal {name!r} on row {list(self.devices)}.",
            details={"devices": list(self.devices), "terminal": name, "valid_terminals": valid},
            hint=f"Valid terminal names: {valid} (or use .gate(i) / .diff(i) / .body).",
        )

    def device_terminals(self, device_id: str) -> dict[str, Any]:
        if not self._device_term_map or device_id not in self._device_term_map:
            raise UnknownDeviceError(
                f"Device {device_id!r} is not in this row (row contains {list(self.devices)}).",
                hint=f"Pass one of {list(self.devices)}.",
            )
        return dict(self._device_term_map[device_id])

    def __getitem__(self, key):
        raise TypeError(
            f"PlacedRow is not subscriptable (attempted row[{key!r}]). "
            "Use .bbox (tuple x0,y0,x1,y1), .gate(i), .diff(i), .body, or .terminal(name)."
        )


def _track_distance(xs, ys, targets):
    x = np.asarray(xs, dtype=float)[:, None]
    y = np.asarray(ys, dtype=float)[None, :]
    d = np.full((len(xs), len(ys)), np.inf)
    for a, b in targets:
        d[a, b] = 0.0
    d = np.minimum.accumulate(d - x, axis=0) + x
    d = np.minimum(d, np.minimum.accumulate((d + x)[::-1], axis=0)[::-1] - x)
    d = np.minimum.accumulate(d - y, axis=1) + y
    return np.minimum(d, np.minimum.accumulate((d + y)[:, ::-1], axis=1)[:, ::-1] - y)


def _grid_blocked(region, xs, ys, edge=None):
    if len(xs) * len(ys) > 2000000:
        return None
    boxes = []
    for polygon in region.decompose_trapezoids_to_region().each():
        box = polygon.bbox()
        if polygon.area() != box.area():
            return None
        boxes.append(box)
    xx = np.asarray([round(x * 1000) for x in xs])
    yy = np.asarray([round(y * 1000) for y in ys])
    blocked = np.zeros((len(xs), len(ys)), dtype=np.bool_)
    for box in boxes:
        if edge == 3:
            a = int(np.searchsorted(xx[1:], box.left - 1, side="right"))
            b = int(np.searchsorted(xx[:-1], box.right, side="left"))
            c = int(np.searchsorted(yy, box.bottom - 1, side="right"))
            d = int(np.searchsorted(yy, box.top, side="left"))
        elif edge == 4:
            a = int(np.searchsorted(xx, box.left - 1, side="right"))
            b = int(np.searchsorted(xx, box.right, side="left"))
            c = int(np.searchsorted(yy[1:], box.bottom - 1, side="right"))
            d = int(np.searchsorted(yy[:-1], box.top, side="left"))
        else:
            a = int(np.searchsorted(xx, box.left - 1, side="right"))
            b = int(np.searchsorted(xx, box.right + 1, side="left"))
            c = int(np.searchsorted(yy, box.bottom - 1, side="right"))
            d = int(np.searchsorted(yy, box.top + 1, side="left"))
        blocked[a:b, c:d] = True
    return blocked


def _grid_via_blocked(region, xs, ys):
    if len(xs) * len(ys) > 2000000:
        return None
    boxes = []
    for polygon in region.decompose_trapezoids_to_region().each():
        box = polygon.bbox()
        if polygon.area() != box.area():
            return None
        boxes.append(box)
    xx = np.asarray([round(x * 1000) for x in xs], dtype=np.int64)
    yy = np.asarray([round(y * 1000) for y in ys], dtype=np.int64)
    blocked = np.zeros((len(xs), len(ys)), dtype=np.bool_)
    for box in boxes:
        a = int(np.searchsorted(xx, box.left - 600, side="left"))
        b = int(np.searchsorted(xx, box.right + 600, side="right"))
        c = int(np.searchsorted(yy, box.bottom - 500, side="left"))
        d = int(np.searchsorted(yy, box.top + 500, side="right"))
        dx = np.maximum(np.maximum(box.left - xx[a:b] - 300, xx[a:b] - 300 - box.right), 0)
        dy = np.maximum(np.maximum(box.bottom - yy[c:d] - 200, yy[c:d] - 200 - box.top), 0)
        blocked[a:b, c:d] |= dx[:, None] * dx[:, None] + dy[None, :] * dy[None, :] < 300 * 300
    return blocked


def _default_backend():
    try:
        from ..backends.sky130_backend import Sky130Backend
    except ImportError:
        from backends.sky130_backend import Sky130Backend
    return Sky130Backend()


class LayoutV2:
    """Typed-binding IC layout builder (API version 2.1.0-v2typed.1)."""

    version = API_VERSION

    def __init__(self, task: dict[str, Any], backend: Any = None, *, strict_grid: bool = True):
        self._backend = backend if backend is not None else _default_backend()
        self._tech = self._backend.tech
        self._binding = TaskBinding(task)
        self._strict_grid = bool(strict_grid)

        self.ly = k.Layout()
        self.ly.dbu = self._backend.dbu_um
        self.top = self.ly.create_cell("TOP")

        self.ports: list[Port] = []
        self._fixed: dict[tuple[str, int], k.Region] = {}
        self._reserved: dict[tuple[str, int], k.Region] = {}
        self._via3: dict[str, list[tuple[float, float]]] = {}
        self._via2: dict[str, list[tuple[float, float]]] = {}
        self._labels: set[str] = set()
        self._prepared: bool = False
        self._escapes: dict[int, tuple[float, float]] = {}
        self._cap_access: dict[int, k.Box] = {}
        self._lower_metal: dict[tuple[str, int], k.Region] = {}
        self._external_pins: dict[str, Port] = {}
        self._external_pin_rules: dict[str, Any] = dict(self._binding.external_pin_rules)
        self._passive_nets: set[str] = set()
        self._bulk_nets: set[str] = set()
        self._mim_count: int = 0
        self._mim_router: bool = False
        self._mim_wide: dict[tuple[str, int], k.Region] = {}
        self._mim_reserved: dict[tuple[str, int], k.Region] = {}
        self._floorplan_rails: list[str] = []
        self._net_rules: dict[str, dict[str, float]] = {}
        self._diff_pairs: list[dict[str, Any]] = []
        self._diff_pair_map: dict[str, dict[str, Any]] = {}
        self._shield_nets: dict[str, dict[str, Any]] = {}
        self._shield_segments_placed: dict[str, int] = {}
        self._power_buses: list[dict[str, Any]] = []
        self._routed_segments: dict[str, list[tuple[int, float, float, float, float]]] = {}
        self._wide_metal_nets: dict[int, set[str]] = {3: set(), 4: set()}
        self._routing_attempts: list[dict[str, Any]] = []

        # Owner-tagged geometry maps strictly for diagnostic blocker attribution
        self._lower_metal_owners: dict[tuple[str, int, str], k.Region] = {}
        self._upper_metal_owners: dict[tuple[str, int, str], k.Region] = {}

        # Typed placement ledger & construction-time overlap regions (F2)
        self._placed_units: set[str] = set()
        self._placed_handles: dict[str, PlacedDevice | PlacedRow] = {}
        self._guards: list[PlacedDevice] = []
        self._placed_feol: list[tuple[str, k.Region, tuple[float, float, float, float]]] = []
        self._placed_mim: list[tuple[str, k.Region, tuple[float, float, float, float]]] = []
        self._placed_guard_taps: list[tuple[str, k.Region, tuple[float, float, float, float]]] = []

    # ------------------------------------------------------------------
    # Internal placement state helpers & public handle/coordinate helpers
    # (Task enumeration APIs devices()/device_spec()/nets() removed per B3/§45.)
    # ------------------------------------------------------------------
    def _is_power_net(self, net: str) -> bool:
        """Return True if net is a power/ground supply or floorplan rail."""
        u = str(net).upper()
        if u in ("VDD", "VSS", "GND", "VPWR", "VGND", "AVDD", "AVSS", "DVDD", "DVSS", "VCC"):
            return True
        if u.startswith(("VDD_", "VSS_", "GND_", "AVDD", "AVSS", "DVDD", "DVSS")):
            return True
        return net in self._floorplan_rails

    def _placed_device_ids(self) -> list[str]:
        return [uid for uid in self._binding.unit_order if uid in self._placed_units]

    def _unplaced_device_ids(self) -> list[str]:
        return [uid for uid in self._binding.unit_order if uid not in self._placed_units]

    def get(self, device_id: str) -> PlacedDevice | PlacedRow:
        unit = self._binding.resolve_unit_for_query(device_id)
        if unit.unit_id not in self._placed_handles:
            raise UnknownDeviceError(
                f"Device {unit.unit_id!r} has not been placed yet.",
                details={"device": unit.unit_id},
                hint=f"Place {unit.unit_id!r} with c.place() or c.row() before calling c.get().",
            )
        return self._placed_handles[unit.unit_id]

    def snap(self, value: float) -> float:
        """Snap a finite coordinate in um onto the active PDK manufacturing grid."""
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            raise OffGridError(
                f"Coordinate must be a finite number, got {short_repr(value)}.",
                hint="Pass finite micrometre numbers.",
            )
        lim = self._backend.coord_limit_um
        if abs(value) > lim:
            raise OffGridError(
                f"Coordinate {value} um exceeds +/-{lim} um coordinate bound.",
                details={"value": value, "limit_um": lim},
                hint=f"Keep all coordinates within [-{lim}, {lim}] um.",
            )
        g = self._backend.grid_um
        return round(round(float(value) / g) * g, 6)

    def _check_coord(self, value: float, name: str = "coordinate") -> float:
        snapped = self.snap(value)
        if self._strict_grid and abs(float(value) - snapped) > 1e-6:
            g = self._backend.grid_um
            raise OffGridError(
                f"Coordinate {name}={value} um is off the {g} um manufacturing grid "
                f"(nearest valid: {snapped} um; error {abs(float(value) - snapped):.6f} um).",
                details={"name": name, "value": float(value), "nearest_um": snapped, "grid_um": g},
                hint=f"Round {name} to a multiple of {g} um or call c.snap({name}).",
            )
        return snapped

    def _transform(self, x: float, y: float, rotation: int = 0, mirror: bool = False) -> k.Trans:
        if not isinstance(rotation, int) or isinstance(rotation, bool) or rotation not in (0, 90, 180, 270):
            raise InvalidOptionError(
                f"Rotation must be an integer in (0, 90, 180, 270), got {short_repr(rotation)}.",
                details={"option": "rotation", "value": short_repr(rotation)},
                hint="Pass rotation=0, 90, 180, or 270.",
            )
        scale = round(1.0 / self._backend.dbu_um)
        return k.Trans((rotation // 90 + (2 if mirror else 0)) % 4, bool(mirror), round(x * scale), round(y * scale))

    def _insert(self, src: k.Layout, cell: k.Cell, x: float, y: float, rotation: int = 0, mirror: bool = False):
        tr = self._transform(x, y, rotation, mirror)
        for idx in src.layer_indices():
            self.top.shapes(self.ly.layer(src.get_info(idx))).insert(
                k.Region(cell.begin_shapes_rec(idx)).transformed(tr)
            )

    def _layout_bbox_um(self) -> list[float]:
        b = self.top.bbox()
        if b.empty():
            return [0.0, 0.0, 0.0, 0.0]
        dbu = self._backend.dbu_um
        return [round(v * dbu, 6) for v in (b.left, b.bottom, b.right, b.top)]

    def _record_lower(self, net: str, lev: int, region: k.Region, owner: str):
        self._lower_metal.setdefault((net, lev), k.Region()).insert(region)
        self._lower_metal_owners.setdefault((net, lev, owner), k.Region()).insert(region)

    def _record_fixed(self, net: str, lev: int, region: k.Region, owner: str):
        self._fixed.setdefault((net, lev), k.Region()).insert(region)
        self._upper_metal_owners.setdefault((net, lev, owner), k.Region()).insert(region)

    def _record_reserved(self, net: str, lev: int, region: k.Region, owner: str):
        self._reserved.setdefault((net, lev), k.Region()).insert(region)
        self._upper_metal_owners.setdefault((net, lev, owner), k.Region()).insert(region)

    @staticmethod
    def _check_bool(value: Any, name: str) -> bool:
        if not isinstance(value, bool):
            raise InvalidOptionError(
                f"Option {name} must be a bool (True or False), got {type(value).__name__}: {short_repr(value)}.",
                details={"option": name, "value": short_repr(value)},
                hint=f"Pass {name}=True or {name}=False.",
            )
        return value

    def _validate_options(self, kind: str, device_label: str, unit: DeviceUnit, opts: dict[str, Any]):
        if "nets" in opts:
            supplied = opts["nets"]
            if isinstance(supplied, dict):
                for tname, tnet in supplied.items():
                    if tname not in unit.terminals:
                        raise UnknownTerminalError(
                            f"Unknown terminal {short_repr(tname)} in nets for {device_label!r}.",
                            details={"device": device_label, "terminal": short_repr(tname)},
                            hint="Remove nets=...; terminal connectivity is bound automatically from the task netlist.",
                        )
                    if unit.terminals[tname] != tnet:
                        raise WrongConnectionError(
                            f"Wrong connection for {device_label!r} terminal {short_repr(tname)}: "
                            f"net {short_repr(tnet)} does not match the task netlist.",
                            details={
                                "device": device_label,
                                "terminal": short_repr(tname),
                                "actual_net": short_repr(tnet),
                            },
                            hint="Connectivity comes from the task netlist; do not pass nets=.",
                        )
            raise TaskSpecOverrideError(
                f"Do not pass 'nets' for {device_label!r}: terminal connectivity is bound automatically from the task netlist.",
                hint="Remove the 'nets' argument.",
            )
        bad_elec = sorted(set(opts) & _ELECTRICAL_OVERRIDE_KEYS)
        if bad_elec:
            raise TaskSpecOverrideError(
                f"Electrical parameter(s) {bad_elec} are fixed by the task netlist for {device_label!r} "
                "and cannot be overridden.",
                details={"device": device_label, "forbidden_keys": list(bad_elec)},
                hint=f"Remove {bad_elec}; pass only layout options documented in API_DOC.md.",
            )
        allowed = self._backend.allowed_device_options(kind)
        unknown = sorted(set(opts) - allowed)
        if unknown:
            raise InvalidOptionError(
                f"Unsupported layout option(s) {short_repr(unknown, 120)} for {device_label!r}.",
                details={"device": device_label, "unknown_options": list(unknown[:16])},
                hint="Check supported layout options for this device kind in API_DOC.md.",
            )
        if hasattr(self._backend, "validate_option_values"):
            try:
                self._backend.validate_option_values(kind, opts)
            except ValueError as e:
                raise InvalidOptionError(
                    f"Invalid PCell option for {device_label!r}: {e}",
                    details={"device": device_label},
                    hint="Keep PCell layout options within valid PDK schema types and ranges.",
                ) from e

    def _resolve_anchor(
        self,
        x: float,
        y: float,
        anchor: str,
        local_bbox: tuple[float, float, float, float],
    ) -> tuple[float, float]:
        if anchor not in ("origin", "ll", "center"):
            raise ValueError(f"anchor must be 'origin', 'll', or 'center', got {anchor!r}.")
        x = self._check_coord(x, "x")
        y = self._check_coord(y, "y")
        if anchor == "origin":
            return x, y
        bx0, by0, bx1, by1 = local_bbox
        if anchor == "ll":
            return self.snap(x - bx0), self.snap(y - by0)
        return self.snap(x - (bx0 + bx1) / 2.0), self.snap(y - (by0 + by1) / 2.0)

    def _check_and_register_overlap(
        self,
        pcell_name: str,
        src: k.Layout,
        cell: k.Cell,
        tr: k.Trans,
        device_label: str,
    ) -> None:
        """Construction-time overlap check on active/poly/tap/capm masks (F2)."""
        dbu = self._backend.dbu_um
        layers = self._tech["layers"]

        def _reg(key: str) -> k.Region:
            ly_no, dt = layers[key]
            idx = src.find_layer(ly_no, dt)
            if idx is None:
                return k.Region()
            return k.Region(cell.begin_shapes_rec(idx)).transformed(tr).merged()

        def _bbox_um(reg: k.Region) -> tuple[float, float, float, float]:
            b = reg.bbox()
            return (round(b.left * dbu, 6), round(b.bottom * dbu, 6), round(b.right * dbu, 6), round(b.top * dbu, 6))

        def _raise_overlap(
            other_label: str,
            layer_desc: str,
            new_bb: tuple[float, float, float, float],
            other_bb: tuple[float, float, float, float],
            inter: k.Region,
            min_gap: float = 0.3,
        ) -> None:
            ov_bb = _bbox_um(inter)
            # Minimum positive or negative shifts to clear other_bb + min_gap
            dx_pos = self.snap(max(0.0, other_bb[2] - new_bb[0] + min_gap))
            dx_neg = self.snap(max(0.0, new_bb[2] - other_bb[0] + min_gap))
            dy_pos = self.snap(max(0.0, other_bb[3] - new_bb[1] + min_gap))
            dy_neg = self.snap(max(0.0, new_bb[3] - other_bb[1] + min_gap))
            dx_hint = min(dx_pos, dx_neg)
            dy_hint = min(dy_pos, dy_neg)
            raise DeviceOverlapError(
                f"Device {device_label!r} overlaps {other_label!r} on {layer_desc} "
                f"(overlap bbox={[round(v, 4) for v in ov_bb]}, "
                f"{device_label!r} core={[round(v, 4) for v in new_bb]}, "
                f"{other_label!r} core={[round(v, 4) for v in other_bb]}).",
                details={
                    "device": device_label,
                    "other_device": other_label,
                    "layers": layer_desc,
                    "overlap_bbox_um": list(ov_bb),
                    "device_core_bbox_um": list(new_bb),
                    "other_core_bbox_um": list(other_bb),
                    "min_shift_x_um": dx_hint,
                    "min_shift_y_um": dy_hint,
                },
                hint=(
                    f"Move {device_label!r} away from {other_label!r} by at least "
                    f"dx>={dx_hint} um or dy>={dy_hint} um (or place relative to {other_label!r}.bbox)."
                ),
            )

        if pcell_name in ("nfet", "pfet", "res_poly"):
            feol_core = (_reg("diff") + _reg("poly")).merged()
            if not feol_core.is_empty():
                new_bb = _bbox_um(feol_core)
                for other_label, other_reg, other_bb in self._placed_feol:
                    inter = feol_core & other_reg
                    if not inter.is_empty():
                        _raise_overlap(other_label, "diff/poly", new_bb, other_bb, inter)
                for guard_label, guard_tap, guard_bb in self._placed_guard_taps:
                    inter = feol_core & guard_tap
                    if not inter.is_empty():
                        _raise_overlap(guard_label, "diff/poly vs guard tap", new_bb, guard_bb, inter)
                self._placed_feol.append((device_label, feol_core, new_bb))
        elif pcell_name == "guard_ring_gen":
            tap_reg = _reg("tap")
            if not tap_reg.is_empty():
                new_bb = _bbox_um(tap_reg)
                for other_label, other_feol, other_bb in self._placed_feol:
                    inter = tap_reg & other_feol
                    if not inter.is_empty():
                        _raise_overlap(other_label, "guard tap vs device diff/poly", new_bb, other_bb, inter)
                self._placed_guard_taps.append((device_label, tap_reg, new_bb))
        elif pcell_name == "mim_cap":
            capm_reg = _reg("capm")
            if not capm_reg.is_empty():
                new_bb = _bbox_um(capm_reg)
                for other_label, other_capm, other_bb in self._placed_mim:
                    inter = capm_reg & other_capm
                    if not inter.is_empty():
                        _raise_overlap(other_label, "MIM capm", new_bb, other_bb, inter, min_gap=1.4)
                self._placed_mim.append((device_label, capm_reg, new_bb))

    # ------------------------------------------------------------------
    # Internal native PCell instantiation (exact API24 mask equivalence)
    # ------------------------------------------------------------------
    def _instantiate_pcell(
        self,
        pcell_name: str,
        params: dict[str, Any],
        x: float,
        y: float,
        nets: dict[str, str],
        *,
        rotation: int = 0,
        mirror: bool = False,
        device_label: str = "device",
        terminal_device_map: dict[str, str] | None = None,
    ) -> tuple[dict[str, Port], tuple[float, float, float, float]]:
        if self._prepared:
            raise ValueError("Place all devices before routing.")
        x, y = self._check_coord(x, "x"), self._check_coord(y, "y")
        tr = self._transform(x, y, rotation, mirror)
        linear = self._transform(0, 0, rotation, mirror)
        src, cell = self._backend.make_pcell(pcell_name, params)
        # Construction-time overlap detection BEFORE mutating layout/port state (F2)
        self._check_and_register_overlap(pcell_name, src, cell, tr, device_label)
        graph, roots = self._backend.discover_pins(src, cell, pcell_name)

        pins: dict[str, Port] = {}
        local_anchors: dict[str, tuple[float, float]] = {}
        diff_layer = self._tech["layers"]["diff"]
        active = k.Region(cell.begin_shapes_rec(src.layer(diff_layer[0], diff_layer[1]))).bbox()
        dbu = self._backend.dbu_um

        for name, root in roots.items():
            layer, reg = graph.shapes(root)
            lev = int(layer[1:]) if layer.startswith("m") else 0
            rects = list(reg.decompose_trapezoids_to_region().each())
            b = max(rects, key=lambda p: p.area()).bbox()
            px, py = b.center().x * dbu, b.center().y * dbu
            if pcell_name in ("nfet", "pfet"):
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
            if pcell_name == "guard_ring_gen":
                bb = reg.bbox()
                px, py = (bb.left + 150) * dbu, (bb.bottom + 150) * dbu

            if name in nets:
                net = nets[name]
            elif pcell_name in ("nfet", "pfet") and name.startswith("G") and "G" in nets:
                net = nets["G"]
            elif pcell_name in ("nfet", "pfet") and name.startswith("SD"):
                net = nets.get("D" if int(name[2:]) % 2 == 0 else "S", name)
            else:
                net = name

            local_anchors[name] = (px, py)
            world = tr * k.Point(round(px * 1000), round(py * 1000))
            world_rects = [poly.transformed(tr) for poly in rects]
            boxes = tuple(
                tuple(v * dbu for v in (p.bbox().left, p.bbox().bottom, p.bbox().right, p.bbox().top))
                for p in world_rects
            )
            polygons = tuple(
                tuple((pt.x * dbu, pt.y * dbu) for pt in poly.each_point_hull())
                for poly in world_rects
            )
            owner_dev = (terminal_device_map or {}).get(name, device_label)
            pins[name] = Port(
                net=net,
                x=self.snap(world.x * dbu),
                y=self.snap(world.y * dbu),
                layer=lev,
                boxes=boxes,
                polygons=polygons,
                device=owner_dev,
                terminal=name,
            )

        if pcell_name in ("mim_cap", "cap_vpp", "cap_var", "res_poly", "res_diff", "res_metal"):
            self._passive_nets |= {p.net for name, p in pins.items() if name != "B"}
        if pcell_name in ("nfet", "pfet", "guard_ring_gen") and "B" in pins:
            self._bulk_nets.add(pins["B"].net)
        if pcell_name == "mim_cap":
            self._mim_count += 1
            self._mim_router = self._mim_count >= 2

        self._insert(src, cell, x, y, rotation, mirror)
        root_names = {root: name for name, root in roots.items()}

        via2_ly = self._tech["layers"]["via2"]
        via3_ly = self._tech["layers"]["via3"]
        capm_ly = self._tech["layers"]["capm"]
        for cut_pair, lower, upper, registry in [
            (tuple(via2_ly), "m2", "m3", self._via2),
            (tuple(via3_ly), "m3", "m4", self._via3),
        ]:
            cuts = graph.reg.get(cut_pair, k.Region())
            if cut_pair == tuple(via3_ly):
                cuts = cuts - graph.reg.get(tuple(capm_ly), k.Region())
            for cut in cuts.each():
                pt = cut.bbox().center()
                try:
                    root = graph.at(lower, pt.x, pt.y)
                    other = graph.at(upper, pt.x, pt.y)
                except ValueError:
                    continue
                name = root_names.get(root)
                if root != other or name not in pins:
                    continue
                world = tr * pt
                registry.setdefault(pins[name].net, []).append((world.x * dbu, world.y * dbu))

        if pcell_name == "mim_cap":
            capm_extra_nm = round(float(self._tech["mim_rules"]["capm_keepout_extra_um"]) / dbu)
            wide_extra_nm = round(float(self._tech["mim_rules"]["wide_plate_keepout_extra_um"]) / dbu)
            wide_half_nm = round(float(self._tech["routing"]["3"]["wide_threshold_um"]) / dbu)
            for core in graph.reg.get(tuple(capm_ly), k.Region()).each():
                bottom = {
                    graph.root(i)
                    for i in graph.by["m3"]
                    if not (k.Region(graph.nodes[i][1]) & k.Region(core)).is_empty()
                }
                if len(bottom) != 1:
                    raise ValueError(f"MIM lower plate not uniquely accessible for {device_label!r}")
                name = root_names[next(iter(bottom))]
                owner = pins[name].net
                cap_ko = k.Region(core.transformed(tr).sized(capm_extra_nm))
                self._record_reserved(owner, 3, cap_ko, f"{device_label}:capm_keepout")
                self._mim_reserved.setdefault((owner, 3), k.Region()).insert(cap_ko)
                self._cap_access[id(pins[name])] = core.transformed(tr).bbox()
            for idx, (layer, poly) in enumerate(graph.nodes):
                if layer not in ("m3", "m4"):
                    continue
                region = k.Region(poly)
                wide = (region.sized(-wide_half_nm).sized(wide_half_nm) & region).transformed(tr)
                name = root_names.get(graph.root(idx))
                if wide.is_empty() or name not in pins:
                    continue
                lev = int(layer[1:])
                key = (pins[name].net, lev)
                self._mim_wide.setdefault(key, k.Region()).insert(wide)
                wide_ko = wide.sized(wide_extra_nm)
                self._record_reserved(pins[name].net, lev, wide_ko, f"{device_label}:wide_keepout")
                self._mim_reserved.setdefault((pins[name].net, lev), k.Region()).insert(wide_ko)

        for idx, (layer, poly) in enumerate(graph.nodes):
            if layer in ("m1", "m2"):
                name = root_names.get(graph.root(idx))
                net = pins[name].net if name in pins else "PCellBlock"
                tag = f"{(terminal_device_map or {}).get(name, device_label)}:{name}" if name else f"{device_label}:block"
                self._record_lower(net, int(layer[1:]), k.Region(poly.transformed(tr)), tag)
            elif layer in ("m3", "m4"):
                name = root_names.get(graph.root(idx))
                net = pins[name].net if name in pins else "PCellBlock"
                tag = f"{(terminal_device_map or {}).get(name, device_label)}:{name}" if name else f"{device_label}:block"
                self._record_fixed(net, int(layer[1:]), k.Region(poly.transformed(tr)), tag)

        lm = self._tech["lower_metal"]
        small_w = float(lm["small_fet_w_threshold_um"])
        small_esc = round(float(lm["small_fet_gate_escape_um"]) / dbu)
        single_sd_esc = round(float(lm["single_finger_sd_escape_um"]) / dbu)
        wide_isd = float(lm["wide_inter_sd_threshold_um"])
        wide_isd_esc = round(float(lm["wide_inter_sd_escape_um"]) / dbu)

        for name, p in pins.items():
            self.ports.append(p)
            if pcell_name in ("nfet", "pfet") and len(graph.channels) > 1 and params.get("w", 1.0) < small_w and name.startswith("G"):
                side = -1 if local_anchors[name][1] < (active.bottom + active.top) * 0.0005 else 1
                delta = linear * k.Vector(0, small_esc * side)
                self._escapes[id(p)] = (self.snap(p.x + delta.x * dbu), self.snap(p.y + delta.y * dbu))
            elif pcell_name in ("nfet", "pfet") and len(graph.channels) == 1 and name.startswith("SD"):
                delta = linear * k.Vector(-single_sd_esc if name == "SD0" else single_sd_esc, 0)
                self._escapes[id(p)] = (self.snap(p.x + delta.x * dbu), self.snap(p.y + delta.y * dbu))
            elif (
                pcell_name in ("nfet", "pfet")
                and len(graph.channels) > 1
                and params.get("gate_con_pos") in ("bottom", "top")
                and params.get("inter_sd_l", 0.3) >= wide_isd
                and name in ("SD0", "SD" + str(len(graph.channels)))
            ):
                delta = linear * k.Vector(-wide_isd_esc if name == "SD0" else wide_isd_esc, 0)
                self._escapes[id(p)] = (self.snap(p.x + delta.x * dbu), self.snap(p.y + delta.y * dbu))

        bb = cell.bbox().transformed(tr)
        bbox = tuple(v * dbu for v in (bb.left, bb.bottom, bb.right, bb.top))
        return pins, bbox

    # ------------------------------------------------------------------
    # Legacy API24 call catchers (F4: clear guidance instead of raw TypeError/AttributeError)
    # ------------------------------------------------------------------
    def pcell(self, *args, **kwargs):
        raise LegacyAPIError(
            "c.pcell() was removed in API v2 (typed binding).",
            details={"method": "pcell"},
            hint="Use c.place('<device_id>', x, y, ...) or c.row(['<id1>', '<id2>'], x, y, ...) with device IDs from the task prompt.",
        )

    def cap(self, *args, **kwargs):
        raise LegacyAPIError(
            "c.cap() was removed in API v2 (typed binding).",
            details={"method": "cap"},
            hint="Place capacitor devices by their task ID using c.place('<cap_id>', x, y, ...).",
        )

    def res(self, *args, **kwargs):
        raise LegacyAPIError(
            "c.res() was removed in API v2 (typed binding).",
            details={"method": "res"},
            hint="Place resistor devices by their task ID using c.place('<res_id>', x, y, guard=False).",
        )

    # ------------------------------------------------------------------
    # Public typed footprint & placement API
    # ------------------------------------------------------------------
    def footprint(
        self,
        device_id: str,
        *extra_args,
        guard: bool = True,
        rotation: int = 0,
        mirror: bool = False,
        **opts,
    ) -> tuple[float, float, float, float]:
        """Return pre-placement bbox (x0,y0,x1,y1) of placing device_id with exact defaults."""
        if extra_args or (isinstance(device_id, str) and device_id in ("nfet", "pfet", "mim_cap", "res_poly", "guard_ring_gen")):
            raise LegacyAPIError(
                f"API24-style c.footprint({short_repr(device_id)}, ...) is not used in API v2.",
                details={"method": "footprint", "first_arg": short_repr(device_id), "extra_positional_count": len(extra_args)},
                hint="In v2, pass a task device ID: c.footprint('<device_id>', guard=False, rotation=0, ...).",
            )
        self._check_bool(guard, "guard")
        self._check_bool(mirror, "mirror")
        unit = self._binding.resolve_unit_for_query(device_id)
        self._validate_options(unit.kind, unit.unit_id, unit, opts)
        pcell_name, params = self._backend.map_device_to_pcell(
            unit.to_public_dict(), nf_override=unit.nf, guard=guard, options=opts
        )
        _, cell = self._backend.make_pcell(pcell_name, params)
        bb = cell.bbox().transformed(self._transform(0, 0, rotation, mirror))
        dbu = self._backend.dbu_um
        return tuple(v * dbu for v in (bb.left, bb.bottom, bb.right, bb.top))

    def row_footprint(
        self,
        devices: list[str] | tuple[str, ...],
        *extra_args,
        guard: bool = True,
        rotation: int = 0,
        mirror: bool = False,
        flip: bool = False,
        start_net: str | None = None,
        **opts,
    ) -> tuple[float, float, float, float]:
        """Return pre-placement bbox (x0,y0,x1,y1) of c.row(devices, ...) and validate sharing."""
        if extra_args or (isinstance(devices, str) and devices in ("nfet", "pfet")):
            raise LegacyAPIError(
                f"API24-style c.row_footprint({short_repr(devices)}, ...) is not used in API v2.",
                details={"method": "row_footprint", "first_arg": short_repr(devices), "extra_positional_count": len(extra_args)},
                hint="In v2, pass task device IDs: c.row_footprint(['M1', 'M2'], guard=False, ...).",
            )
        self._check_bool(guard, "guard")
        self._check_bool(mirror, "mirror")
        self._check_bool(flip, "flip")
        finger_units, distinct_units = self._binding.resolve_row_fingers(
            devices, self._placed_units, for_footprint=True
        )
        ref = distinct_units[0]
        self._validate_options(ref.kind, str([u.unit_id for u in distinct_units]), ref, opts)
        # Validate diffusion sharing early so footprint queries also surface impossible rows!
        self._binding.solve_diffusion_sharing(finger_units, flip=flip, start_net=start_net)
        pcell_name, params = self._backend.map_device_to_pcell(
            ref.to_public_dict(), nf_override=len(finger_units), guard=guard, options=opts
        )
        _, cell = self._backend.make_pcell(pcell_name, params)
        bb = cell.bbox().transformed(self._transform(0, 0, rotation, mirror))
        dbu = self._backend.dbu_um
        return tuple(v * dbu for v in (bb.left, bb.bottom, bb.right, bb.top))

    def row(
        self,
        devices: list[str] | tuple[str, ...],
        x: float = 0.0,
        y: float = 0.0,
        *extra_args,
        guard: bool = True,
        rotation: int = 0,
        mirror: bool = False,
        flip: bool = False,
        start_net: str | None = None,
        anchor: str = "origin",
        **opts,
    ) -> PlacedRow:
        """Place one or more compatible FET devices in a shared-diffusion finger row."""
        if self._prepared:
            raise ValueError("Place all devices before routing.")
        if extra_args or (isinstance(devices, str) and devices in ("nfet", "pfet")):
            raise LegacyAPIError(
                "API24-style c.row(kind, gates, diffs, body, x, y, ...) is not used in API v2.",
                details={"method": "row", "first_arg": short_repr(devices), "extra_positional_count": len(extra_args)},
                hint="In v2, pass task device IDs from the prompt: c.row(['M1', 'M2'], x, y, guard=False) or c.place('M1', x, y). Connectivity and W/L/nf come from the task netlist.",
            )
        self._check_bool(guard, "guard")
        self._check_bool(mirror, "mirror")
        self._check_bool(flip, "flip")
        finger_units, distinct_units = self._binding.resolve_row_fingers(
            devices, self._placed_units, for_footprint=False
        )
        ref = distinct_units[0]
        row_label = "+".join(u.unit_id for u in distinct_units)
        self._validate_options(ref.kind, row_label, ref, opts)
        gates, diffs = self._binding.solve_diffusion_sharing(finger_units, flip=flip, start_net=start_net)

        pcell_name, params = self._backend.map_device_to_pcell(
            ref.to_public_dict(), nf_override=len(finger_units), guard=guard, options=opts
        )
        auto_scc_active = opts.get("sd_con_col") is None and int(params.get("sd_con_col", 1)) > 1
        scc_candidates = list(range(int(params.get("sd_con_col", 1)), 0, -1)) if auto_scc_active else [None]

        nets = {
            **{f"G{i}": g for i, g in enumerate(gates)},
            **{f"SD{i}": d for i, d in enumerate(diffs)},
            "B": ref.body,
        }
        term_dev_map: dict[str, str] = {}
        for i, u in enumerate(finger_units):
            term_dev_map[f"G{i}"] = u.unit_id
        for i in range(len(diffs)):
            owners = []
            if i > 0:
                owners.append(finger_units[i - 1].unit_id)
            if i < len(finger_units) and finger_units[i].unit_id not in owners:
                owners.append(finger_units[i].unit_id)
            term_dev_map[f"SD{i}"] = "/".join(owners)
        term_dev_map["B"] = row_label

        pins = None
        bbox = None
        last_ov_err: DeviceOverlapError | None = None
        for scc_try in scc_candidates:
            try_params = dict(params)
            if scc_try is not None:
                if scc_try > 1:
                    try_params["sd_con_col"] = scc_try
                else:
                    try_params.pop("sd_con_col", None)
            if anchor != "origin":
                _, cell = self._backend.make_pcell(pcell_name, try_params)
                bb = cell.bbox().transformed(self._transform(0, 0, rotation, mirror))
                dbu = self._backend.dbu_um
                local_bbox = tuple(v * dbu for v in (bb.left, bb.bottom, bb.right, bb.top))
                ox, oy = self._resolve_anchor(x, y, anchor, local_bbox)
            else:
                ox, oy = self._check_coord(x, "x"), self._check_coord(y, "y")
            try:
                pins, bbox = self._instantiate_pcell(
                    pcell_name,
                    try_params,
                    ox,
                    oy,
                    nets,
                    rotation=rotation,
                    mirror=mirror,
                    device_label=row_label,
                    terminal_device_map=term_dev_map,
                )
                params = try_params
                break
            except DeviceOverlapError as e:
                last_ov_err = e
                if scc_try is None or scc_try <= 1:
                    raise
        if pins is None or bbox is None:
            assert last_ov_err is not None
            raise last_ov_err
        n = len(finger_units)
        gs = [pins[f"G{i}"] for i in range(n)]
        ds = [pins[f"SD{i}"] for i in range(n + 1)]
        body_port = pins.get("B")

        dev_term_map: dict[str, dict[str, Any]] = {}
        for u in distinct_units:
            d_ports: list[Port] = []
            s_ports: list[Port] = []
            g_ports: list[Port] = []
            for fi, fu in enumerate(finger_units):
                if fu.unit_id != u.unit_id:
                    continue
                g_ports.append(gs[fi])
                left_p, right_p = ds[fi], ds[fi + 1]
                for dp in (left_p, right_p):
                    if dp.net == u.drain and dp not in d_ports:
                        d_ports.append(dp)
                    if dp.net == u.source and dp not in s_ports:
                        s_ports.append(dp)
            dev_term_map[u.unit_id] = {"D": d_ports, "G": g_ports, "S": s_ports, "B": body_port}

        handle = PlacedRow(
            devices=tuple(u.unit_id for u in distinct_units),
            finger_devices=tuple(u.unit_id for u in finger_units),
            kind=ref.kind,
            gates=gs,
            diffs=ds,
            body=body_port,
            bbox=bbox,
            pins=pins,
            parameters=dict(params),
            rotation=rotation,
            mirror=mirror,
            flip=flip,
            _device_term_map=dev_term_map,
        )
        for u in distinct_units:
            self._placed_units.add(u.unit_id)
            self._placed_handles[u.unit_id] = handle
        return handle

    def place(
        self,
        device_id: str,
        x: float = 0.0,
        y: float = 0.0,
        *extra_args,
        guard: bool = True,
        rotation: int = 0,
        mirror: bool = False,
        flip: bool = False,
        start_net: str | None = None,
        anchor: str = "origin",
        **opts,
    ) -> PlacedRow | PlacedDevice:
        """Place a single task device (FET, MIM cap, or poly resistor) by its task ID."""
        if self._prepared:
            raise ValueError("Place all devices before routing.")
        if extra_args:
            raise LegacyAPIError(
                f"c.place() takes at most 3 positional arguments (device_id, x, y), got {3 + len(extra_args)}.",
                details={"method": "place", "extra_positional_count": len(extra_args)},
                hint="Use c.place('<device_id>', x, y, guard=False, ...) with keyword layout options.",
            )
        self._check_bool(guard, "guard")
        self._check_bool(mirror, "mirror")
        self._check_bool(flip, "flip")
        if not isinstance(device_id, str):
            raise UnknownDeviceError(
                f"c.place() expects a single device ID string, got {type(device_id).__name__}: {short_repr(device_id)}.",
                details={"invalid_type": type(device_id).__name__},
                hint="Pass a device ID string from the task prompt, or use c.row([...]) for multi-device FET rows.",
            )
        # Resolve bare m>1 name to next unplaced copy
        if device_id in self._binding.units:
            unit = self._binding.units[device_id]
        elif device_id in self._binding.by_base:
            copies = self._binding.by_base[device_id]
            avail = [cid for cid in copies if cid not in self._placed_units]
            if not avail:
                raise DuplicateDeviceError(
                    f"All m={len(copies)} copies of device {device_id!r} have already been placed ({list(copies)}).",
                    details={"device": device_id, "m": len(copies)},
                    hint="Each multiplier copy must be placed exactly once.",
                )
            unit = self._binding.units[avail[0]]
        else:
            # Delegate to get a clean close-match error
            self._binding.resolve_unit_for_query(device_id)
            raise AssertionError("unreachable")

        if unit.unit_id in self._placed_units:
            extra = ""
            if unit.m_total > 1:
                rem = [c for c in self._binding.by_base[unit.base_name] if c not in self._placed_units]
                extra = f" Remaining unplaced copies of {unit.base_name!r}: {rem}."
            raise DuplicateDeviceError(
                f"Device {unit.unit_id!r} has already been placed.{extra}",
                details={"device": unit.unit_id},
                hint="Every task device must be placed exactly once.",
            )

        if unit.is_fet:
            return self.row(
                [unit.unit_id],
                x,
                y,
                guard=guard,
                rotation=rotation,
                mirror=mirror,
                flip=flip,
                start_net=start_net,
                anchor=anchor,
                **opts,
            )

        # Passive / non-FET device
        if start_net is not None:
            self._binding.validate_net(start_net, context="start_net")
            if start_net not in (unit.terminals.get("P"), unit.terminals.get("N")):
                raise WrongConnectionError(
                    f"Invalid start_net={short_repr(start_net)} for passive {unit.unit_id!r}: "
                    f"net is not connected to P or N in the task netlist.",
                    details={"device": unit.unit_id, "start_net": short_repr(start_net)},
                    hint="Use flip=True to swap P/N, or omit start_net.",
                )
            flip = start_net == unit.terminals.get("N") and start_net != unit.terminals.get("P")

        self._validate_options(unit.kind, unit.unit_id, unit, opts)
        pcell_name, params = self._backend.map_device_to_pcell(
            unit.to_public_dict(), guard=guard, options=opts
        )
        if anchor != "origin":
            _, cell = self._backend.make_pcell(pcell_name, params)
            bb = cell.bbox().transformed(self._transform(0, 0, rotation, mirror))
            dbu = self._backend.dbu_um
            local_bbox = tuple(v * dbu for v in (bb.left, bb.bottom, bb.right, bb.top))
            ox, oy = self._resolve_anchor(x, y, anchor, local_bbox)
        else:
            ox, oy = self._check_coord(x, "x"), self._check_coord(y, "y")

        nets = dict(unit.terminals)
        if flip and "P" in nets and "N" in nets:
            nets["P"], nets["N"] = nets["N"], nets["P"]

        pins, bbox = self._instantiate_pcell(
            pcell_name,
            params,
            ox,
            oy,
            nets,
            rotation=rotation,
            mirror=mirror,
            device_label=unit.unit_id,
        )
        handle = PlacedDevice(
            device_id=unit.unit_id,
            kind=unit.kind,
            bbox=bbox,
            pins=pins,
            parameters=dict(params),
            rotation=rotation,
            mirror=mirror,
            flip=flip,
        )
        self._placed_units.add(unit.unit_id)
        self._placed_handles[unit.unit_id] = handle
        return handle

    # ------------------------------------------------------------------
    # Guards, bounds, floorplan, external pins, rails, pin-access query
    # ------------------------------------------------------------------
    def _extract_bbox(self, item: Any, *, check_grid: bool = False) -> tuple[float, float, float, float]:
        if hasattr(item, "bbox"):
            b = item.bbox
        elif isinstance(item, (tuple, list)) and len(item) == 4:
            b = tuple(item)
        else:
            raise ValueError(
                f"Expected a placed device/row handle or 4-tuple bbox (x0,y0,x1,y1), got {type(item).__name__}: {item!r}."
            )
        vals = []
        for idx, (cname, raw_v) in enumerate(zip(("x0", "y0", "x1", "y1"), b)):
            if check_grid:
                vals.append(self._check_coord(raw_v, f"bounds.{cname}"))
            else:
                # Always enforce finite & +/-coord_limit_um bounds (F3)
                self.snap(raw_v)
                vals.append(float(raw_v))
        if vals[2] < vals[0] or vals[3] < vals[1]:
            raise ValueError(f"Invalid bbox {tuple(vals)!r}: x1 < x0 or y1 < y0.")
        return (vals[0], vals[1], vals[2], vals[3])

    def bounds(self, items: list[Any] | tuple[Any, ...]) -> tuple[float, float, float, float]:
        """Return union bbox (x0,y0,x1,y1) of placed handles and/or bbox tuples."""
        if not items:
            raise ValueError("c.bounds(items) requires a non-empty sequence of handles or bboxes.")
        boxes = [self._extract_bbox(it) for it in items]
        return (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )

    def placement_bounds(self) -> tuple[float, float, float, float]:
        """Current all-layer physical bounds, including guards, passives, rails and pads."""
        b = self.top.bbox()
        if b.empty():
            return (0.0, 0.0, 0.0, 0.0)
        dbu = self._backend.dbu_um
        return tuple(v * dbu for v in (b.left, b.bottom, b.right, b.top))

    def _core_placement_bounds(self) -> tuple[float, float, float, float]:
        """Union bbox of placed devices and guard rings (excluding outer power buses)."""
        boxes: list[tuple[float, float, float, float]] = []
        seen_ids: set[int] = set()
        for h in list(self._placed_handles.values()) + list(self._guards):
            if id(h) not in seen_ids:
                seen_ids.add(id(h))
                boxes.append(h.bbox)
        if not boxes:
            return self.placement_bounds()
        return (
            self.snap(min(b[0] for b in boxes)),
            self.snap(min(b[1] for b in boxes)),
            self.snap(max(b[2] for b in boxes)),
            self.snap(max(b[3] for b in boxes)),
        )

    def align_block(
        self,
        ref_items: Any,
        *,
        side: str = "right",
        gap: float = 1.2,
        align: str = "min",
        target_bbox: Any = None,
    ) -> tuple[float, float]:
        """Return snapped anchor (x, y) positioned relative to ref_items (TSUMIKI API v1.0).

        Args:
            ref_items: Placed handle, 4-tuple bbox, or non-empty sequence of handles/bboxes.
            side: 'right', 'left', 'top', or 'bottom'.
            gap: Separation in um (>= 0, on manufacturing grid).
            align: Cross-axis alignment: 'min' (default), 'center', or 'max'.
            target_bbox: Optional target footprint/handle (x0,y0,x1,y1); when provided,
                computes the exact anchor='ll' origin for all four sides & alignments.
        """
        if side not in ("right", "left", "top", "bottom"):
            raise InvalidOptionError(
                f"align_block side must be 'right', 'left', 'top', or 'bottom', got {short_repr(side)}.",
                details={"option": "side", "value": short_repr(side)},
                hint="Pass side='right', 'left', 'top', or 'bottom'.",
            )
        if align not in ("min", "center", "max"):
            raise InvalidOptionError(
                f"align_block align must be 'min', 'center', or 'max', got {short_repr(align)}.",
                details={"option": "align", "value": short_repr(align)},
                hint="Pass align='min', 'center', or 'max'.",
            )
        gap_v = self._check_coord(gap, "gap")
        if gap_v < 0.0:
            raise InvalidOptionError(
                f"align_block gap must be >= 0, got {gap_v}.",
                details={"option": "gap", "value": gap_v},
                hint="Pass a non-negative gap in um (e.g. gap=1.2).",
            )
        if hasattr(ref_items, "bbox") or (
            isinstance(ref_items, (tuple, list))
            and len(ref_items) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in ref_items)
        ):
            rx0, ry0, rx1, ry1 = self._extract_bbox(ref_items)
        else:
            rx0, ry0, rx1, ry1 = self.bounds(ref_items)

        tw = th = 0.0
        if target_bbox is not None:
            tx0, ty0, tx1, ty1 = self._extract_bbox(target_bbox)
            tw, th = tx1 - tx0, ty1 - ty0

        if side in ("right", "left"):
            x = rx1 + gap_v if side == "right" else rx0 - gap_v - tw
            if align == "min":
                y = ry0
            elif align == "center":
                y = (ry0 + ry1) / 2.0 - th / 2.0
            else:
                y = ry1 - th
        else:
            y = ry1 + gap_v if side == "top" else ry0 - gap_v - th
            if align == "min":
                x = rx0
            elif align == "center":
                x = (rx0 + rx1) / 2.0 - tw / 2.0
            else:
                x = rx1 - tw
        return (self.snap(x), self.snap(y))

    def floorplan(
        self, items: list[Any] | tuple[Any, ...], columns: int = 3, gap: float = 0.7
    ) -> list[tuple[float, float]]:
        """Pack bboxes into a simple grid; caller supplies order, transforms and matching."""
        if not isinstance(columns, int) or isinstance(columns, bool) or columns < 1:
            raise ValueError(f"floorplan columns must be a positive integer, got {columns!r}.")
        gap = self._check_coord(gap, "gap")
        if gap < 0:
            raise ValueError(f"floorplan gap must be >= 0, got {gap}.")
        boxes = [self._extract_bbox(it) for it in items]
        result: list[tuple[float, float]] = []
        y = 0.0
        for start in range(0, len(boxes), columns):
            x = 0.0
            row_boxes = boxes[start : start + columns]
            height = max(v[3] - v[1] for v in row_boxes)
            for b in row_boxes:
                result.append((self.snap(x - b[0]), self.snap(y - b[1])))
                x += b[2] - b[0] + gap
            y += height + gap
        return result

    def shared_guard(
        self,
        kind: str,
        body: str,
        bounds: Any,
        margin: float | None = None,
        grw: float | None = None,
    ) -> PlacedDevice:
        """Wrap native guard-ring PCell around a bbox or list of placed handles."""
        if self._prepared:
            raise ValueError("Place guard rings before routing.")
        if kind not in ("nfet", "pfet"):
            raise ValueError(f"shared_guard kind must be 'nfet' or 'pfet', got {kind!r}.")
        self._binding.validate_net(body, context="shared_guard body")

        # Accept either a 4-tuple bbox or a list of placed handles (check explicit handles first)
        if isinstance(bounds, (list, tuple)) and len(bounds) > 0 and hasattr(bounds[0], "bbox"):
            for h in bounds:
                if hasattr(h, "kind") and h.kind in ("nfet", "pfet") and h.kind != kind:
                    raise WrongConnectionError(
                        f"Cannot enclose {h.kind!r} handle ({getattr(h, 'devices', getattr(h, 'device_id', '?'))}) "
                        f"inside a {kind!r} shared_guard.",
                        hint="Use separate shared_guard calls per device polarity (nfet vs pfet) and body net.",
                    )
                if hasattr(h, "devices"):
                    for uid in h.devices:
                        ub = self._binding.units[uid].body
                        if ub is not None and ub != body:
                            raise WrongConnectionError(
                                f"Device {uid!r} has body net {ub!r}, which does not match shared_guard body {body!r}.",
                                hint=f"Enclose {uid!r} in a shared_guard with body={ub!r}.",
                            )
                elif hasattr(h, "device_id") and h.device_id in self._binding.units:
                    ub = self._binding.units[h.device_id].body
                    if ub is not None and ub != body:
                        raise WrongConnectionError(
                            f"Device {h.device_id!r} has body net {ub!r}, which does not match shared_guard body {body!r}.",
                            hint=f"Enclose {h.device_id!r} in a shared_guard with body={ub!r}.",
                        )
            x0, y0, x1, y1 = self.bounds(bounds)
        else:
            x0, y0, x1, y1 = self._extract_bbox(bounds, check_grid=True)

        # Validate body net matches at least one device of compatible polarity/substrate (R1: no netlist enumeration)
        compat_bodies = {
            u.body
            for u in self._binding.units.values()
            if u.body is not None and (u.kind == kind or (kind == "nfet" and u.kind == "res"))
        }
        if compat_bodies and body not in compat_bodies:
            raise WrongConnectionError(
                f"Guard ring ({kind!r}, body={body!r}) does not match any {kind} body net in the task netlist.",
                details={"kind": kind, "body": body},
                hint=f"Check the {kind} body net in the task prompt.",
            )

        gr_rules = self._tech["guard_rules"]
        raw_margin = gr_rules["default_margin_um"] if margin is None else margin
        raw_grw = gr_rules["default_grw_um"] if grw is None else grw
        if isinstance(raw_margin, bool) or not isinstance(raw_margin, (int, float)) or not math.isfinite(raw_margin):
            raise InvalidOptionError(
                f"shared_guard margin must be a finite number, got {short_repr(raw_margin)}.",
                details={"option": "margin", "value": short_repr(raw_margin)},
                hint="Pass a finite non-negative margin in um (e.g. margin=0.5).",
            )
        if isinstance(raw_grw, bool) or not isinstance(raw_grw, (int, float)) or not math.isfinite(raw_grw):
            raise InvalidOptionError(
                f"shared_guard grw must be a finite number, got {short_repr(raw_grw)}.",
                details={"option": "grw", "value": short_repr(raw_grw)},
                hint="Pass a finite positive guard-ring width in um (e.g. grw=0.3).",
            )
        margin_v = float(raw_margin)
        grw_v = float(raw_grw)
        mlo, mhi = gr_rules.get("margin_range_um", [0.0, 50.0])
        glo, ghi = gr_rules.get("grw_range_um", [0.1, 20.0])
        if not (float(mlo) <= margin_v <= float(mhi)):
            raise InvalidOptionError(
                f"shared_guard margin={margin_v} um is out of valid range [{mlo}, {mhi}] um.",
                details={"option": "margin", "value": margin_v, "range": [mlo, mhi]},
                hint=f"Pass margin within [{mlo}, {mhi}] um.",
            )
        if not (float(glo) <= grw_v <= float(ghi)):
            raise InvalidOptionError(
                f"shared_guard grw={grw_v} um is out of valid range [{glo}, {ghi}] um.",
                details={"option": "grw", "value": grw_v, "range": [glo, ghi]},
                hint=f"Pass grw within [{glo}, {ghi}] um.",
            )
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"shared_guard bounds must have positive width and height, got {(x0, y0, x1, y1)}.")
        # Check outer coordinates stay within +/-coord_limit_um (F3)
        self.snap(x0 - margin_v)
        self.snap(y0 - margin_v)
        self.snap(x1 + margin_v)
        self.snap(y1 + margin_v)

        pcell_name, params, well_ext = self._backend.shared_guard_params(
            kind, x1 - x0 + 2 * margin_v, y1 - y0 + 2 * margin_v, grw_v
        )
        gx, gy = self.snap(x0 - margin_v), self.snap(y0 - margin_v)
        guard_tag = f"guard_{kind}_{body}_{len(self._guards)}"
        pins, bbox = self._instantiate_pcell(
            pcell_name,
            params,
            gx,
            gy,
            {"B": body},
            device_label=guard_tag,
        )
        if well_ext:
            ext = float(well_ext["extension_um"])
            wly = well_ext["layer"]
            self.top.shapes(self.ly.layer(wly[0], wly[1])).insert(
                k.Box(
                    round((bbox[0] - ext) * 1000),
                    round((bbox[1] - ext) * 1000),
                    round((bbox[2] + ext) * 1000),
                    round((bbox[3] + ext) * 1000),
                )
            )

        # TSUMIKI API v1.0: Register 3-6 distributed multi-point body-tie tap ports along the guard-ring
        # perimeter so the L1 router stitches the NWELL/PSUB guard ring to VDD/VSS at multiple
        # low-resistance points instead of a single corner tap.
        old = pins["B"]
        bx0 = min(b[0] for b in old.boxes)
        by0 = min(b[1] for b in old.boxes)
        bx1 = max(b[2] for b in old.boxes)
        by1 = max(b[3] for b in old.boxes)
        inset = self.snap(min(max(0.15, grw_v / 2.0), (bx1 - bx0) / 4.0, (by1 - by0) / 4.0))
        xl, xr = bx0 + inset, bx1 - inset
        yb, yt = by0 + inset, by1 - inset
        xm, ym = (xl + xr) / 2.0, (yb + yt) / 2.0
        rw, rh = max(0.0, xr - xl), max(0.0, yt - yb)
        ring_polys = [
            k.Polygon([k.Point(round(a * 1000), round(b * 1000)) for a, b in poly])
            for poly in old.polygons
        ]
        # Precompute foreign metal regions for strict DRC-safe multi-point tap placement
        foreign_m1 = k.Region()
        foreign_m2 = k.Region()
        for (other, lev), reg in self._lower_metal.items():
            if other != body:
                if lev == 1:
                    foreign_m1 += reg
                elif lev == 2:
                    foreign_m2 += reg
        foreign_m1 = foreign_m1.merged()
        foreign_m2 = foreign_m2.merged()
        foreign_m3 = k.Region()
        for (other, lev), reg in list(self._fixed.items()) + list(self._reserved.items()):
            if other != body and lev == 3:
                foreign_m3 += reg
        foreign_m3 = foreign_m3.merged()
        lm_sp_nm = round(float(self._tech["lower_metal"]["min_space_um"]) * 1000)

        def _tap_point_clear(cx: float, cy: float, *, strict_pad: bool = True) -> bool:
            pt = k.Point(round(cx * 1000), round(cy * 1000))
            if not any(rp.inside(pt) for rp in ring_polys):
                return False
            for p in self.ports:
                if p.net == body:
                    continue
                px, py = self._escapes.get(id(p), (p.x, p.y))
                dx = max(0.0, abs(cx - px) - (0.80 if strict_pad else 0.60))
                dy = max(0.0, abs(cy - py) - (0.65 if strict_pad else 0.40))
                if math.hypot(dx, dy) < (0.35 if strict_pad else 0.30) - 1e-6:
                    return False
            cx_nm, cy_nm = round(cx * 1000), round(cy * 1000)
            v12_reg = k.Region(k.Box(cx_nm - 165, cy_nm - 165, cx_nm + 165, cy_nm + 165))
            if not foreign_m1.is_empty():
                if not (foreign_m1 & v12_reg).is_empty() or not foreign_m1.separation_check(
                    v12_reg, lm_sp_nm, False, k.Region.Euclidian
                ).is_empty():
                    return False
            if not foreign_m2.is_empty():
                if not (foreign_m2 & v12_reg).is_empty() or not foreign_m2.separation_check(
                    v12_reg, lm_sp_nm, False, k.Region.Euclidian
                ).is_empty():
                    return False
            if strict_pad and not foreign_m3.is_empty():
                m3_pad = k.Region(k.Box(cx_nm - 305, cy_nm - 305, cx_nm + 305, cy_nm + 305))
                if not (foreign_m3 & m3_pad).is_empty() or not foreign_m3.separation_check(
                    m3_pad, 310, False, k.Region.Euclidian
                ).is_empty():
                    return False
            return True

        targets = [self._escapes.get(id(p), (p.x, p.y)) for p in self.ports if p.net == body and p is not old]
        y_rail = yt if kind == "pfet" else yb
        y_in = yb if kind == "pfet" else yt

        # 1. Pick primary tap port `pins["B"]` (nearest clear ring point to body targets, or rail-side center)
        prim_pt: tuple[float, float] | None = None
        if targets:
            xx = [xl, xm, xr]
            yy = [yb, ym, yt]
            p_cands = [(x, y) for x in xx for y in yy if x != xm or y != ym]
            for tx, ty in targets:
                p_cands.extend(
                    [
                        (max(xl, min(tx, xr)), yb),
                        (max(xl, min(tx, xr)), yt),
                        (xl, max(yb, min(ty, yt))),
                        (xr, max(yb, min(ty, yt))),
                    ]
                )
            valid = []
            for cx, cy in p_cands:
                cx, cy = self.snap(cx), self.snap(cy)
                if _tap_point_clear(cx, cy, strict_pad=False):
                    valid.append((min(abs(cx - a) + abs(cy - b) for a, b in targets), cx, cy))
            if valid:
                _, nx, ny = min(valid)
                prim_pt = (nx, ny)
        if prim_pt is None:
            for cx, cy in [(xm, y_rail), (xl, y_rail), (xr, y_rail), (xm, y_in), (xl, yb)]:
                cx, cy = self.snap(cx), self.snap(cy)
                if _tap_point_clear(cx, cy, strict_pad=False):
                    prim_pt = (cx, cy)
                    break

        selected_taps: list[tuple[float, float]] = []
        if prim_pt is not None:
            new_p = Port(old.net, prim_pt[0], prim_pt[1], old.layer, old.boxes, old.polygons, old.device, old.terminal)
            pins["B"] = new_p
            self.ports = [new_p if p is old else p for p in self.ports]
            selected_taps.append(prim_pt)
        else:
            selected_taps.append((old.x, old.y))

        # 2. Add distributed secondary multi-point body-tie taps (3-6 total per guard ring)
        perim = 2.0 * (rw + rh)
        target_taps = 6 if perim >= 40.0 else (5 if perim >= 28.0 else (4 if perim >= 18.0 else 3))
        min_tap_sep = min(2.4, max(1.5, rw / 4.0))
        edge_pad = min(0.7, rw * 0.12) if rw >= 4.0 else 0.0
        dist_cands: list[tuple[float, float]] = [
            # Rail-facing edge: left, center, right (+ quarters on wide rings)
            (xl + edge_pad, y_rail),
            (xm, y_rail),
            (xr - edge_pad, y_rail),
        ]
        if rw >= 12.0:
            dist_cands.extend([(xl + 0.25 * rw, y_rail), (xl + 0.75 * rw, y_rail)])
        # Opposite (interior) edge: center, left, right
        dist_cands.extend([(xm, y_in), (xl + edge_pad, y_in), (xr - edge_pad, y_in)])
        # Left/right edge midpoints if ring is tall enough
        if rh >= 3.0:
            dist_cands.extend([(xl, ym), (xr, ym)])
        # Outer corners as final fallback
        dist_cands.extend([(xl, y_rail), (xr, y_rail), (xl, y_in), (xr, y_in)])

        same_net_non_guard = [
            self._escapes.get(id(p), (p.x, p.y))
            for p in self.ports
            if p.net == body and p is not pins["B"]
        ]
        pitch_tr = float(self._tech["routing"]["track_pitch_um"])
        ref_x, ref_y = selected_taps[0]
        for raw_cx, raw_cy in dist_cands:
            if len(selected_taps) >= target_taps:
                break
            # Snap secondary taps onto the 0.70 um routing track phase of the primary tap
            # so multi-point taps align cleanly with vertical/horizontal drops without bloating A* grid lines.
            if abs(raw_cy - y_rail) < 1e-6 or abs(raw_cy - y_in) < 1e-6:
                aligned_x = ref_x + round((raw_cx - ref_x) / pitch_tr) * pitch_tr
                if xl + 1e-6 <= aligned_x <= xr - 1e-6:
                    raw_cx = aligned_x
            elif abs(raw_cx - xl) < 1e-6 or abs(raw_cx - xr) < 1e-6:
                aligned_y = ref_y + round((raw_cy - ref_y) / pitch_tr) * pitch_tr
                if yb + 1e-6 <= aligned_y <= yt - 1e-6:
                    raw_cy = aligned_y
            cx, cy = self.snap(raw_cx), self.snap(raw_cy)
            if any(math.hypot(cx - sx, cy - sy) < min_tap_sep - 1e-6 for sx, sy in selected_taps):
                continue
            if any(abs(cx - sx) < 1.15 and abs(cy - sy) < 1.15 for sx, sy in same_net_non_guard):
                continue
            if not _tap_point_clear(cx, cy, strict_pad=True):
                continue
            tname = f"B_{len(selected_taps)}"
            tp = Port(old.net, cx, cy, old.layer, old.boxes, old.polygons, old.device, tname)
            pins[tname] = tp
            self.ports.append(tp)
            selected_taps.append((cx, cy))

        inst = PlacedDevice(
            device_id=guard_tag,
            kind=f"guard_{kind}",
            bbox=bbox,
            pins=pins,
            parameters=dict(params),
        )
        self._guards.append(inst)
        return inst

    def external_pin(self, net: str, x: float, y: float, layer: int = 3) -> Port:
        """Place a physical pad and router endpoint; harness alone emits its label."""
        if self._prepared:
            raise ValueError("Place external pins before routing.")
        self._binding.validate_net(net, context="external_pin net")
        allowed_layers = self._tech["pin_and_rail"]["external_pin_layers"]
        if layer not in allowed_layers or isinstance(layer, bool):
            raise ValueError(f"External pin layer must be in {allowed_layers}, got {layer!r}.")
        if net in self._external_pins:
            raise ValueError(f"Duplicate external_pin for net {net!r}: at most one explicit external pin per net.")
        if not any(p.net == net for p in self.ports):
            raise WrongConnectionError(
                f"External pin for net {net!r} has no placed device terminal yet.",
                details={"net": net},
                hint=f"Place at least one device connected to {net!r} before calling c.external_pin({net!r}, ...).",
            )
        px, py = self._check_coord(x, "x"), self._check_coord(y, "y")
        p = Port(net, px, py, layer, device=f"ext_pin:{net}", terminal="PIN")
        pw, ph = self._tech["pin_and_rail"]["external_pin_size_um"]
        self._pad(net, layer, p.x, p.y, w=float(pw), h=float(ph), owner=f"ext_pin:{net}")
        self.ports.append(p)
        self._external_pins[net] = p
        return p

    def floorplan_rail(
        self, net: str, x0: float, y0: float, x1: float, y1: float, width: float = 1.0, layer: int = 4
    ) -> tuple[Port, Port]:
        """Place a straight physical M3/M4 rail; deterministic routing connects terminals."""
        if self._prepared:
            raise ValueError("Place floorplan rails before routing.")
        self._binding.validate_net(net, context="floorplan_rail net")
        allowed_layers = self._tech["pin_and_rail"]["rail_layers"]
        if layer not in allowed_layers or isinstance(layer, bool):
            raise ValueError(f"Rail layer must be in {allowed_layers}, got {layer!r}.")
        x0 = self._check_coord(x0, "x0")
        y0 = self._check_coord(y0, "y0")
        x1 = self._check_coord(x1, "x1")
        y1 = self._check_coord(y1, "y1")
        width = self._check_coord(width, "width")
        wlo, whi = self._tech["pin_and_rail"]["rail_width_range_um"]
        if not wlo <= width <= whi or (x0 != x1 and y0 != y1) or (x0 == x1 and y0 == y1):
            raise ValueError(
                f"floorplan_rail requires a straight horizontal or vertical segment with width in [{wlo}, {whi}] um; "
                f"got ({x0},{y0})->({x1},{y1}), width={width}."
            )
        if not any(p.net == net for p in self.ports):
            raise WrongConnectionError(
                f"Floorplan rail for net {net!r} has no placed device terminal yet.",
                details={"net": net},
                hint=f"Place devices connected to {net!r} before calling c.floorplan_rail({net!r}, ...).",
            )
        b = k.Box(
            round((min(x0, x1) - width / 2.0) * 1000),
            round((min(y0, y1) - width / 2.0) * 1000),
            round((max(x0, x1) + width / 2.0) * 1000),
            round((max(y0, y1) + width / 2.0) * 1000),
        )
        self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(layer))).insert(b)
        self._record_fixed(net, layer, k.Region(b), f"rail:{net}")
        if width >= 1.45:
            self._wide_metal_nets[layer].add(net)
        if net not in self._floorplan_rails:
            self._floorplan_rails.append(net)
        a = Port(net, x0, y0, layer, device=f"rail:{net}", terminal="A")
        z = Port(net, x1, y1, layer, device=f"rail:{net}", terminal="B")
        self.ports[0:0] = [a, z]
        return a, z

    def net_rule(
        self, net: str, *, width: float = 0.6, via_size: float | None = None
    ) -> dict[str, float]:
        """Set per-net non-default routing width (M3/M4) and multi-cut via array size (API v2.2).

        Example:
            c.net_rule('VDD', width=1.0, via_size=1.0)  # 1.0 um wide M3/M4 + 2x2 (4-cut) via arrays
            c.net_rule('VSS', width=1.0, via_size=1.0)
            c.net_rule('OUT', width=0.6, via_size=0.8)  # 0.6 um wide signal + 2x2 via arrays where clear
        """
        if self._prepared:
            raise ValueError("Set net rules before routing.")
        self._binding.validate_net(net, context="net_rule net")
        w = self._check_coord(width, "width")
        if not 0.30 - 1e-9 <= w <= 3.0 + 1e-9:
            raise ValueError(f"net_rule width must be in [0.30, 3.0] um, got {w}.")
        if via_size is None:
            vsz = self.snap(min(max(0.38, w), 1.5)) if w >= 0.60 - 1e-9 else 0.38
        else:
            vsz = self._check_coord(via_size, "via_size")
            if not 0.38 - 1e-9 <= vsz <= 2.0 + 1e-9:
                raise ValueError(f"net_rule via_size must be in [0.38, 2.0] um, got {vsz}.")
        rule = {"width": float(w), "via_size": float(vsz)}
        self._net_rules[net] = rule
        return dict(rule)

    def diff_pair(
        self,
        net_p: str,
        net_n: str,
        *,
        axis: float | None = None,
        spacing: float | None = None,
        shield: str | bool | None = True,
    ) -> dict[str, Any]:
        """Register a differential net pair for symmetric matched-track routing + auto flanking shields (TSUMIKI API v1.0)."""
        if self._prepared:
            raise ValueError("Register diff_pair before routing.")
        self._binding.validate_net(net_p, context="diff_pair net_p")
        self._binding.validate_net(net_n, context="diff_pair net_n")
        if net_p == net_n:
            raise ValueError(f"diff_pair requires two distinct nets, got net_p=net_n={net_p!r}.")
        ax_val = None if axis is None else self._check_coord(axis, "axis")
        sp_val = None
        if spacing is not None:
            sp_val = self._check_coord(spacing, "spacing")
            if not 0.60 - 1e-9 <= sp_val <= 10.0 + 1e-9:
                raise InvalidOptionError(
                    f"diff_pair spacing must be in [0.60, 10.0] um, got {sp_val}.",
                    details={"option": "spacing", "value": sp_val},
                    hint="Pass spacing >= 0.60 um (default 1.00 um).",
                )
        if shield is not None and not isinstance(shield, bool):
            if not isinstance(shield, str):
                raise InvalidOptionError(
                    f"diff_pair shield must be a bool, net name string, or None; got {short_repr(shield)}.",
                    details={"option": "shield", "value": short_repr(shield)},
                    hint="Pass shield=True (auto VSS), shield=False, or a shield net name like 'VSS'.",
                )
            self._binding.validate_net(shield, context="diff_pair shield")
            if shield in (net_p, net_n):
                raise ValueError(f"diff_pair shield net {shield!r} cannot equal net_p or net_n.")
        for existing in self._diff_pairs:
            if {existing["net_p"], existing["net_n"]} == {net_p, net_n}:
                existing["axis"] = ax_val
                existing["spacing"] = sp_val
                existing["shield"] = shield
                return dict(existing)
            if net_p in (existing["net_p"], existing["net_n"]) or net_n in (existing["net_p"], existing["net_n"]):
                raise ValueError(
                    f"Differential net conflict: ({net_p!r}, {net_n!r}) overlaps existing pair "
                    f"({existing['net_p']!r}, {existing['net_n']!r})."
                )
        rec = {"net_p": net_p, "net_n": net_n, "axis": ax_val, "spacing": sp_val, "shield": shield}
        self._diff_pairs.append(rec)
        self._diff_pair_map[net_p] = rec
        self._diff_pair_map[net_n] = rec
        return dict(rec)

    def shield_net(
        self,
        net: str,
        shield: str = "VSS",
        *,
        gap: float | None = None,
        width: float | None = None,
    ) -> dict[str, Any]:
        """Register a sensitive analog net to receive stitched flanking shield wires (TSUMIKI API v1.0).

        When `width` is omitted, defaults to 0.60 um for power/ground shields (preserving
        power_wide_ok >= 0.60 um) and 0.30 um for non-power reference shields.
        """
        if self._prepared:
            raise ValueError("Register shield_net before routing.")
        self._binding.validate_net(net, context="shield_net net")
        self._binding.validate_net(shield, context="shield_net shield")
        if net == shield:
            raise ValueError(f"shield_net cannot shield {net!r} with itself.")
        if width is None:
            w_val = 0.60 if self._is_power_net(shield) else 0.30
        else:
            w_val = self._check_coord(width, "width")
            if not 0.30 - 1e-9 <= w_val <= 1.20 + 1e-9:
                raise InvalidOptionError(
                    f"shield_net width must be in [0.30, 1.20] um, got {w_val}.",
                    details={"option": "width", "value": w_val},
                    hint="Pass width in [0.30, 1.20] um (default 0.60 um for VDD/VSS, 0.30 um otherwise).",
                )
        gap_val = None
        if gap is not None:
            gap_val = self._check_coord(gap, "gap")
            if not 0.30 - 1e-9 <= gap_val <= 2.0 + 1e-9:
                raise InvalidOptionError(
                    f"shield_net gap must be in [0.30, 2.0] um, got {gap_val}.",
                    details={"option": "gap", "value": gap_val},
                    hint="Pass gap in [0.30, 2.0] um (default 0.35 um).",
                )
        rec = {"net": net, "shield": shield, "gap": gap_val, "width": float(w_val)}
        self._shield_nets[net] = rec
        return dict(rec)

    def power_bus(
        self,
        net: str,
        side: str = "top",
        *,
        width: float = 1.2,
        offset: float = 0.9,
        layer: int | None = None,
        via_size: float | None = None,
    ) -> tuple[Port, Port]:
        """Place a bold full-span edge power bus and apply wide drop + multi-cut via rules (TSUMIKI API v1.0)."""
        if self._prepared:
            raise ValueError("Place power_bus before routing.")
        self._binding.validate_net(net, context="power_bus net")
        if side not in ("top", "bottom", "left", "right"):
            raise InvalidOptionError(
                f"power_bus side must be 'top', 'bottom', 'left', or 'right', got {short_repr(side)}.",
                details={"option": "side", "value": short_repr(side)},
                hint="Pass side='top', 'bottom', 'left', or 'right'.",
            )
        eff_layer = (3 if side in ("top", "bottom") else 4) if layer is None else layer
        allowed_layers = self._tech["pin_and_rail"]["rail_layers"]
        if eff_layer not in allowed_layers or isinstance(eff_layer, bool):
            raise InvalidOptionError(
                f"power_bus layer must be in {allowed_layers}, got {short_repr(eff_layer)}.",
                details={"option": "layer", "value": short_repr(eff_layer)},
                hint="Pass layer=3 or layer=4 (or omit for automatic orthogonal M3/M4).",
            )
        w = self._check_coord(width, "width")
        if not 0.30 - 1e-9 <= w <= 10.0 + 1e-9:
            raise InvalidOptionError(
                f"power_bus width must be in [0.30, 10.0] um, got {w}.",
                details={"option": "width", "value": w},
                hint="Pass width in [0.30, 10.0] um (default 1.2 um).",
            )
        off = self._check_coord(offset, "offset")
        if not 0.35 - 1e-9 <= off <= 20.0 + 1e-9:
            raise InvalidOptionError(
                f"power_bus offset must be in [0.35, 20.0] um, got {off}.",
                details={"option": "offset", "value": off},
                hint="Pass offset >= 0.35 um (default 0.9 um).",
            )
        if via_size is None:
            vsz = self.snap(min(max(1.0, w), 1.4))
        else:
            vsz = self._check_coord(via_size, "via_size")
            if not 0.38 - 1e-9 <= vsz <= 2.0 + 1e-9:
                raise InvalidOptionError(
                    f"power_bus via_size must be in [0.38, 2.0] um, got {vsz}.",
                    details={"option": "via_size", "value": vsz},
                    hint="Pass via_size in [0.38, 2.0] um (default scales with width up to 1.4 um).",
                )
        if not self._placed_units:
            raise ValueError("Place devices before calling c.power_bus().")

        bx0, by0, bx1, by1 = self._core_placement_bounds()
        if bx1 - bx0 < 1.0:
            mid = self.snap((bx0 + bx1) / 2.0)
            bx0, bx1 = self.snap(mid - 0.5), self.snap(mid + 0.5)
        if by1 - by0 < 1.0:
            mid = self.snap((by0 + by1) / 2.0)
            by0, by1 = self.snap(mid - 0.5), self.snap(mid + 0.5)

        if side == "top":
            x0, x1 = bx0, bx1
            y0 = y1 = self.snap(by1 + off + w / 2.0)
            dx_n, dy_n = 0.0, 1.0
        elif side == "bottom":
            x0, x1 = bx0, bx1
            y0 = y1 = self.snap(by0 - off - w / 2.0)
            dx_n, dy_n = 0.0, -1.0
        elif side == "left":
            y0, y1 = by0, by1
            x0 = x1 = self.snap(bx0 - off - w / 2.0)
            dx_n, dy_n = -1.0, 0.0
        else:
            y0, y1 = by0, by1
            x0 = x1 = self.snap(bx1 + off + w / 2.0)
            dx_n, dy_n = 1.0, 0.0

        # Auto-nudge outward if any existing foreign metal/rail on eff_layer is within DRC keepout
        foreign = self._foreign_upper_regions(net, eff_layer)
        is_wide = w >= 1.45
        for _ in range(8):
            cand = k.Region(
                k.Box(
                    round((min(x0, x1) - w / 2.0) * 1000),
                    round((min(y0, y1) - w / 2.0) * 1000),
                    round((max(x0, x1) + w / 2.0) * 1000),
                    round((max(y0, y1) + w / 2.0) * 1000),
                )
            )
            if self._upper_region_clear(cand, net, eff_layer, is_wide=is_wide, foreign=foreign):
                break
            step = self.snap(w + 0.5)
            x0, x1 = self.snap(x0 + dx_n * step), self.snap(x1 + dx_n * step)
            y0, y1 = self.snap(y0 + dy_n * step), self.snap(y1 + dy_n * step)

        ports = self.floorplan_rail(net, x0, y0, x1, y1, width=w, layer=eff_layer)
        # TSUMIKI API v1.0: Lift internal power-drop width cap from 0.8 -> 1.4 um for thick drops & multi-cut vias
        drop_w = self.snap(min(w, 1.4) if w >= 0.8 - 1e-9 else max(0.65, w))
        prev = self._net_rules.get(net)
        if prev is not None:
            drop_w = max(prev["width"], drop_w)
            eff_vsz = max(prev["via_size"], vsz)
        else:
            eff_vsz = vsz
        self.net_rule(net, width=min(drop_w, 3.0), via_size=eff_vsz)
        self._power_buses.append(
            {"net": net, "side": side, "layer": eff_layer, "width": w, "coords": (x0, y0, x1, y1)}
        )
        return ports

    def power_ring(
        self,
        vdd: str | None = "VDD",
        vss: str | None = "VSS",
        *,
        width: float = 1.2,
        margin: float = 0.9,
        via_size: float | None = None,
        sides: int = 2,
    ) -> dict[str, Any]:
        """Place bold opposing wide top VDD + bottom VSS rails (or 4-sided interleaved ring) (TSUMIKI API v1.0)."""
        if self._prepared:
            raise ValueError("Place power_ring before routing.")
        if sides not in (2, 4) or isinstance(sides, bool):
            raise InvalidOptionError(
                f"power_ring sides must be 2 or 4, got {short_repr(sides)}.",
                details={"option": "sides", "value": short_repr(sides)},
                hint="Pass sides=2 (top VDD + bottom VSS) or sides=4 (interleaved 4-sided perimeter).",
            )
        if vdd is None and vss is None:
            raise ValueError("power_ring requires at least one of vdd or vss.")
        if vdd is not None and vss is not None and vdd == vss:
            raise ValueError(f"power_ring vdd and vss must be distinct nets, got {vdd!r}.")
        w = self._check_coord(width, "width")
        m = self._check_coord(margin, "margin")
        vsz = self.snap(min(max(1.0, w), 1.4)) if via_size is None else self._check_coord(via_size, "via_size")
        if not self._placed_units:
            raise ValueError("Place devices before calling c.power_ring().")

        res: dict[str, Any] = {"vdd": None, "vss": None, "sides": sides}
        if sides == 2:
            if vdd is not None:
                res["vdd"] = self.power_bus(vdd, side="top", width=w, offset=m, layer=3, via_size=vsz)
            if vss is not None:
                res["vss"] = self.power_bus(vss, side="bottom", width=w, offset=m, layer=3, via_size=vsz)
            return res

        # sides == 4: interleaved perimeter (VDD: top M3 + left M4; VSS: bottom M3 + right M4)
        # Corners overlap cleanly on M3/M4 for automatic multi-cut corner vias with zero net crossings.
        bx0, by0, bx1, by1 = self._core_placement_bounds()
        xl = self.snap(bx0 - m - w / 2.0)
        xr = self.snap(bx1 + m + w / 2.0)
        yb = self.snap(by0 - m - w / 2.0)
        yt = self.snap(by1 + m + w / 2.0)
        drop_w = self.snap(min(w, 1.4) if w >= 0.8 - 1e-9 else max(0.65, w))

        if vdd is not None:
            self._binding.validate_net(vdd, context="power_ring vdd")
            top_p = self.floorplan_rail(vdd, xl, yt, bx1, yt, width=w, layer=3)
            left_p = self.floorplan_rail(vdd, xl, by0, xl, yt, width=w, layer=4)
            prev = self._net_rules.get(vdd)
            self.net_rule(
                vdd,
                width=min(max(prev["width"], drop_w) if prev else drop_w, 3.0),
                via_size=max(prev["via_size"], vsz) if prev else vsz,
            )
            self._power_buses.append({"net": vdd, "side": "ring4", "layer": 3, "width": w})
            res["vdd"] = (top_p, left_p)
        if vss is not None:
            self._binding.validate_net(vss, context="power_ring vss")
            bot_p = self.floorplan_rail(vss, bx0, yb, xr, yb, width=w, layer=3)
            right_p = self.floorplan_rail(vss, xr, yb, xr, by1, width=w, layer=4)
            prev = self._net_rules.get(vss)
            self.net_rule(
                vss,
                width=min(max(prev["width"], drop_w) if prev else drop_w, 3.0),
                via_size=max(prev["via_size"], vsz) if prev else vsz,
            )
            self._power_buses.append({"net": vss, "side": "ring4", "layer": 3, "width": w})
            res["vss"] = (bot_p, right_p)
        return res

    def pin_access(self, target: str | PlacedDevice | PlacedRow | Port, terminal: str | None = None) -> dict[str, Any]:
        """Query legal via/access positions and exact blocking geometry for a placed device terminal.

        Returns a dict containing 'status' ('ok'|'blocked'|'li_only'), 'summary' (concise
        one-line string), 'legal_via12', 'legal_access_m3', 'legal_via34', and 'blockers'.
        Intended for in-program spacing checks or concise print(acc['summary']) on failure (F6).
        """
        if isinstance(target, Port):
            return inspect_pin_access(self, target)
        handle = self.get(target) if isinstance(target, str) else target
        if not isinstance(handle, (PlacedDevice, PlacedRow)):
            raise ValueError(
                f"c.pin_access() expects a device ID, placed handle, or Port; got {type(target).__name__}."
            )
        dev_name = target if isinstance(target, str) else getattr(handle, "device_id", "device")
        if terminal is not None:
            # Resolve device-specific logical terminal ('G', 'D', 'S', 'B') on multi-device rows too
            if (
                isinstance(target, str)
                and isinstance(handle, PlacedRow)
                and terminal in ("G", "D", "S", "B")
                and handle._device_term_map
                and target in handle._device_term_map
            ):
                entry = handle._device_term_map[target].get(terminal)
                if isinstance(entry, Port):
                    return inspect_pin_access(self, entry, device_id=dev_name, terminal=terminal)
                if isinstance(entry, list) and entry:
                    reports = [inspect_pin_access(self, p, device_id=dev_name, terminal=p.terminal or terminal) for p in entry]
                    blocked = [r for r in reports if r["status"] != "ok"]
                    return blocked[0] if blocked else reports[0]
            port = handle.terminal(terminal)
            return inspect_pin_access(self, port, device_id=dev_name, terminal=terminal)
        return {
            tname: inspect_pin_access(self, port, device_id=dev_name, terminal=tname)
            for tname, port in handle.pins.items()
        }

    def validate_complete(self) -> None:
        """Verify that every device/copy in the task netlist has been placed exactly once."""
        missing = self._unplaced_device_ids()
        if missing:
            specs = [
                f"{uid} ({self._binding.units[uid].kind}, nf={self._binding.units[uid].nf})"
                for uid in missing
            ]
            raise MissingDeviceError(
                f"Incomplete layout: {len(missing)} task device(s) not placed: {specs}.",
                details={"missing_devices": missing, "placed_devices": self._placed_device_ids()},
                hint=f"Place every remaining device using c.place() or c.row(): {missing}.",
            )

    # ------------------------------------------------------------------
    # Via / Local-access preparation & Routing (API24-equivalent geometry + v2 diagnostics)
    # ------------------------------------------------------------------
    def _pad(self, net: str, lev: int, x: float, y: float, w: float = 0.6, h: float = 0.4, owner: str | None = None):
        b = k.Box(
            round((x - w / 2.0) * 1000),
            round((y - h / 2.0) * 1000),
            round((x + w / 2.0) * 1000),
            round((y + h / 2.0) * 1000),
        )
        self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(b)
        self._record_fixed(net, lev, k.Region(b), owner or f"pad:{net}")

    @staticmethod
    def _split_wide_region(r: k.Region) -> tuple[k.Region, k.Region]:
        """Split a metal region into (narrow_part, wide_part) at SKY130's 1.5 um wide-metal rule."""
        rm = r.merged()
        if rm.is_empty():
            return k.Region(), k.Region()
        wide = (rm.sized(-745).sized(745) & rm).merged()
        if wide.is_empty():
            return rm, k.Region()
        return (rm - wide).merged(), wide

    def _foreign_upper_regions(self, net: str, lev: int, *, post_route: bool = False) -> tuple[k.Region, k.Region]:
        """Return (normal_foreign, wide_foreign) metal regions on M3/M4 for DRC-exact clearance.

        When `post_route=True` (after all nets are routed), excludes pre-route `via34_reserve`
        placeholders while keeping all physical `_fixed` metal and physical `_mim_reserved` keepouts.
        """
        norm = k.Region()
        wide = k.Region()
        wide_nets = self._wide_metal_nets.get(lev, set())
        res_src = self._mim_reserved if post_route else self._reserved
        for (other, l), r in list(self._fixed.items()) + list(res_src.items()):
            if l == lev and other != net:
                if other in wide_nets:
                    rn, rw = self._split_wide_region(r)
                    norm += rn
                    wide += rw
                else:
                    norm += r
        return norm.merged(), wide.merged()

    def _upper_region_clear(
        self,
        reg: k.Region,
        net: str,
        lev: int,
        is_wide: bool = False,
        *,
        foreign: tuple[k.Region, k.Region] | None = None,
    ) -> bool:
        norm, wide = self._foreign_upper_regions(net, lev) if foreign is None else foreign
        sp_norm = 405 if is_wide else 305
        if not norm.is_empty():
            if not (norm & reg).is_empty() or not norm.separation_check(reg, sp_norm, False, k.Region.Euclidian).is_empty():
                return False
        if not wide.is_empty():
            if not (wide & reg).is_empty() or not wide.separation_check(reg, 405, False, k.Region.Euclidian).is_empty():
                return False
        return True

    def _record_via_cut_centers(self, registry: dict[str, list[tuple[float, float]]], net: str, src: k.Layout, cell: k.Cell, tr: k.Trans, layer_key: str) -> None:
        """Record every individual via cut center (world um) so via2.2 / via3.2 spacing is exact for multi-cut arrays."""
        dbu = self._backend.dbu_um
        vly = src.find_layer(*self._tech["layers"][layer_key])
        if vly is None:
            return
        pts = registry.setdefault(net, [])
        for poly in k.Region(cell.begin_shapes_rec(vly)).transformed(tr).each():
            c = poly.bbox().center()
            pts.append((c.x * dbu, c.y * dbu))

    def _select_multicut_via(
        self, net: str, x: float, y: float, lo: int, hi: int, target_size_um: float
    ) -> tuple[k.Layout, k.Cell, float] | None:
        """Select the largest DRC-clear multi-cut SKY130 vias_gen array at (x, y), or None to use default."""
        if target_size_um < 0.79:
            return None
        dbu = self._backend.dbu_um
        lm_space_nm = round(float(self._tech["lower_metal"]["min_space_um"]) / dbu)
        if (lo, hi) == (3, 4):
            cands = []
            for s in [target_size_um, 1.5, 1.4, 1.2, 1.0, 0.8]:
                s = self.snap(s)
                if 0.79 <= s <= target_size_um + 1e-6 and s not in cands:
                    cands.append(s)
            existing_pts = [
                (a, b)
                for pts in self._via3.values()
                for a, b in pts
                if abs(a - x) > 1e-5 or abs(b - y) > 1e-5
            ]
            f3 = self._foreign_upper_regions(net, 3)
            f4 = self._foreign_upper_regions(net, 4)
            v3_lp = self._tech["layers"]["via3"]
            for sz in cands:
                src, cell = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(3, 4, size_um=sz))
                b = cell.bbox()
                tr = k.Trans(round(x * 1000 - (b.left + b.right) / 2), round(y * 1000 - (b.bottom + b.top) / 2))
                # Exact cut-to-cut clearance against ALL existing via3 cuts (0.20um cut + 0.21um min space = 0.41um)
                vly = src.find_layer(*v3_lp)
                if vly is not None and existing_pts:
                    new_cuts = [(poly.bbox().center().x * dbu, poly.bbox().center().y * dbu) for poly in k.Region(cell.begin_shapes_rec(vly)).transformed(tr).each()]
                    if any(abs(cx - a) < 0.41 and abs(cy - b) < 0.41 for cx, cy in new_cuts for a, b in existing_pts):
                        continue
                pw = max(0.6, sz)
                ph = max(0.4, sz)
                pad_reg = k.Region(
                    k.Box(
                        round((x - pw / 2.0) * 1000),
                        round((y - ph / 2.0) * 1000),
                        round((x + pw / 2.0) * 1000),
                        round((y + ph / 2.0) * 1000),
                    )
                )
                is_wide = sz >= 1.45
                ok = True
                for lev, fpair in ((3, f3), (4, f4)):
                    mreg = k.Region(cell.begin_shapes_rec(src.layer(*self._backend.metal_gds_layer(lev)))).transformed(tr)
                    comb = (mreg + pad_reg).merged()
                    if not self._upper_region_clear(comb, net, lev, is_wide=is_wide, foreign=fpair):
                        ok = False
                        break
                    own_m = self._fixed.get((net, lev))
                    if own_m is not None and not own_m.is_empty():
                        local_own = (own_m & k.Region(comb.bbox().enlarged(450))).merged()
                        if not local_own.is_empty() and not (local_own + comb).merged().space_check(305, False, k.Region.Euclidian).is_empty():
                            ok = False
                            break
                if ok:
                    return src, cell, sz
            return None

        if (lo, hi) == (2, 3):
            # Never inflate a pin-level via23 if ANY other port (same-net or foreign) is nearby!
            other_ports = [
                (p.x, p.y)
                for p in self.ports
                if abs(p.x - x) > 1e-5 or abs(p.y - y) > 1e-5
            ]
            if any(abs(px - x) < 1.15 and abs(py - y) < 1.15 for px, py in other_ports):
                return None
            cands = []
            for s in [min(target_size_um, 1.4), 1.2, 1.0, 0.8]:
                s = self.snap(s)
                if 0.79 <= s <= target_size_um + 1e-6 and s not in cands:
                    # Larger (>1.0 um) pin-level via23 arrays need extra clearance from neighbor pins
                    # so they never pinch adjacent M3 escape channels.
                    req_clear = max(1.15, s / 2.0 + 0.90) if s > 1.0 + 1e-6 else 1.15
                    if any(abs(px - x) < req_clear and abs(py - y) < req_clear for px, py in other_ports):
                        continue
                    cands.append(s)
            existing_pts = [
                (a, b)
                for pts in self._via2.values()
                for a, b in pts
                if abs(a - x) > 1e-5 or abs(b - y) > 1e-5
            ]
            foreign_m2 = k.Region()
            for (other, lev), reg in self._lower_metal.items():
                if lev == 2 and other != net:
                    foreign_m2 += reg
            foreign_m2 = foreign_m2.merged()
            own_m2 = self._lower_metal.get((net, 2), k.Region())
            f3 = self._foreign_upper_regions(net, 3)
            v2_lp = self._tech["layers"]["via2"]
            for sz in cands:
                src, cell = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(2, 3, size_um=sz))
                b = cell.bbox()
                tr = k.Trans(round(x * 1000 - (b.left + b.right) / 2), round(y * 1000 - (b.bottom + b.top) / 2))
                vly = src.find_layer(*v2_lp)
                if vly is not None and existing_pts:
                    new_cuts = [(poly.bbox().center().x * dbu, poly.bbox().center().y * dbu) for poly in k.Region(cell.begin_shapes_rec(vly)).transformed(tr).each()]
                    if any(abs(cx - a) < 0.41 and abs(cy - b) < 0.41 for cx, cy in new_cuts for a, b in existing_pts):
                        continue
                m2_reg = k.Region(cell.begin_shapes_rec(src.layer(*self._backend.metal_gds_layer(2)))).transformed(tr)
                if not foreign_m2.is_empty():
                    if not (foreign_m2 & m2_reg).is_empty() or not foreign_m2.separation_check(
                        m2_reg, lm_space_nm, False, k.Region.Euclidian
                    ).is_empty():
                        continue
                if not (own_m2 + m2_reg).merged().width_check(lm_space_nm, False, k.Region.Euclidian).is_empty():
                    continue
                pw = max(0.6, sz)
                ph = max(0.4, sz)
                pad_reg = k.Region(
                    k.Box(
                        round((x - pw / 2.0) * 1000),
                        round((y - ph / 2.0) * 1000),
                        round((x + pw / 2.0) * 1000),
                        round((y + ph / 2.0) * 1000),
                    )
                )
                m3_reg = k.Region(cell.begin_shapes_rec(src.layer(*self._backend.metal_gds_layer(3)))).transformed(tr)
                comb3 = (m3_reg + pad_reg).merged()
                if not self._upper_region_clear(comb3, net, 3, is_wide=(sz >= 1.45), foreign=f3):
                    continue
                own_m3 = self._fixed.get((net, 3))
                if own_m3 is not None and not own_m3.is_empty():
                    local_own3 = (own_m3 & k.Region(comb3.bbox().enlarged(450))).merged()
                    if not local_own3.is_empty() and not (local_own3 + comb3).merged().space_check(305, False, k.Region.Euclidian).is_empty():
                        continue
                return src, cell, sz
            return None
        return None

    def _via(self, net: str, x: float, y: float, lo: int, hi: int, *, port: Port | None = None, via_size: float | None = None):
        if lo == hi:
            return
        if lo < 2 and hi >= 3:
            self._via(net, x, y, lo, 2, port=port, via_size=via_size)
            self._via(net, x, y, 2, hi, port=port, via_size=via_size)
            return
        dbu = self._backend.dbu_um
        lm_space_um = float(self._tech["lower_metal"]["min_space_um"])
        lm_space_nm = round(lm_space_um / dbu)
        pin_list = [port] if port is not None else [Port(net, x, y, lo)]
        owner_tag = f"via_{lo}_{hi}:{port.device}.{port.terminal}" if port and port.device else f"via_{lo}_{hi}:{net}"
        eff_vsz = via_size if via_size is not None else self._net_rules.get(net, {}).get("via_size")

        if (lo, hi) == (1, 2):
            src, cell = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(1, 2))
            blockers: list[dict[str, Any]] = []
            for rotation in (0, 90):
                b = cell.bbox().transformed(k.Trans(rotation // 90, False, 0, 0))
                tx = round(x * 1000 - (b.left + b.right) / 2)
                ty = round(y * 1000 - (b.bottom + b.top) / 2)
                tr = k.Trans(rotation // 90, False, tx, ty)
                regions = {
                    lev: k.Region(cell.begin_shapes_rec(src.layer(*self._backend.metal_gds_layer(lev)))).transformed(tr)
                    for lev in (1, 2)
                }
                clear = True
                for lev, reg in regions.items():
                    foreign = k.Region()
                    for (other, l), r in self._lower_metal.items():
                        if l == lev and other != net:
                            foreign += r
                    if not (foreign & reg).is_empty() or not foreign.separation_check(
                        reg, lm_space_nm, False, k.Region.Euclidian
                    ).is_empty():
                        clear = False
                        blockers.extend(
                            find_blockers(
                                reg, net, lev, lm_space_um, self._lower_metal_owners, stage=f"via12_rot{rotation}", dbu=dbu
                            )
                        )
                        break
                if not clear:
                    continue
                self._insert(src, cell, tx * dbu, ty * dbu, rotation=rotation)
                for lev, reg in regions.items():
                    self._record_lower(net, lev, reg, owner_tag)
                return
            raise make_access_error(
                "No legal original-PDK M1/M2 via orientation",
                net=net,
                pins=pin_list,
                blockers=blockers,
                stage="via12",
                layout_bbox_um=self._layout_bbox_um(),
            )

        if (lo, hi) == (2, 3):
            previous = self._via2.setdefault(net, [])
            pitch = float(self._tech["lower_metal"]["via_min_pitch_um"])
            near = [(abs(x - a) + abs(y - b), a, b) for a, b in previous if abs(x - a) < pitch - 1e-6 and abs(y - b) < pitch - 1e-6]
            if near:
                _, a, b = min(near)
                bw = float(self._tech["lower_metal"]["m2_bridge_half_width_um"])
                bridge = k.Region(
                    k.Box(
                        round((min(x, a) - bw) * 1000),
                        round((min(y, b) - bw) * 1000),
                        round((max(x, a) + bw) * 1000),
                        round((max(y, b) + bw) * 1000),
                    )
                )
                foreign = k.Region()
                for (owner, level), region in self._lower_metal.items():
                    if level == 2 and owner != net:
                        foreign += region
                if not (bridge & foreign).is_empty() or not foreign.separation_check(
                    bridge, lm_space_nm, False, k.Region.Euclidian
                ).is_empty():
                    blockers = find_blockers(
                        bridge, net, 2, lm_space_um, self._lower_metal_owners, stage="m2_bridge", dbu=dbu
                    )
                    raise make_access_error(
                        "No legal M2 bridge to existing same-net via",
                        net=net,
                        pins=pin_list,
                        blockers=blockers,
                        stage="m2_bridge",
                        layout_bbox_um=self._layout_bbox_um(),
                    )
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(2))).insert(bridge)
                self._record_lower(net, 2, bridge, owner_tag)
                self._pad(net, 3, x, y, owner=owner_tag)
                return
            previous.append((x, y))

        if (lo, hi) == (3, 4):
            previous = self._via3.setdefault(net, [])
            pitch = float(self._tech["lower_metal"]["via_min_pitch_um"])
            if any(abs(x - a) < pitch - 1e-6 and abs(y - b) < pitch - 1e-6 for a, b in previous):
                for lev in (3, 4):
                    self._pad(net, lev, x, y, owner=owner_tag)
                return
            previous.append((x, y))

        chosen_sz = None
        if (lo, hi) in ((2, 3), (3, 4)) and eff_vsz is not None and eff_vsz >= 0.79:
            mc = self._select_multicut_via(net, x, y, lo, hi, float(eff_vsz))
            if mc is not None:
                src, cell, chosen_sz = mc
        if chosen_sz is None:
            src, cell = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(lo, hi))
        b = cell.bbox()
        self._insert(src, cell, x - (b.left + b.right) * 0.0005, y - (b.bottom + b.top) * 0.0005)
        transform = k.Trans(round(x * 1000 - (b.left + b.right) / 2), round(y * 1000 - (b.bottom + b.top) / 2))
        if chosen_sz is not None:
            if (lo, hi) == (2, 3):
                self._record_via_cut_centers(self._via2, net, src, cell, transform, "via2")
            elif (lo, hi) == (3, 4):
                self._record_via_cut_centers(self._via3, net, src, cell, transform, "via3")
        for lev in range(max(1, lo), min(2, hi) + 1):
            region = k.Region(cell.begin_shapes_rec(src.layer(*self._backend.metal_gds_layer(lev)))).transformed(transform)
            self._record_lower(net, lev, region, owner_tag)
        pad_w = max(0.6, chosen_sz) if chosen_sz is not None else 0.6
        pad_h = max(0.4, chosen_sz) if chosen_sz is not None else 0.4
        for lev in range(max(1, lo), hi + 1):
            if lev >= 3:
                self._pad(net, lev, x, y, w=pad_w, h=pad_h, owner=owner_tag)
                if chosen_sz is not None and chosen_sz >= 1.45:
                    self._wide_metal_nets[lev].add(net)

    def _plan_local_access(self):
        dbu = self._backend.dbu_um
        lm = self._tech["lower_metal"]
        lm_space_um = float(lm["min_space_um"])
        lm_space_nm = round(lm_space_um / dbu)
        m3_space_um = float(self._tech["routing"]["3"]["min_space_um"])
        m3_space_nm = round(m3_space_um / dbu)
        bw = float(lm["m2_bridge_half_width_um"])
        land_w, land_h = float(lm["m3_landing_um"][0]), float(lm["m3_landing_um"][1])
        esc_dists = [float(d) for d in lm["local_escape_distances_um"]]

        counts = collections.Counter(p.net for p in self.ports)
        pins = [p for p in self.ports if counts[p.net] > 1 and p.layer < 3]
        non_m1 = [p for p in pins if p.layer != 1]
        if non_m1:
            has_res = any(
                (p.device in self._binding.units and self._binding.units[p.device].kind == "res")
                for p in non_m1
            )
            if has_res:
                li_hint = "For poly resistors, place with guard=False under a c.shared_guard(...) so body taps are on M1."
            else:
                li_hint = (
                    "Guarded devices (guard=True) have LI-only body taps; place with guard=False under "
                    "c.shared_guard(...) so body taps are on M1, or increase device spacing."
                )
            raise make_access_error(
                "Local access replanning requires native M1 terminals (found LI/non-M1 terminal)",
                net=non_m1[0].net,
                pins=non_m1,
                blockers=[],
                stage="local_access_layer",
                layout_bbox_um=self._layout_bbox_um(),
                hint=li_hint,
            )

        native = {key: r.dup() for key, r in self._lower_metal.items()}
        src, via1 = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(1, 2))
        upsrc, via2 = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(2, 3))

        def at(cell, source, lev, x, y, rotation=0):
            b = cell.bbox().transformed(k.Trans(rotation // 90, False, 0, 0))
            tr = k.Trans(rotation // 90, False, round(x * 1000 - (b.left + b.right) / 2), round(y * 1000 - (b.bottom + b.top) / 2))
            return k.Region(cell.begin_shapes_rec(source.layer(*self._backend.metal_gds_layer(lev)))).transformed(tr)

        def clear(shape, foreign, distance):
            return (shape & foreign).is_empty() and foreign.separation_check(shape, distance, False, k.Region.Euclidian).is_empty()

        def foreign(registry, net, lev):
            out = k.Region()
            for (owner, layer), reg in registry.items():
                if owner != net and layer == lev:
                    out += reg
            return out

        options = {}
        for index, p in enumerate(pins):
            opts = []
            blockers = []
            for rotation in (0, 90):
                regs = {lev: at(via1, src, lev, p.x, p.y, rotation) for lev in (1, 2)}
                if all(clear(regs[lev], foreign(native, p.net, lev), lm_space_nm) for lev in (1, 2)):
                    opts.append((rotation, regs))
                else:
                    for lev in (1, 2):
                        blockers.extend(
                            find_blockers(
                                regs[lev], p.net, lev, lm_space_um, self._lower_metal_owners, stage=f"plan_via12_rot{rotation}", dbu=dbu
                            )
                        )
            if not opts:
                raise make_access_error(
                    "No legal original-PDK M1/M2 via orientation",
                    net=p.net,
                    pins=[p],
                    blockers=blockers,
                    stage="plan_via12",
                    layout_bbox_um=self._layout_bbox_um(),
                )
            options[index] = opts

        base = {key: r.dup() for key, r in native.items()}
        base_owners = {key: r.dup() for key, r in self._lower_metal_owners.items()}
        origins = {}
        for index in sorted(options, key=lambda i: (len(options[i]), i)):
            p = pins[index]
            chosen = None
            blockers = []
            for rotation, regs in options[index]:
                if all(clear(regs[lev], foreign(base, p.net, lev), lm_space_nm) for lev in (1, 2)):
                    chosen = (rotation, regs)
                    break
                for lev in (1, 2):
                    blockers.extend(
                        find_blockers(regs[lev], p.net, lev, lm_space_um, base_owners, stage="joint_via12", dbu=dbu)
                    )
            if chosen is None:
                raise make_access_error(
                    "No jointly legal native M1/M2 access",
                    net=p.net,
                    pins=[p],
                    blockers=blockers,
                    stage="joint_via12",
                    layout_bbox_um=self._layout_bbox_um(),
                )
            rotation, regs = chosen
            origins[index] = rotation
            for lev, reg in regs.items():
                base.setdefault((p.net, lev), k.Region()).insert(reg)
                base_owners.setdefault((p.net, lev, f"via12:{p.device}.{p.terminal}"), k.Region()).insert(reg)

        candidates = {}
        for index, p in enumerate(pins):
            positions = [self._escapes.get(id(p), (p.x, p.y)), (p.x, p.y)]
            for distance in esc_dists:
                positions.extend(
                    [(p.x - distance, p.y), (p.x + distance, p.y), (p.x, p.y - distance), (p.x, p.y + distance)]
                )
            seen = set()
            legal = []
            blocked2 = foreign(base, p.net, 2)
            fixed3 = foreign(self._fixed, p.net, 3) + foreign(self._reserved, p.net, 3)
            blockers = []
            for x, y in positions:
                x, y = self.snap(x), self.snap(y)
                if (x, y) in seen:
                    continue
                seen.add((x, y))
                path = k.Region(
                    k.Box(
                        round((min(x, p.x) - bw) * 1000),
                        round((min(y, p.y) - bw) * 1000),
                        round((max(x, p.x) + bw) * 1000),
                        round((max(y, p.y) + bw) * 1000),
                    )
                )
                m2 = path + at(via2, upsrc, 2, x, y)
                m3 = k.Region(
                    k.Box(
                        round((x - land_w / 2) * 1000),
                        round((y - land_h / 2) * 1000),
                        round((x + land_w / 2) * 1000),
                        round((y + land_h / 2) * 1000),
                    )
                ) + at(via2, upsrc, 3, x, y)
                ok2 = clear(m2, blocked2, lm_space_nm)
                ok3 = clear(m3, fixed3, m3_space_nm)
                if ok2 and ok3:
                    legal.append((x, y, path, m2, m3))
                elif (x, y) in ((p.x, p.y), self._escapes.get(id(p), (p.x, p.y))):
                    if not ok2:
                        blockers.extend(find_blockers(m2, p.net, 2, lm_space_um, base_owners, stage="local_m2", dbu=dbu))
                    if not ok3:
                        blockers.extend(find_blockers(m3, p.net, 3, m3_space_um, self._upper_metal_owners, stage="local_m3", dbu=dbu))
            if not legal:
                raise make_access_error(
                    "No legal bounded local M2/M3 access",
                    net=p.net,
                    pins=[p],
                    blockers=blockers,
                    stage="local_m2_m3",
                    layout_bbox_um=self._layout_bbox_um(),
                )
            candidates[index] = legal

        orders = [sorted(candidates, key=lambda i: (len(candidates[i]), i)), list(candidates), list(reversed(candidates))]
        orders.extend(
            sorted(candidates, key=lambda i: ((i + shift) % len(pins))) for shift in range(min(8, len(pins)))
        )
        pitch = float(lm["via_min_pitch_um"])
        last_fail_pin = pins[0] if pins else None
        last_fail_blockers: list[dict[str, Any]] = []
        for ordering in orders:
            assigned = {}
            used2 = {key: r.dup() for key, r in base.items()}
            used2_owners = {key: r.dup() for key, r in base_owners.items()}
            used3 = {key: r.dup() for key, r in self._fixed.items()}
            used3_owners = {key: r.dup() for key, r in self._upper_metal_owners.items()}
            cuts = []
            for index in ordering:
                p = pins[index]
                f2 = foreign(used2, p.net, 2)
                f3 = foreign(used3, p.net, 3)
                placed_this = False
                for x, y, path, m2, m3 in candidates[index]:
                    if any(
                        abs(x - a) < pitch - 1e-6 and abs(y - b) < pitch - 1e-6 and not (owner == p.net and x == a and y == b)
                        for owner, a, b in cuts
                    ):
                        continue
                    if not clear(m2, f2, lm_space_nm) or not clear(m3, f3, m3_space_nm):
                        continue
                    combined = (used2.get((p.net, 2), k.Region()) + m2).merged()
                    closed = combined.sized(70).sized(-70)
                    if (
                        not closed.width_check(lm_space_nm, False, k.Region.Euclidian).is_empty()
                        or not closed.space_check(lm_space_nm, False, k.Region.Euclidian).is_empty()
                    ):
                        continue
                    assigned[id(p)] = (origins[index], x, y, path)
                    used2.setdefault((p.net, 2), k.Region()).insert(m2)
                    used2_owners.setdefault((p.net, 2, f"local_m2:{p.device}.{p.terminal}"), k.Region()).insert(m2)
                    used3.setdefault((p.net, 3), k.Region()).insert(m3)
                    used3_owners.setdefault((p.net, 3, f"local_m3:{p.device}.{p.terminal}"), k.Region()).insert(m3)
                    cuts.append((p.net, x, y))
                    placed_this = True
                    break
                if not placed_this:
                    last_fail_pin = p
                    c0 = candidates[index][0]
                    last_fail_blockers = (
                        find_blockers(c0[3], p.net, 2, lm_space_um, used2_owners, stage="joint_local_m2", dbu=dbu)
                        + find_blockers(c0[4], p.net, 3, m3_space_um, used3_owners, stage="joint_local_m3", dbu=dbu)
                    )
                    break
            if len(assigned) == len(pins):
                return assigned

        raise make_access_error(
            "No joint bounded local M2/M3 access assignment",
            net=last_fail_pin.net if last_fail_pin else "",
            pins=[last_fail_pin] if last_fail_pin else pins,
            blockers=last_fail_blockers,
            stage="joint_local_m2_m3",
            layout_bbox_um=self._layout_bbox_um(),
        )

    def _prepare(self):
        if self._prepared:
            return
        snapshot = self.ly.dup()
        ports = list(self.ports)
        saved = {
            name: {
                key: (value.dup() if isinstance(value, k.Region) else list(value))
                for key, value in getattr(self, name).items()
            }
            for name in [
                "_fixed",
                "_reserved",
                "_lower_metal",
                "_via2",
                "_via3",
                "_lower_metal_owners",
                "_upper_metal_owners",
            ]
        }
        dbu = self._backend.dbu_um
        m3_space_um = float(self._tech["routing"]["3"]["min_space_um"])
        m3_space_nm = round(m3_space_um / dbu)
        first_error: Exception | None = None
        m3_conflict_error: RoutingError | None = None
        try:
            self._prepare_accesses()
            m3 = [(net, r) for (net, lev), r in self._fixed.items() if lev == 3]
            conflict_pair = None
            for i, (a, ra) in enumerate(m3):
                for b, rb in m3[i + 1 :]:
                    if a != b and (
                        not (ra & rb).is_empty()
                        or not ra.separation_check(rb, m3_space_nm, False, k.Region.Euclidian).is_empty()
                    ):
                        conflict_pair = (a, b, ra, rb)
                        break
                if conflict_pair is not None:
                    break
            if conflict_pair is None:
                return
            # Record exact M3 landing conflict before rolling back (F1)
            net_a, net_b, ra, _ = conflict_pair
            pins_a = [p for p in self.ports if p.net == net_a]
            blks = find_blockers(
                ra, net_a, 3, m3_space_um, self._upper_metal_owners, stage="prepare_m3_landing", dbu=dbu
            )
            m3_conflict_error = make_access_error(
                f"M3 access landing spacing conflict between net {net_a!r} and net {net_b!r}",
                net=net_a,
                pins=pins_a,
                blockers=blks,
                stage="prepare_m3_landing",
                layout_bbox_um=self._layout_bbox_um(),
            )
        except RuntimeError as e:
            msg = str(e)
            if "No legal original-PDK M1/M2 via orientation" not in msg and "No legal M2 bridge" not in msg:
                raise
            first_error = e
        self.ly = snapshot
        self.top = self.ly.cell("TOP")
        self.ports = ports
        self._prepared = False
        for name, value in saved.items():
            setattr(self, name, value)
        try:
            plan = self._plan_local_access()
        except RoutingError as plan_err:
            # F1: never hide the real access/M3 blocker behind the LI replanner precondition error
            if plan_err.details.get("stage") == "local_access_layer":
                if first_error is not None:
                    raise first_error from None
                if m3_conflict_error is not None:
                    raise m3_conflict_error from None
            raise
        self._prepare_accesses(plan)

    def _prepare_accesses(self, access_plan=None):
        if self._prepared:
            return
        self._prepared = True
        new = []
        counts = collections.Counter(p.net for p in self.ports)
        dbu = self._backend.dbu_um
        m3_space_um = float(self._tech["routing"]["3"]["min_space_um"])
        m3_space_nm = round(m3_space_um / dbu)
        land_w, land_h = float(self._tech["lower_metal"]["m3_landing_um"][0]), float(self._tech["lower_metal"]["m3_landing_um"][1])
        bw = float(self._tech["lower_metal"]["m2_bridge_half_width_um"])

        for p in self.ports:
            if counts[p.net] == 1:
                if p.boxes:
                    box = min(
                        p.boxes,
                        key=lambda b: max(b[0] - p.x, 0, p.x - b[2]) ** 2 + max(b[1] - p.y, 0, p.y - b[3]) ** 2,
                    )
                    px = self.snap(max(box[0] + self._backend.grid_um, min(p.x, box[2] - self._backend.grid_um)))
                    py = self.snap(max(box[1] + self._backend.grid_um, min(p.y, box[3] - self._backend.grid_um)))
                    new.append(Port(p.net, px, py, p.layer, p.boxes, p.polygons, p.device, p.terminal))
                else:
                    new.append(p)
                continue

            px, py = self._escapes.get(id(p), (p.x, p.y))
            owner_tag = f"access:{p.device}.{p.terminal}" if p.device else f"access:{p.net}"

            if access_plan is not None and id(p) in access_plan:
                rotation, px, py, segment = access_plan[id(p)]
                src, via = self._backend.make_pcell("vias_gen", self._backend.via_pcell_params(1, 2))
                b = via.bbox().transformed(k.Trans(rotation // 90, False, 0, 0))
                tx = round(p.x * 1000 - (b.left + b.right) / 2)
                ty = round(p.y * 1000 - (b.bottom + b.top) / 2)
                self._insert(src, via, tx * dbu, ty * dbu, rotation=rotation)
                tr = k.Trans(rotation // 90, False, tx, ty)
                for lev in (1, 2):
                    self._record_lower(
                        p.net,
                        lev,
                        k.Region(via.begin_shapes_rec(src.layer(*self._backend.metal_gds_layer(lev)))).transformed(tr),
                        owner_tag,
                    )
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(2))).insert(segment)
                self._record_lower(p.net, 2, segment, owner_tag)
                self._via(p.net, px, py, 2, 3, port=p)
            elif id(p) in self._cap_access and p.layer == 3:
                b = self._cap_access[id(p)]
                esc = float(self._tech["mim_rules"]["bottom_plate_escape_um"])
                candidates = [
                    (b.left * dbu - esc, p.y),
                    (b.right * dbu + esc, p.y),
                    (p.x, b.bottom * dbu - esc),
                    (p.x, b.top * dbu + esc),
                ]
                obstacles = {lev: k.Region() for lev in (3, 4)}
                for (net, lev), region in list(self._fixed.items()) + list(self._reserved.items()):
                    if net != p.net and lev in obstacles:
                        obstacles[lev] += region
                valid = []
                blockers = []
                for cx, cy in candidates:
                    cx, cy = self.snap(cx), self.snap(cy)
                    segment = k.Region(
                        k.Box(
                            round((min(cx, p.x) - 0.15) * 1000),
                            round((min(cy, p.y) - 0.15) * 1000),
                            round((max(cx, p.x) + 0.15) * 1000),
                            round((max(cy, p.y) + 0.15) * 1000),
                        )
                    )
                    landing = k.Region(
                        k.Box(
                            round((cx - land_w / 2) * 1000),
                            round((cy - land_h / 2) * 1000),
                            round((cx + land_w / 2) * 1000),
                            round((cy + land_h / 2) * 1000),
                        )
                    )
                    if any(
                        not (obstacles[lev] & shape).is_empty()
                        or not obstacles[lev].separation_check(shape, m3_space_nm, False, k.Region.Euclidian).is_empty()
                        for lev, shape in ((3, segment), (3, landing), (4, landing))
                    ):
                        for lev, shape in ((3, segment), (3, landing), (4, landing)):
                            blockers.extend(
                                find_blockers(
                                    shape, p.net, lev, m3_space_um, self._upper_metal_owners, stage="mim_bottom_escape", dbu=dbu
                                )
                            )
                        continue
                    valid.append((abs(cx - p.x) + abs(cy - p.y), cx, cy, segment))
                if not valid:
                    raise make_access_error(
                        "No legal native MIM bottom-plate access",
                        net=p.net,
                        pins=[p],
                        blockers=blockers,
                        stage="mim_bottom_escape",
                        layout_bbox_um=self._layout_bbox_um(),
                    )
                _, px, py, segment = min(valid, key=lambda q: q[:3])
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(3))).insert(segment)
                self._record_fixed(p.net, 3, segment, owner_tag)
            elif id(p) in self._escapes:
                self._via(p.net, p.x, p.y, p.layer, 2, port=p)
                box = k.Box(
                    round((min(px, p.x) - bw) * 1000),
                    round((min(py, p.y) - bw) * 1000),
                    round((max(px, p.x) + bw) * 1000),
                    round((max(py, p.y) + bw) * 1000),
                )
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(2))).insert(box)
                self._record_lower(p.net, 2, k.Region(box), owner_tag)
                self._via(p.net, px, py, 2, 3, port=p)
            elif p.layer < 3:
                self._via(p.net, p.x, p.y, p.layer, 3, port=p)

            q = Port(p.net, px, py, max(p.layer, 3), p.boxes, p.polygons, p.device, p.terminal)
            new.append(q)
            if q.layer >= 3:
                self._pad(q.net, q.layer, q.x, q.y, owner=owner_tag)

        self.ports = new
        for p in self.ports:
            if p.layer == 3:
                self._record_reserved(
                    p.net,
                    4,
                    k.Region(
                        k.Box(
                            round((p.x - land_w / 2) * 1000),
                            round((p.y - land_h / 2) * 1000),
                            round((p.x + land_w / 2) * 1000),
                            round((p.y + land_h / 2) * 1000),
                        )
                    ),
                    f"via34_reserve:{p.device}.{p.terminal}" if p.device else f"via34_reserve:{p.net}",
                )

    def _draw_path(
        self, net: str, path: list[tuple[int, float, float]], *, width_um: float = 0.30, via_size_um: float | None = None
    ):
        hw = float(width_um) / 2.0
        for a, b in zip(path, path[1:]):
            la, x, y = a
            lb, xx, yy = b
            if la != lb:
                self._via(net, x, y, 3, 4, via_size=via_size_um)
            else:
                box = k.Box(
                    round((min(x, xx) - hw) * 1000),
                    round((min(y, yy) - hw) * 1000),
                    round((max(x, xx) + hw) * 1000),
                    round((max(y, yy) + hw) * 1000),
                )
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(la))).insert(box)
                self._record_fixed(net, la, k.Region(box), f"route:{net}")
                self._routed_segments.setdefault(net, []).append((la, x, y, xx, yy))
                if width_um >= 1.45:
                    self._wide_metal_nets[la].add(net)

    def _diagnose_astar_failure(
        self,
        reason: str,
        net: str,
        p: Port,
        ps: list[Port],
        tree: set[tuple[int, int, int]],
        closed: set[tuple[int, int, int]],
        xs: list[float],
        ys: list[float],
        stage: str,
    ) -> RoutingError:
        dbu = self._backend.dbu_um
        m3_space_um = float(self._tech["routing"]["3"]["min_space_um"])
        target_pins = [q for q in ps if q is not p]
        if closed:
            fx0 = min(xs[v[1]] for v in closed)
            fy0 = min(ys[v[2]] for v in closed)
            fx1 = max(xs[v[1]] for v in closed)
            fy1 = max(ys[v[2]] for v in closed)
            frontier_bbox = [round(fx0, 6), round(fy0, 6), round(fx1, 6), round(fy1, 6)]
            probe = k.Region(
                k.Box(
                    round((fx0 - 0.3) * 1000),
                    round((fy0 - 0.2) * 1000),
                    round((fx1 + 0.3) * 1000),
                    round((fy1 + 0.2) * 1000),
                )
            )
        else:
            frontier_bbox = [round(p.x, 6), round(p.y, 6), round(p.x, 6), round(p.y, 6)]
            probe = k.Region(
                k.Box(
                    round((p.x - 0.3) * 1000),
                    round((p.y - 0.2) * 1000),
                    round((p.x + 0.3) * 1000),
                    round((p.y + 0.2) * 1000),
                )
            )
        blockers = find_nearest_foreign(
            probe, net, [3, 4], m3_space_um, self._upper_metal_owners, stage=stage, dbu=dbu, search_um=1.5
        )
        return make_route_error(
            reason,
            net=net,
            source_pin=p,
            target_pins=target_pins,
            all_net_pins=ps,
            frontier_bbox_um=frontier_bbox,
            blockers=blockers,
            stage=stage,
            layout_bbox_um=self._layout_bbox_um(),
        )

    def route(self, net: str, ports=None, waypoints=None, margin: float = 2.8):
        """L2/I3 routing primitive for a single net (validates net, ports, waypoints)."""
        self._binding.validate_net(net, context="route net")
        if ports is not None:
            for pt in ports:
                if not isinstance(pt, Port):
                    raise ValueError(f"route(ports=...) elements must be Port objects, got {type(pt).__name__}.")
                if pt.net != net:
                    raise WrongConnectionError(
                        f"Cannot route port of net {pt.net!r} ({pt.device}.{pt.terminal}) onto net {net!r}.",
                        details={"route_net": net, "port_net": pt.net, "device": pt.device, "terminal": pt.terminal},
                        hint=f"Pass only ports belonging to net {net!r}, or omit ports= to route all terminals of {net!r}.",
                    )
        rule = self._net_rules.get(net)
        if rule is not None and rule["width"] > 0.30 + 1e-6:
            self._prepare()
            # TSUMIKI API v1.0: Smooth width step-down ladder for wide power/signal nets (1.4 -> 1.2 -> 1.0 -> 0.8 -> 0.65 -> 0.60 -> 0.30)
            widths: list[float] = []
            for w_cand in (self.snap(rule["width"]), 1.2, 1.0, 0.8, 0.65, 0.60, 0.30):
                if w_cand <= rule["width"] + 1e-6 and w_cand not in widths:
                    widths.append(w_cand)
            snap_ly = self.ly.dup()
            snap_fixed = {key: r.dup() for key, r in self._fixed.items()}
            snap_owners = {key: r.dup() for key, r in self._upper_metal_owners.items()}
            snap_via3 = {n: list(v) for n, v in self._via3.items()}
            snap_via2 = {n: list(v) for n, v in self._via2.items()}
            snap_segs = {n: list(v) for n, v in self._routed_segments.items()}
            snap_wide = {lv: set(s) for lv, s in self._wide_metal_nets.items()}
            last_err: Exception | None = None
            for w_try in widths:
                self.ly = snap_ly.dup()
                self.top = self.ly.cell("TOP")
                self._fixed = {key: r.dup() for key, r in snap_fixed.items()}
                self._upper_metal_owners = {key: r.dup() for key, r in snap_owners.items()}
                self._via3 = {n: list(v) for n, v in snap_via3.items()}
                self._via2 = {n: list(v) for n, v in snap_via2.items()}
                self._routed_segments = {n: list(v) for n, v in snap_segs.items()}
                self._wide_metal_nets = {lv: set(s) for lv, s in snap_wide.items()}
                try:
                    return self._route_impl(net, ports, waypoints, margin, width_um=w_try, via_size_um=rule["via_size"])
                except RuntimeError as e:
                    if "Dense routing search limit" in str(e):
                        self.ly = snap_ly.dup()
                        self.top = self.ly.cell("TOP")
                        self._fixed = {key: r.dup() for key, r in snap_fixed.items()}
                        self._upper_metal_owners = {key: r.dup() for key, r in snap_owners.items()}
                        self._via3 = {n: list(v) for n, v in snap_via3.items()}
                        self._via2 = {n: list(v) for n, v in snap_via2.items()}
                        self._routed_segments = {n: list(v) for n, v in snap_segs.items()}
                        self._wide_metal_nets = {lv: set(s) for lv, s in snap_wide.items()}
                        try:
                            return self._route_sparse(
                                net, ports, waypoints, margin, width_um=w_try, via_size_um=rule["via_size"], coupling_aware=False
                            )
                        except RuntimeError as e_sp:
                            last_err = e_sp
                            continue
                    last_err = e
            assert last_err is not None
            raise last_err
        via_sz = rule["via_size"] if rule is not None else None
        if not self._is_power_net(net):
            self._prepare()
            snap_c = self._snapshot_routing_state()
            try:
                return self._route_impl(
                    net, ports, waypoints, margin, width_um=0.30, via_size_um=via_sz, coupling_aware=True
                )
            except RuntimeError as e:
                self._restore_routing_state(snap_c)
                if "Dense routing search limit" in str(e):
                    try:
                        return self._route_sparse(
                            net, ports, waypoints, margin, width_um=0.30, via_size_um=via_sz, coupling_aware=True
                        )
                    except RuntimeError:
                        self._restore_routing_state(snap_c)
                try:
                    return self._route_impl(
                        net, ports, waypoints, margin, width_um=0.30, via_size_um=via_sz, coupling_aware=False
                    )
                except RuntimeError as e2:
                    if "Dense routing search limit" in str(e2):
                        self._restore_routing_state(snap_c)
                        return self._route_sparse(
                            net, ports, waypoints, margin, width_um=0.30, via_size_um=via_sz, coupling_aware=False
                        )
                    raise
        return self._route_impl(net, ports, waypoints, margin, width_um=0.30, via_size_um=via_sz, coupling_aware=False)

    def _route_impl(
        self,
        net: str,
        ports=None,
        waypoints=None,
        margin: float = 2.8,
        *,
        width_um: float = 0.30,
        via_size_um: float | None = None,
        coupling_aware: bool = True,
    ):
        sparse_thresh = int(self._tech["routing"]["sparse_port_threshold"])
        if self._mim_router or (self._mim_count >= 1 and len(self.ports) >= 75) or len(self.ports) > sparse_thresh or net in self._floorplan_rails:
            return self._route_sparse(
                net, ports, waypoints, margin, width_um=width_um, via_size_um=via_size_um, coupling_aware=coupling_aware
            )

        self._prepare()
        ps = [p for p in self.ports if p.net == net] if ports is None else list(ports)
        mlo, mhi = self._tech["routing"]["margin_range_um"]
        if not mlo <= margin <= mhi:
            raise ValueError(f"Routing margin must be in [{mlo}, {mhi}] um, got {margin}.")
        for point in waypoints or []:
            if len(point) != 3 or point[2] not in self._tech["routing"]["levels"]:
                raise ValueError(f"Waypoint must be (x, y, metal_layer in {self._tech['routing']['levels']}), got {point!r}.")
            wx, wy = self._check_coord(point[0], "waypoint_x"), self._check_coord(point[1], "waypoint_y")
            ps.append(Port(net, wx, wy, point[2], device="waypoint", terminal="WP"))
        if len(ps) < 2:
            return

        pitch = float(self._tech["routing"]["track_pitch_um"])
        steps = math.ceil(margin / pitch)
        allps = self.ports + ps
        g = self._backend.grid_um
        xs = sorted(set(round(v / g) * g for p in allps for v in [p.x] + [p.x + i * pitch for i in range(-steps, steps + 1)]))
        ys = sorted(set(round(v / g) * g for p in allps for v in [p.y] + [p.y + i * pitch for i in range(-steps, steps + 1)]))

        x0, y0, x1, y1 = getattr(self, "_routing_bounds", (-math.inf, -math.inf, math.inf, math.inf))
        xs = [x for x in xs if x0 + 0.3 - 1e-9 <= x <= x1 - 0.3 + 1e-9]
        ys = [y for y in ys if y0 + 0.2 - 1e-9 <= y <= y1 - 0.2 + 1e-9]
        xset = {round(x, 6) for x in xs}
        yset = {round(y, 6) for y in ys}
        outside = [p for p in ps if round(p.x, 6) not in xset or round(p.y, 6) not in yset]
        if outside:
            raise make_access_error(
                "Terminal outside required physical pin boundary",
                net=net,
                pins=outside,
                blockers=[],
                stage="route_boundary",
                layout_bbox_um=self._layout_bbox_um(),
                hint=f"Keep terminals at least 0.3 um (x) / 0.2 um (y) inside frozen external_pin bounds {(x0, y0, x1, y1)}.",
            )

        xi = {round(x, 6): i for i, x in enumerate(xs)}
        yi = {round(y, 6): j for j, y in enumerate(ys)}
        obstacles = {lev: k.Region() for lev in (3, 4)}
        wide_obs = {lev: k.Region() for lev in (3, 4)}
        for (other, lev), r in list(self._fixed.items()) + list(self._reserved.items()):
            if other != net and lev in (3, 4):
                if other in self._wide_metal_nets.get(lev, set()):
                    rn, rw = self._split_wide_region(r)
                    obstacles[lev] += rn
                    wide_obs[lev] += rw
                else:
                    obstacles[lev] += r
        norm_obs_raw = {lev: obstacles[lev].merged() for lev in (3, 4)}
        wide_obs_raw = {lev: wide_obs[lev].merged() for lev in (3, 4)}
        raw_obstacles = {lev: (norm_obs_raw[lev] + wide_obs_raw[lev]).merged() for lev in (3, 4)}
        has_wide = width_um > 0.30 + 1e-6 or any(not wide_obs_raw[lev].is_empty() for lev in (3, 4))
        if not has_wide:
            for lev in obstacles:
                obstacles[lev] = raw_obstacles[lev].sized(449, 449, 2)
        else:
            hw_nm = round(width_um * 500)
            base_sp = 405 if width_um >= 1.45 else 305
            for lev in (3, 4):
                reg = norm_obs_raw[lev].sized(hw_nm + base_sp - 1, hw_nm + base_sp - 1, 2)
                if not wide_obs_raw[lev].is_empty():
                    reg = reg + wide_obs_raw[lev].sized(hw_nm + 405 - 1, hw_nm + 405 - 1, 2)
                obstacles[lev] = reg.merged()
        point_blocked = {lev: _grid_blocked(r, xs, ys) for lev, r in obstacles.items()}
        edge_blocked = {lev: _grid_blocked(r, xs, ys, edge=lev) for lev, r in obstacles.items()}
        # TSUMIKI API v1.0: Coupling-aware empty-track preference between distinct non-power signal nets
        # (prefer >= 1 empty track gap inside layout channels; avoid expanding outer chip halo).
        near_sig_edge: dict[int, Any] = {3: None, 4: None}
        core_bb = self._core_placement_bounds()
        if coupling_aware and not self._is_power_net(net) and width_um <= 0.60 + 1e-6:
            prox_nm = round((width_um / 2.0 + 0.85) * 1000)
            core_win = k.Region(
                k.Box(
                    round((core_bb[0] - 0.7) * 1000),
                    round((core_bb[1] - 0.7) * 1000),
                    round((core_bb[2] + 0.7) * 1000),
                    round((core_bb[3] + 0.7) * 1000),
                )
            )
            for lev in (3, 4):
                sig_reg = k.Region()
                for (other, l), r in self._fixed.items():
                    if l == lev and other != net and other != "PCellBlock" and not self._is_power_net(other):
                        sig_reg += r
                if not sig_reg.is_empty():
                    dx_p, dy_p = (100, prox_nm) if lev == 3 else (prox_nm, 100)
                    prox_reg = (sig_reg.merged().sized(dx_p, dy_p, 2) & core_win).merged()
                    if not prox_reg.is_empty():
                        near_sig_edge[lev] = _grid_blocked(prox_reg, xs, ys, edge=lev)
        via_free = {}
        dense_via_blocked = (
            _grid_via_blocked((raw_obstacles[3] + raw_obstacles[4]).merged(), xs, ys)
            if not has_wide
            else None
        )
        via_base_sp = 405 if width_um >= 1.45 else 300
        via_hw = max(300, round(width_um * 500))
        via_hh = max(200, round(width_um * 500))

        def via_allowed(i, j):
            if dense_via_blocked is not None:
                return not bool(dense_via_blocked[i, j])
            if (i, j) not in via_free:
                x, y = round(xs[i] * 1000), round(ys[j] * 1000)
                landing = k.Region(k.Box(x - via_hw, y - via_hh, x + via_hw, y + via_hh))
                window = k.Region(k.Box(x - via_hw - 410, y - via_hh - 410, x + via_hw + 410, y + via_hh + 410))
                ok_v = True
                for lev in (3, 4):
                    rn = norm_obs_raw[lev] & window
                    if not rn.is_empty():
                        if not (rn & landing).is_empty() or not rn.separation_check(landing, via_base_sp, False, k.Region.Euclidian).is_empty():
                            ok_v = False
                            break
                    rw = wide_obs_raw[lev] & window
                    if not rw.is_empty():
                        if not (rw & landing).is_empty() or not rw.separation_check(landing, 405, False, k.Region.Euclidian).is_empty():
                            ok_v = False
                            break
                via_free[i, j] = ok_v
            return via_free[i, j]

        free = {}
        edge_free = {}
        node_limit = int(self._tech["routing"]["search_node_limit"])
        tree = {(ps[0].layer, xi[round(ps[0].x, 6)], yi[round(ps[0].y, 6)])}
        for p in ps[1:]:
            start = (p.layer, xi[round(p.x, 6)], yi[round(p.y, 6)])
            queue = [(0.0, 0, start)]
            prev = {start: None}
            cost = {start: 0.0}
            counter = itertools.count()
            closed = set()
            targets = {(t[1], t[2]) for t in tree}
            tx = {a for a, b in targets}
            ty = {b for a, b in targets}
            if len(tx) == 1:
                xx = xs[next(iter(tx))]
                lo = min(ys[b] for a, b in targets)
                hi = max(ys[b] for a, b in targets)

                def heuristic(i, j):
                    return abs(xs[i] - xx) + max(lo - ys[j], 0.0, ys[j] - hi)
            elif len(ty) == 1:
                yy = ys[next(iter(ty))]
                lo = min(xs[a] for a, b in targets)
                hi = max(xs[a] for a, b in targets)

                def heuristic(i, j):
                    return abs(ys[j] - yy) + max(lo - xs[i], 0.0, xs[i] - hi)
            else:
                distance = _track_distance(xs, ys, targets)

                def heuristic(i, j):
                    return float(distance[i, j])

            def allowed(v):
                if v not in free:
                    free[v] = (
                        not bool(point_blocked[v[0]][v[1], v[2]])
                        if point_blocked[v[0]] is not None
                        else (
                            obstacles[v[0]]
                            & k.Region(
                                k.Box(
                                    round(xs[v[1]] * 1000) - 1,
                                    round(ys[v[2]] * 1000) - 1,
                                    round(xs[v[1]] * 1000) + 1,
                                    round(ys[v[2]] * 1000) + 1,
                                )
                            )
                        ).is_empty()
                    )
                return free[v]

            target = None
            while queue:
                _, _, v = heapq.heappop(queue)
                if v in closed:
                    continue
                closed.add(v)
                if v in tree:
                    target = v
                    break
                lev, i, j = v
                opts = [(lev, i - 1, j), (lev, i + 1, j)] if lev == 3 else [(lev, i, j - 1), (lev, i, j + 1)]
                opts.append((7 - lev, i, j))
                for u in opts:
                    if not (0 <= u[1] < len(xs) and 0 <= u[2] < len(ys)) or not allowed(u):
                        continue
                    if u[0] != lev and not via_allowed(i, j):
                        continue
                    if u[0] == lev:
                        edge = (lev, min(i, u[1]), min(j, u[2]), max(i, u[1]), max(j, u[2]))
                        if edge not in edge_free:
                            if edge_blocked[lev] is not None:
                                edge_free[edge] = not bool(edge_blocked[lev][min(i, u[1]), min(j, u[2])])
                            else:
                                seg = k.Region(
                                    k.Box(
                                        round(min(xs[i], xs[u[1]]) * 1000),
                                        round(min(ys[j], ys[u[2]]) * 1000),
                                        round(max(xs[i], xs[u[1]]) * 1000) + 1,
                                        round(max(ys[j], ys[u[2]]) * 1000) + 1,
                                    )
                                )
                                edge_free[edge] = (seg & obstacles[lev]).is_empty()
                        if not edge_free[edge]:
                            continue
                    step = abs(xs[i] - xs[u[1]]) + abs(ys[j] - ys[u[2]])
                    coupling_pen = 0.0
                    if u[0] == lev and near_sig_edge[lev] is not None:
                        if near_sig_edge[lev][min(i, u[1]), min(j, u[2])]:
                            coupling_pen = 0.30 * step
                        elif (
                            xs[u[1]] < core_bb[0] - 0.7
                            or xs[u[1]] > core_bb[2] + 0.7
                            or ys[u[2]] < core_bb[1] - 0.7
                            or ys[u[2]] > core_bb[3] + 0.7
                        ):
                            coupling_pen = 0.35 * step
                    nc = cost[v] + step + coupling_pen + (1.0 if lev != u[0] else 0.0)
                    if nc < cost.get(u, 1e30):
                        cost[u] = nc
                        prev[u] = v
                        heapq.heappush(queue, (nc + heuristic(u[1], u[2]), next(counter), u))
                if len(prev) > node_limit:
                    raise self._diagnose_astar_failure(
                        "Dense routing search limit", net, p, ps, tree, closed, xs, ys, "route_dense_limit"
                    )
            if target is None:
                raise self._diagnose_astar_failure(
                    "No dense route", net, p, ps, tree, closed, xs, ys, "route_dense"
                )
            path = []
            q = target
            while q is not None:
                path.append(q)
                q = prev[q]
            self._draw_path(net, [(l, xs[i], ys[j]) for l, i, j in path], width_um=width_um, via_size_um=via_size_um)
            tree.update(path)

    def _route_sparse(
        self,
        net: str,
        ports=None,
        waypoints=None,
        margin: float = 2.8,
        *,
        width_um: float = 0.30,
        via_size_um: float | None = None,
        coupling_aware: bool = True,
    ):
        self._prepare()
        ps = [p for p in self.ports if p.net == net] if ports is None else list(ports)
        mlo, mhi = self._tech["routing"]["margin_range_um"]
        if not mlo <= margin <= mhi:
            raise ValueError(f"Routing margin must be in [{mlo}, {mhi}] um, got {margin}.")
        for point in waypoints or []:
            if len(point) != 3 or point[2] not in self._tech["routing"]["levels"]:
                raise ValueError(f"Waypoint must be (x, y, metal_layer in {self._tech['routing']['levels']}), got {point!r}.")
            wx, wy = self._check_coord(point[0], "waypoint_x"), self._check_coord(point[1], "waypoint_y")
            ps.append(Port(net, wx, wy, point[2], device="waypoint", terminal="WP"))
        if len(ps) < 2:
            return
        external = self._external_pins.get(net)
        if self._mim_router:
            ps = sorted(ps, key=lambda p: (p != external, -p.layer))
        pitch = float(self._tech["routing"]["track_pitch_um"])
        g = self._backend.grid_um
        steps = math.ceil(margin / pitch)
        xs = sorted(set(round(v / g) * g for p in ps for v in [p.x] + [p.x + i * pitch for i in range(-steps, steps + 1)]))
        ys = sorted(set(round(v / g) * g for p in ps for v in [p.y] + [p.y + i * pitch for i in range(-steps, steps + 1)]))
        xs = sorted(set(xs) | {p.x for p in self.ports})
        ys = sorted(set(ys) | {p.y for p in self.ports})
        dbu = self._backend.dbu_um
        if self._mim_router or self._mim_count >= 1:
            edge_x = set()
            edge_y = set()
            for lev in (3, 4):
                region = k.Region()
                for (other, layer), r in list(self._fixed.items()) + list(self._reserved.items()):
                    if other != net and layer == lev:
                        region += r
                for poly in region.merged().each():
                    b = poly.bbox()
                    for offset in (0.455, 0.605):
                        edge_x.update([self.snap(b.left * dbu - offset), self.snap(b.right * dbu + offset)])
                    for offset in (0.455, 0.505):
                        edge_y.update([self.snap(b.bottom * dbu - offset), self.snap(b.top * dbu + offset)])
            xs = sorted(set(xs) | edge_x)
            ys = sorted(set(ys) | edge_y)

        x0, y0, x1, y1 = getattr(self, "_routing_bounds", (-math.inf, -math.inf, math.inf, math.inf))
        xs = [x for x in xs if x0 + 0.3 - 1e-9 <= x <= x1 - 0.3 + 1e-9]
        ys = [y for y in ys if y0 + 0.2 - 1e-9 <= y <= y1 - 0.2 + 1e-9]
        xset = {round(x, 6) for x in xs}
        yset = {round(y, 6) for y in ys}
        outside = [p for p in ps if round(p.x, 6) not in xset or round(p.y, 6) not in yset]
        if outside:
            raise make_access_error(
                "Terminal outside required physical pin boundary",
                net=net,
                pins=outside,
                blockers=[],
                stage="route_sparse_boundary",
                layout_bbox_um=self._layout_bbox_um(),
            )

        xi = {round(x, 6): i for i, x in enumerate(xs)}
        yi = {round(y, 6): j for j, y in enumerate(ys)}
        obstacles = {lev: k.Region() for lev in (3, 4)}
        wide_obs = {lev: k.Region() for lev in (3, 4)}
        for (other, lev), r in list(self._fixed.items()) + list(self._reserved.items()):
            if other != net and lev in (3, 4):
                if other in self._wide_metal_nets.get(lev, set()):
                    rn, rw = self._split_wide_region(r)
                    obstacles[lev] += rn
                    wide_obs[lev] += rw
                else:
                    obstacles[lev] += r
        norm_obs_raw = {lev: obstacles[lev].merged() for lev in (3, 4)}
        wide_obs_raw = {lev: wide_obs[lev].merged() for lev in (3, 4)}
        raw_obstacles = {lev: (norm_obs_raw[lev] + wide_obs_raw[lev]).merged() for lev in (3, 4)}
        has_wide = width_um > 0.30 + 1e-6 or any(not wide_obs_raw[lev].is_empty() for lev in (3, 4))
        if not has_wide:
            for lev in obstacles:
                obstacles[lev] = raw_obstacles[lev].sized(449, 449, 2)
            via_forbidden = (raw_obstacles[3] + raw_obstacles[4]).merged().sized(600, 500, 2)
        else:
            hw_nm = round(width_um * 500)
            base_sp = 405 if width_um >= 1.45 else 305
            for lev in (3, 4):
                reg = norm_obs_raw[lev].sized(hw_nm + base_sp - 1, hw_nm + base_sp - 1, 2)
                if not wide_obs_raw[lev].is_empty():
                    reg = reg + wide_obs_raw[lev].sized(hw_nm + 405 - 1, hw_nm + 405 - 1, 2)
                obstacles[lev] = reg.merged()
            via_hw = max(300, hw_nm)
            via_hh = max(200, hw_nm)
            vf = (norm_obs_raw[3] + norm_obs_raw[4]).merged().sized(via_hw + base_sp, via_hh + base_sp, 2)
            w_all = (wide_obs_raw[3] + wide_obs_raw[4]).merged()
            if not w_all.is_empty():
                vf = (vf + w_all.sized(via_hw + 405, via_hh + 405, 2)).merged()
            via_forbidden = vf
        point_blocked = {lev: _grid_blocked(r, xs, ys) for lev, r in obstacles.items()}
        edge_blocked = {lev: _grid_blocked(r, xs, ys, edge=lev) for lev, r in obstacles.items()}
        # TSUMIKI API v1.0: Coupling-aware empty-track preference between distinct non-power signal nets
        # (prefer >= 1 empty track gap inside layout channels; avoid expanding outer chip halo).
        near_sig_edge: dict[int, Any] = {3: None, 4: None}
        core_bb = self._core_placement_bounds()
        if coupling_aware and not self._is_power_net(net) and width_um <= 0.60 + 1e-6:
            prox_nm = round((width_um / 2.0 + 0.85) * 1000)
            core_win = k.Region(
                k.Box(
                    round((core_bb[0] - 0.7) * 1000),
                    round((core_bb[1] - 0.7) * 1000),
                    round((core_bb[2] + 0.7) * 1000),
                    round((core_bb[3] + 0.7) * 1000),
                )
            )
            for lev in (3, 4):
                sig_reg = k.Region()
                for (other, l), r in self._fixed.items():
                    if l == lev and other != net and other != "PCellBlock" and not self._is_power_net(other):
                        sig_reg += r
                if not sig_reg.is_empty():
                    dx_p, dy_p = (100, prox_nm) if lev == 3 else (prox_nm, 100)
                    prox_reg = (sig_reg.merged().sized(dx_p, dy_p, 2) & core_win).merged()
                    if not prox_reg.is_empty():
                        near_sig_edge[lev] = _grid_blocked(prox_reg, xs, ys, edge=lev)
        via_free = {}
        via_blocked = _grid_blocked(via_forbidden, xs, ys)

        def via_allowed(i, j):
            if (i, j) not in via_free:
                x, y = round(xs[i] * 1000), round(ys[j] * 1000)
                via_free[i, j] = (
                    not bool(via_blocked[i, j])
                    if via_blocked is not None
                    else (via_forbidden & k.Region(k.Box(x - 1, y - 1, x + 1, y + 1))).is_empty()
                )
            return via_free[i, j]

        free = {}
        edge_free = {}
        node_limit = int(self._tech["routing"]["search_node_limit"])
        tree = {(ps[0].layer, xi[round(ps[0].x, 6)], yi[round(ps[0].y, 6)])}
        pending = list(ps[1:])
        while pending:
            p = (
                min(pending, key=lambda pt: min(abs(pt.x - xs[t[1]]) + abs(pt.y - ys[t[2]]) for t in tree))
                if self._mim_router
                else pending[0]
            )
            pending.remove(p)
            start = (p.layer, xi[round(p.x, 6)], yi[round(p.y, 6)])
            queue = [(0.0, 0, start)]
            prev = {start: None}
            cost = {start: 0.0}
            counter = itertools.count()
            closed = set()
            targets = {(t[1], t[2]) for t in tree}
            tx = {a for a, b in targets}
            ty = {b for a, b in targets}
            if len(tx) == 1:
                xx = xs[next(iter(tx))]
                lo = min(ys[b] for a, b in targets)
                hi = max(ys[b] for a, b in targets)

                def heuristic(i, j):
                    return abs(xs[i] - xx) + max(lo - ys[j], 0.0, ys[j] - hi)
            elif len(ty) == 1:
                yy = ys[next(iter(ty))]
                lo = min(xs[a] for a, b in targets)
                hi = max(xs[a] for a, b in targets)

                def heuristic(i, j):
                    return abs(ys[j] - yy) + max(lo - xs[i], 0.0, xs[i] - hi)
            else:
                distance = _track_distance(xs, ys, targets)

                def heuristic(i, j):
                    return float(distance[i, j])

            def allowed(v):
                if v not in free:
                    free[v] = (
                        not bool(point_blocked[v[0]][v[1], v[2]])
                        if point_blocked[v[0]] is not None
                        else (
                            obstacles[v[0]]
                            & k.Region(
                                k.Box(
                                    round(xs[v[1]] * 1000) - 1,
                                    round(ys[v[2]] * 1000) - 1,
                                    round(xs[v[1]] * 1000) + 1,
                                    round(ys[v[2]] * 1000) + 1,
                                )
                            )
                        ).is_empty()
                    )
                return free[v]

            target = None
            while queue:
                _, _, v = heapq.heappop(queue)
                if v in closed:
                    continue
                closed.add(v)
                if v in tree:
                    target = v
                    break
                lev, i, j = v
                opts = [(lev, i - 1, j), (lev, i + 1, j)] if lev == 3 else [(lev, i, j - 1), (lev, i, j + 1)]
                opts.append((7 - lev, i, j))
                for u in opts:
                    if not (0 <= u[1] < len(xs) and 0 <= u[2] < len(ys)) or not allowed(u):
                        continue
                    if u[0] != lev and not via_allowed(i, j):
                        continue
                    if u[0] == lev:
                        edge = (lev, min(i, u[1]), min(j, u[2]), max(i, u[1]), max(j, u[2]))
                        if edge not in edge_free:
                            if edge_blocked[lev] is not None:
                                edge_free[edge] = not bool(edge_blocked[lev][min(i, u[1]), min(j, u[2])])
                            else:
                                seg = k.Region(
                                    k.Box(
                                        round(min(xs[i], xs[u[1]]) * 1000),
                                        round(min(ys[j], ys[u[2]]) * 1000),
                                        round(max(xs[i], xs[u[1]]) * 1000) + 1,
                                        round(max(ys[j], ys[u[2]]) * 1000) + 1,
                                    )
                                )
                                edge_free[edge] = (seg & obstacles[lev]).is_empty()
                        if not edge_free[edge]:
                            continue
                    step = abs(xs[i] - xs[u[1]]) + abs(ys[j] - ys[u[2]])
                    coupling_pen = 0.0
                    if u[0] == lev and near_sig_edge[lev] is not None:
                        if near_sig_edge[lev][min(i, u[1]), min(j, u[2])]:
                            coupling_pen = 0.30 * step
                        elif (
                            xs[u[1]] < core_bb[0] - 0.7
                            or xs[u[1]] > core_bb[2] + 0.7
                            or ys[u[2]] < core_bb[1] - 0.7
                            or ys[u[2]] > core_bb[3] + 0.7
                        ):
                            coupling_pen = 0.35 * step
                    nc = cost[v] + step + coupling_pen + (1.0 if lev != u[0] else 0.0)
                    if nc < cost.get(u, 1e30):
                        cost[u] = nc
                        prev[u] = v
                        heapq.heappush(queue, (nc + heuristic(u[1], u[2]), next(counter), u))
                if len(prev) > node_limit:
                    raise self._diagnose_astar_failure(
                        "Dense routing search limit", net, p, ps, tree, closed, xs, ys, "route_sparse_limit"
                    )
            if target is None:
                raise self._diagnose_astar_failure(
                    "No dense route", net, p, ps, tree, closed, xs, ys, "route_sparse"
                )
            path = []
            q = target
            while q is not None:
                path.append(q)
                q = prev[q]
            self._draw_path(net, [(l, xs[i], ys[j]) for l, i, j in path], width_um=width_um, via_size_um=via_size_um)
            if net not in self._floorplan_rails or p is ps[1] or (p.device and p.device.startswith("rail:")):
                tree.update(path)

    def _upgrade_wide_trunks_and_rail_vias(self):
        """DRC-safe post-route trunk widening and multi-cut via upgrade at wide M3/M4 crossings."""
        if not self._net_rules and not self._floorplan_rails:
            return
        # 1. Widen any routed segment of a net_rule net that had to step down near congested pins
        # Cache foreign metal regions ONCE per (net, lev) instead of re-merging on every segment!
        for net, rule in self._net_rules.items():
            target_w = float(rule["width"])
            if target_w <= 0.30 + 1e-6:
                continue
            segs = list(self._routed_segments.get(net, []))
            if not segs:
                continue
            cand_ws = []
            for w in (target_w, 1.4, 1.2, 1.0, 0.8, 0.6):
                w = self.snap(w)
                if 0.59 <= w <= target_w + 1e-6 and w not in cand_ws:
                    cand_ws.append(w)
            foreign_cache = {lev: self._foreign_upper_regions(net, lev, post_route=True) for lev in (3, 4)}
            # Pre-size foreign keepouts once per (lev, is_wide) so every segment check is a fast box overlap!
            keepout_cache: dict[tuple[int, bool], k.Region] = {}
            for lev in (3, 4):
                norm, wide = foreign_cache[lev]
                for is_wide in (False, True):
                    sp_norm = 405 if is_wide else 305
                    ko = k.Region()
                    if not norm.is_empty():
                        ko += norm.sized(sp_norm, sp_norm, 2)
                    if not wide.is_empty():
                        ko += wide.sized(405, 405, 2)
                    keepout_cache[(lev, is_wide)] = ko.merged()
            use_wide_power = bool(self._power_buses) or (target_w >= 0.60 - 1e-6 and self._is_power_net(net))
            for lev, x0, y0, x1, y1 in segs:
                widened = False
                for w in cand_ws:
                    hw = w / 2.0
                    box_cands = [
                        k.Box(
                            round((min(x0, x1) - hw) * 1000),
                            round((min(y0, y1) - hw) * 1000),
                            round((max(x0, x1) + hw) * 1000),
                            round((max(y0, y1) + hw) * 1000),
                        )
                    ]
                    if use_wide_power and lev == 3 and abs(y0 - y1) < 1e-6:
                        for sh_y in (-0.08, 0.08, -0.15, 0.15):
                            if abs(sh_y) <= hw - 0.15 + 1e-6:
                                box_cands.append(
                                    k.Box(
                                        round((min(x0, x1) - 0.15) * 1000),
                                        round((y0 + sh_y - hw) * 1000),
                                        round((max(x0, x1) + 0.15) * 1000),
                                        round((y0 + sh_y + hw) * 1000),
                                    )
                                )
                    elif use_wide_power and lev == 4 and abs(x0 - x1) < 1e-6:
                        for sh_x in (-0.08, 0.08, -0.15, 0.15):
                            if abs(sh_x) <= hw - 0.15 + 1e-6:
                                box_cands.append(
                                    k.Box(
                                        round((x0 + sh_x - hw) * 1000),
                                        round((min(y0, y1) - 0.15) * 1000),
                                        round((x0 + sh_x + hw) * 1000),
                                        round((max(y0, y1) + 0.15) * 1000),
                                    )
                                )
                    for box in box_cands:
                        reg = k.Region(box)
                        if (keepout_cache[(lev, w >= 1.45)] & reg).is_empty():
                            self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(box)
                            self._record_fixed(net, lev, reg, f"wide_trunk:{net}")
                            if w >= 1.45:
                                self._wide_metal_nets[lev].add(net)
                            widened = True
                            break
                    if widened:
                        break
            # Also widen any 0.6x0.4 pin/via landing pads on power_bus/power_ring nets to >=0.6x0.6 where DRC-clear
            if use_wide_power and target_w >= 0.60 - 1e-6:
                pad_pts: dict[int, set[tuple[float, float]]] = {3: set(), 4: set()}
                for p in self.ports:
                    if p.net == net and p.layer in (3, 4):
                        pad_pts[p.layer].add((p.x, p.y))
                for vx, vy in self._via3.get(net, []):
                    pad_pts[3].add((vx, vy))
                    pad_pts[4].add((vx, vy))
                for lev in (3, 4):
                    ko = keepout_cache[(lev, False)]
                    own_cur = self._fixed.get((net, lev), k.Region()).merged()
                    for px, py in sorted(pad_pts[lev]):
                        cands_p = [
                            k.Box(round((px - 0.30) * 1000), round((py - 0.30) * 1000), round((px + 0.30) * 1000), round((py + 0.30) * 1000)),
                            k.Box(round((px - 0.30) * 1000), round((py - 0.40) * 1000), round((px + 0.30) * 1000), round((py + 0.20) * 1000)),
                            k.Box(round((px - 0.30) * 1000), round((py - 0.20) * 1000), round((px + 0.30) * 1000), round((py + 0.40) * 1000)),
                        ]
                        for pbox in cands_p:
                            preg = k.Region(pbox)
                            if not (ko & preg).is_empty():
                                continue
                            local_own = (own_cur & k.Region(pbox.enlarged(450))).merged()
                            if not local_own.is_empty():
                                base_sp_errs = local_own.space_check(305, False, k.Region.Euclidian).count()
                                new_sp_errs = (local_own + preg).merged().space_check(305, False, k.Region.Euclidian).count()
                                if new_sp_errs > base_sp_errs:
                                    continue
                            self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(pbox)
                            self._record_fixed(net, lev, preg, f"wide_pad:{net}")
                            own_cur = (own_cur + preg).merged()
                            break

        # 2. Insert multi-cut M3<->M4 via arrays at un-via'd wide M3/M4 crossings (e.g. floorplan rails)
        dbu = self._backend.dbu_um
        target_nets = sorted(set(self._floorplan_rails) | set(self._net_rules))
        for net in target_nets:
            r3 = self._fixed.get((net, 3))
            r4 = self._fixed.get((net, 4))
            if r3 is None or r4 is None or r3.is_empty() or r4.is_empty():
                continue
            rule_vsz = float(self._net_rules.get(net, {}).get("via_size", 1.2))
            if rule_vsz < 0.79:
                continue
            overlap = (r3.merged() & r4.merged()).merged()
            for poly in overlap.each():
                bb = poly.bbox()
                ow = bb.width() * dbu
                oh = bb.height() * dbu
                if ow < 0.78 or oh < 0.78:
                    continue
                cx = self.snap(bb.center().x * dbu)
                cy = self.snap(bb.center().y * dbu)
                prev_v3 = self._via3.get(net, [])
                if any(abs(cx - a) < 0.45 and abs(cy - b) < 0.45 for a, b in prev_v3):
                    continue
                sz = self.snap(min(ow, oh, rule_vsz, 1.5))
                if sz < 0.79:
                    continue
                mc = self._select_multicut_via(net, cx, cy, 3, 4, sz)
                if mc is not None:
                    src, cell, chosen_sz = mc
                    b = cell.bbox()
                    tr = k.Trans(round(cx * 1000 - (b.left + b.right) / 2), round(cy * 1000 - (b.bottom + b.top) / 2))
                    self._insert(src, cell, cx - (b.left + b.right) * 0.0005, cy - (b.bottom + b.top) * 0.0005)
                    self._via3.setdefault(net, []).append((cx, cy))
                    self._record_via_cut_centers(self._via3, net, src, cell, tr, "via3")
                    for lev in (3, 4):
                        self._pad(net, lev, cx, cy, w=max(0.6, chosen_sz), h=max(0.4, chosen_sz), owner=f"rail_via:{net}")
                        if chosen_sz >= 1.45:
                            self._wide_metal_nets[lev].add(net)

        # 3. TSUMIKI API v1.0: DRC-safe cleanup of any residual <0.60 um ears/stubs on wide power nets
        # (e.g. a 0.38 um via pad or asymmetric widening ear sticking out of a 1.0-1.4 um power drop)
        for net, rule in self._net_rules.items():
            if float(rule["width"]) < 0.60 - 1e-6 or not (bool(self._power_buses) or self._is_power_net(net)):
                continue
            for lev in (3, 4):
                cur = self._fixed.get((net, lev))
                if cur is None or cur.is_empty():
                    continue
                cur_m = cur.merged()
                narrow = cur_m.width_check(599, False, k.Region.Euclidian)
                if narrow.is_empty():
                    continue
                norm, wide = self._foreign_upper_regions(net, lev, post_route=True)
                ko = k.Region()
                if not norm.is_empty():
                    ko += norm.sized(305, 305, 2)
                if not wide.is_empty():
                    ko += wide.sized(405, 405, 2)
                ko = ko.merged()
                for _pass in range(2):
                    narrow = cur_m.width_check(599, False, k.Region.Euclidian)
                    if narrow.is_empty():
                        break
                    changed = False
                    for ep in narrow.each():
                        eb = ep.bbox()
                        w_nm = eb.width()
                        h_nm = eb.height()
                        target_w_nm = max(w_nm, 605)
                        target_h_nm = max(h_nm, 605)
                        # Try expanding centered, or anchored on each edge (snapped to 5 nm grid)
                        def _snap5_lo(v: int) -> int:
                            return (v // 5) * 5

                        def _snap5_hi(v: int) -> int:
                            return ((v + 4) // 5) * 5

                        dx_need = max(0, target_w_nm - w_nm)
                        dy_need = max(0, target_h_nm - h_nm)
                        x_opts = (
                            [(_snap5_lo(eb.left - dx_need // 2), _snap5_hi(eb.right + (dx_need - dx_need // 2))),
                             (_snap5_lo(eb.left), _snap5_hi(eb.left + target_w_nm)),
                             (_snap5_lo(eb.right - target_w_nm), _snap5_hi(eb.right))]
                            if dx_need > 0
                            else [(eb.left, eb.right)]
                        )
                        y_opts = (
                            [(_snap5_lo(eb.bottom - dy_need // 2), _snap5_hi(eb.top + (dy_need - dy_need // 2))),
                             (_snap5_lo(eb.bottom), _snap5_hi(eb.bottom + target_h_nm)),
                             (_snap5_lo(eb.top - target_h_nm), _snap5_hi(eb.top))]
                            if dy_need > 0
                            else [(eb.bottom, eb.top)]
                        )
                        fixed_ep = False
                        for lx, rx in x_opts:
                            for by, ty in y_opts:
                                fbox = k.Box(lx, by, rx, ty)
                                freg = k.Region(fbox)
                                if not (ko & freg).is_empty():
                                    continue
                                local_own = (cur_m & k.Region(fbox.enlarged(450))).merged()
                                merged_local = (local_own + freg).merged()
                                if not merged_local.space_check(305, False, k.Region.Euclidian).is_empty():
                                    continue
                                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(fbox)
                                self._record_fixed(net, lev, freg, f"wide_ear_fix:{net}")
                                cur_m = (cur_m + freg).merged()
                                changed = True
                                fixed_ep = True
                                break
                            if fixed_ep:
                                break
                    if not changed:
                        break

    # ------------------------------------------------------------------
    # TSUMIKI API v1.0: Differential Pair Symmetric Routing & Stitched Shielding
    # ------------------------------------------------------------------
    def _snapshot_routing_state(self) -> dict[str, Any]:
        return {
            "ly": self.ly.dup(),
            "fixed": {key: r.dup() for key, r in self._fixed.items()},
            "upper_owners": {key: r.dup() for key, r in self._upper_metal_owners.items()},
            "via3": {n: list(v) for n, v in self._via3.items()},
            "via2": {n: list(v) for n, v in self._via2.items()},
            "routed_segs": {n: list(v) for n, v in self._routed_segments.items()},
            "wide_nets": {lv: set(s) for lv, s in self._wide_metal_nets.items()},
        }

    def _restore_routing_state(self, snap: dict[str, Any]) -> None:
        self.ly = snap["ly"].dup()
        self.top = self.ly.cell("TOP")
        self._fixed = {key: r.dup() for key, r in snap["fixed"].items()}
        self._upper_metal_owners = {key: r.dup() for key, r in snap["upper_owners"].items()}
        self._via3 = {n: list(v) for n, v in snap["via3"].items()}
        self._via2 = {n: list(v) for n, v in snap["via2"].items()}
        self._routed_segments = {n: list(v) for n, v in snap["routed_segs"].items()}
        self._wide_metal_nets = {lv: set(s) for lv, s in snap["wide_nets"].items()}

    def _route_guided_single(
        self,
        net: str,
        margin: float,
        *,
        width_um: float = 0.30,
        via_size_um: float | None = None,
        pref_xs: set[float] | None = None,
        pref_ys: set[float] | None = None,
        avoid_m3_ys: set[float] | None = None,
        dir_sign: int = 0,
    ) -> None:
        """A* single-net router with symmetric tie-breaking and preferred-track guidance."""
        self._prepare()
        ps = [p for p in self.ports if p.net == net]
        if len(ps) < 2:
            return
        pitch = float(self._tech["routing"]["track_pitch_um"])
        g = self._backend.grid_um
        steps = math.ceil(margin / pitch)
        allps = ps if (self._mim_router or len(self.ports) > int(self._tech["routing"]["sparse_port_threshold"]) or net in self._floorplan_rails) else (self.ports + ps)
        xs_set = {round(v / g) * g for p in allps for v in [p.x] + [p.x + i * pitch for i in range(-steps, steps + 1)]}
        ys_set = {round(v / g) * g for p in allps for v in [p.y] + [p.y + i * pitch for i in range(-steps, steps + 1)]}
        xs_set |= {p.x for p in self.ports}
        ys_set |= {p.y for p in self.ports}
        px_r = {round(self.snap(x), 6) for x in (pref_xs or ())}
        py_r = {round(self.snap(y), 6) for y in (pref_ys or ())}
        xs_set |= px_r
        ys_set |= py_r

        x0, y0, x1, y1 = getattr(self, "_routing_bounds", (-math.inf, -math.inf, math.inf, math.inf))
        xs = sorted(x for x in xs_set if x0 + 0.3 - 1e-9 <= x <= x1 - 0.3 + 1e-9)
        ys = sorted(y for y in ys_set if y0 + 0.2 - 1e-9 <= y <= y1 - 0.2 + 1e-9)
        xi = {round(x, 6): i for i, x in enumerate(xs)}
        yi = {round(y, 6): j for j, y in enumerate(ys)}
        if any(round(p.x, 6) not in xi or round(p.y, 6) not in yi for p in ps):
            raise RuntimeError(f"Guided route terminal outside routing bounds for {net!r}")

        obstacles = {lev: k.Region() for lev in (3, 4)}
        wide_obs = {lev: k.Region() for lev in (3, 4)}
        for (other, lev), r in list(self._fixed.items()) + list(self._reserved.items()):
            if other != net and lev in (3, 4):
                if other in self._wide_metal_nets.get(lev, set()):
                    rn, rw = self._split_wide_region(r)
                    obstacles[lev] += rn
                    wide_obs[lev] += rw
                else:
                    obstacles[lev] += r
        raw_obstacles = {lev: (obstacles[lev] + wide_obs[lev]).merged() for lev in (3, 4)}
        hw_nm = round(width_um * 500)
        base_sp = 405 if width_um >= 1.45 else 305
        for lev in (3, 4):
            reg = obstacles[lev].merged().sized(hw_nm + base_sp - 1, hw_nm + base_sp - 1, 2)
            if not wide_obs[lev].is_empty():
                reg = reg + wide_obs[lev].merged().sized(hw_nm + 405 - 1, hw_nm + 405 - 1, 2)
            obstacles[lev] = reg.merged()
        via_sp = 405 if (width_um >= 1.45 or any(not wide_obs[lev].is_empty() for lev in (3, 4))) else 305
        via_hw = max(300, hw_nm)
        via_hh = max(200, hw_nm)
        via_forbidden = (raw_obstacles[3] + raw_obstacles[4]).merged().sized(via_hw + via_sp, via_hh + via_sp, 2)
        point_blocked = {lev: _grid_blocked(r, xs, ys) for lev, r in obstacles.items()}
        edge_blocked = {lev: _grid_blocked(r, xs, ys, edge=lev) for lev, r in obstacles.items()}
        via_blocked = _grid_blocked(via_forbidden, xs, ys)

        pref_xi = {xi[x] for x in px_r if x in xi}
        pref_yi = {yi[y] for y in py_r if y in yi}
        avoid_yi = {yi[round(self.snap(y), 6)] for y in (avoid_m3_ys or ()) if round(self.snap(y), 6) in yi}

        def via_allowed(i: int, j: int) -> bool:
            if via_blocked is not None:
                return not bool(via_blocked[i, j])
            x_nm, y_nm = round(xs[i] * 1000), round(ys[j] * 1000)
            return (via_forbidden & k.Region(k.Box(x_nm - 1, y_nm - 1, x_nm + 1, y_nm + 1))).is_empty()

        free: dict[tuple[int, int, int], bool] = {}
        edge_free: dict[tuple[int, int, int, int, int], bool] = {}
        node_limit = int(self._tech["routing"]["search_node_limit"])
        tree = {(ps[0].layer, xi[round(ps[0].x, 6)], yi[round(ps[0].y, 6)])}

        def allowed(v):
            if v not in free:
                free[v] = (
                    not bool(point_blocked[v[0]][v[1], v[2]])
                    if point_blocked[v[0]] is not None
                    else (
                        obstacles[v[0]]
                        & k.Region(
                            k.Box(
                                round(xs[v[1]] * 1000) - 1,
                                round(ys[v[2]] * 1000) - 1,
                                round(xs[v[1]] * 1000) + 1,
                                round(ys[v[2]] * 1000) + 1,
                            )
                        )
                    ).is_empty()
                )
            return free[v]

        for p in ps[1:]:
            start = (p.layer, xi[round(p.x, 6)], yi[round(p.y, 6)])
            queue = [(0.0, 0, start)]
            prev = {start: None}
            cost = {start: 0.0}
            counter = itertools.count()
            closed = set()
            targets = {(t[1], t[2]) for t in tree}
            distance = _track_distance(xs, ys, targets)

            target = None
            while queue:
                _, _, v = heapq.heappop(queue)
                if v in closed:
                    continue
                closed.add(v)
                if v in tree:
                    target = v
                    break
                lev, i, j = v
                if lev == 3:
                    opts = [(lev, i + 1, j), (lev, i - 1, j)] if dir_sign > 0 else [(lev, i - 1, j), (lev, i + 1, j)]
                else:
                    opts = [(lev, i, j - 1), (lev, i, j + 1)]
                opts.append((7 - lev, i, j))
                for u in opts:
                    if not (0 <= u[1] < len(xs) and 0 <= u[2] < len(ys)) or not allowed(u):
                        continue
                    if u[0] != lev and not via_allowed(i, j):
                        continue
                    if u[0] == lev:
                        edge = (lev, min(i, u[1]), min(j, u[2]), max(i, u[1]), max(j, u[2]))
                        if edge not in edge_free:
                            if edge_blocked[lev] is not None:
                                edge_free[edge] = not bool(edge_blocked[lev][min(i, u[1]), min(j, u[2])])
                            else:
                                seg = k.Region(
                                    k.Box(
                                        round(min(xs[i], xs[u[1]]) * 1000),
                                        round(min(ys[j], ys[u[2]]) * 1000),
                                        round(max(xs[i], xs[u[1]]) * 1000) + 1,
                                        round(max(ys[j], ys[u[2]]) * 1000) + 1,
                                    )
                                )
                                edge_free[edge] = (seg & obstacles[lev]).is_empty()
                        if not edge_free[edge]:
                            continue
                    step = abs(xs[i] - xs[u[1]]) + abs(ys[j] - ys[u[2]])
                    penalty = 0.0
                    if u[0] == lev:
                        if lev == 3:
                            if avoid_yi and j in avoid_yi:
                                penalty = 2.0 * step
                            elif pref_yi and j not in pref_yi:
                                penalty = 0.08 * step
                        elif lev == 4 and pref_xi and i not in pref_xi:
                            penalty = 0.08 * step
                    nc = cost[v] + step + penalty + (1.0 if lev != u[0] else 0.0)
                    if nc < cost.get(u, 1e30):
                        cost[u] = nc
                        prev[u] = v
                        heapq.heappush(queue, (nc + float(distance[u[1], u[2]]), next(counter), u))
                if len(prev) > node_limit:
                    raise RuntimeError(f"Guided route search limit for {net!r}")
            if target is None:
                raise RuntimeError(f"No guided route for {net!r}")
            path = []
            q = target
            while q is not None:
                path.append(q)
                q = prev[q]
            self._draw_path(net, [(l, xs[i], ys[j]) for l, i, j in path], width_um=width_um, via_size_um=via_size_um)
            tree.update(path)

    def _try_exact_mirror_diff_pair(
        self,
        net_p: str,
        net_n: str,
        ps_p: list[Port],
        ps_n: list[Port],
        two_ax_nm: int,
        eff_spacing: float,
        margin: float,
        width_um: float,
        via_size_um: float | None,
    ) -> bool:
        """Strategy A: exact mirror-symmetric joint routing with 0.000 um length & M4 asymmetry."""
        if len(ps_p) != len(ps_n) or len(ps_p) < 2:
            return False
        half_wire_gap_nm = max(round(eff_spacing * 500), round((width_um + 0.31) * 500))
        half_via_gap_nm = max(460, round((max(0.6, via_size_um or 0.38) + 0.31) * 500))
        ax_nm_f = two_ax_nm / 2.0

        # Require all net_p ports strictly on one side of the mirror axis and exact 1-to-1 mirrored net_n ports
        signs = [(-1 if round(p.x * 1000) < ax_nm_f else 1) for p in ps_p]
        if len(set(signs)) != 1:
            return False
        side_sign = signs[0]
        if any(side_sign * (round(p.x * 1000) - ax_nm_f) < half_wire_gap_nm - 2 for p in ps_p):
            return False

        unmatched = list(ps_n)
        for p in ps_p:
            mx_nm = two_ax_nm - round(p.x * 1000)
            py_nm = round(p.y * 1000)
            match_idx = None
            for idx, q in enumerate(unmatched):
                if q.layer == p.layer and abs(round(q.x * 1000) - mx_nm) <= 10 and abs(round(q.y * 1000) - py_nm) <= 10:
                    match_idx = idx
                    break
            if match_idx is None:
                return False
            unmatched.pop(match_idx)

        pitch = float(self._tech["routing"]["track_pitch_um"])
        g = self._backend.grid_um
        steps = math.ceil(margin / pitch)
        xs_set = {round(v / g) * g for p in ps_p for v in [p.x] + [p.x + i * pitch for i in range(-steps, steps + 1)]}
        ys_set = {round(v / g) * g for p in ps_p for v in [p.y] + [p.y + i * pitch for i in range(-steps, steps + 1)]}
        xs_set |= {p.x for p in self.ports} | {self.snap((two_ax_nm - round(p.x * 1000)) * 0.001) for p in self.ports}
        ys_set |= {p.y for p in self.ports}
        # Inject clean paired tracks straddling the symmetry axis at eff_spacing/2 + k*pitch
        for k_step in range(steps + 1):
            x_cand = self.snap((ax_nm_f + side_sign * (half_wire_gap_nm + round(k_step * pitch * 1000))) * 0.001)
            xs_set.add(x_cand)

        x0, y0, x1, y1 = getattr(self, "_routing_bounds", (-math.inf, -math.inf, math.inf, math.inf))

        def _x_valid(xv: float) -> bool:
            x_nm = round(xv * 1000)
            if side_sign * (x_nm - ax_nm_f) < half_wire_gap_nm - 2:
                return False
            mx_um = (two_ax_nm - x_nm) * 0.001
            return (x0 + 0.3 - 1e-9 <= xv <= x1 - 0.3 + 1e-9) and (x0 + 0.3 - 1e-9 <= mx_um <= x1 - 0.3 + 1e-9)

        xs = sorted(x for x in xs_set if _x_valid(x))
        ys = sorted(y for y in ys_set if y0 + 0.2 - 1e-9 <= y <= y1 - 0.2 + 1e-9)
        xi = {round(x, 6): i for i, x in enumerate(xs)}
        yi = {round(y, 6): j for j, y in enumerate(ys)}
        if any(round(p.x, 6) not in xi or round(p.y, 6) not in yi for p in ps_p):
            return False

        # Build symmetrized obstacles: obs_sym = obs_p + mirror_x(obs_n)
        m_tr = k.Trans(2, True, two_ax_nm, 0)
        obs_norm = {lev: k.Region() for lev in (3, 4)}
        obs_wide = {lev: k.Region() for lev in (3, 4)}
        for (other, lev), r in list(self._fixed.items()) + list(self._reserved.items()):
            if lev not in (3, 4):
                continue
            is_w = other in self._wide_metal_nets.get(lev, set())
            if other != net_p:
                (obs_wide[lev] if is_w else obs_norm[lev]).insert(r)
            if other != net_n:
                (obs_wide[lev] if is_w else obs_norm[lev]).insert(r.transformed(m_tr))
        raw_obs = {lev: (obs_norm[lev] + obs_wide[lev]).merged() for lev in (3, 4)}
        hw_nm = round(width_um * 500)
        base_sp = 405 if width_um >= 1.45 else 305
        obstacles = {}
        for lev in (3, 4):
            reg = obs_norm[lev].merged().sized(hw_nm + base_sp - 1, hw_nm + base_sp - 1, 2)
            if not obs_wide[lev].is_empty():
                reg = reg + obs_wide[lev].merged().sized(hw_nm + 405 - 1, hw_nm + 405 - 1, 2)
            obstacles[lev] = reg.merged()
        via_sp = 405 if (width_um >= 1.45 or any(not obs_wide[lev].is_empty() for lev in (3, 4))) else 305
        via_hw = max(300, hw_nm)
        via_hh = max(200, hw_nm)
        via_forbidden = (raw_obs[3] + raw_obs[4]).merged().sized(via_hw + via_sp, via_hh + via_sp, 2)
        point_blocked = {lev: _grid_blocked(r, xs, ys) for lev, r in obstacles.items()}
        edge_blocked = {lev: _grid_blocked(r, xs, ys, edge=lev) for lev, r in obstacles.items()}
        via_blocked = _grid_blocked(via_forbidden, xs, ys)

        def via_allowed(i: int, j: int) -> bool:
            if abs(round(xs[i] * 1000) - ax_nm_f) < half_via_gap_nm - 2:
                return False
            if via_blocked is not None:
                return not bool(via_blocked[i, j])
            x_nm, y_nm = round(xs[i] * 1000), round(ys[j] * 1000)
            return (via_forbidden & k.Region(k.Box(x_nm - 1, y_nm - 1, x_nm + 1, y_nm + 1))).is_empty()

        free: dict[tuple[int, int, int], bool] = {}
        edge_free: dict[tuple[int, int, int, int, int], bool] = {}
        node_limit = min(int(self._tech["routing"]["search_node_limit"]), 50000)
        tree = {(ps_p[0].layer, xi[round(ps_p[0].x, 6)], yi[round(ps_p[0].y, 6)])}

        def allowed(v):
            if v not in free:
                free[v] = (
                    not bool(point_blocked[v[0]][v[1], v[2]])
                    if point_blocked[v[0]] is not None
                    else (
                        obstacles[v[0]]
                        & k.Region(
                            k.Box(
                                round(xs[v[1]] * 1000) - 1,
                                round(ys[v[2]] * 1000) - 1,
                                round(xs[v[1]] * 1000) + 1,
                                round(ys[v[2]] * 1000) + 1,
                            )
                        )
                    ).is_empty()
                )
            return free[v]

        drawn_paths: list[list[tuple[int, float, float]]] = []
        for p in ps_p[1:]:
            start = (p.layer, xi[round(p.x, 6)], yi[round(p.y, 6)])
            queue = [(0.0, 0, start)]
            prev = {start: None}
            cost = {start: 0.0}
            counter = itertools.count()
            closed = set()
            targets = {(t[1], t[2]) for t in tree}
            distance = _track_distance(xs, ys, targets)

            target = None
            while queue:
                _, _, v = heapq.heappop(queue)
                if v in closed:
                    continue
                closed.add(v)
                if v in tree:
                    target = v
                    break
                lev, i, j = v
                opts = [(lev, i - 1, j), (lev, i + 1, j)] if lev == 3 else [(lev, i, j - 1), (lev, i, j + 1)]
                opts.append((7 - lev, i, j))
                for u in opts:
                    if not (0 <= u[1] < len(xs) and 0 <= u[2] < len(ys)) or not allowed(u):
                        continue
                    if u[0] != lev and not via_allowed(i, j):
                        continue
                    if u[0] == lev:
                        edge = (lev, min(i, u[1]), min(j, u[2]), max(i, u[1]), max(j, u[2]))
                        if edge not in edge_free:
                            if edge_blocked[lev] is not None:
                                edge_free[edge] = not bool(edge_blocked[lev][min(i, u[1]), min(j, u[2])])
                            else:
                                seg = k.Region(
                                    k.Box(
                                        round(min(xs[i], xs[u[1]]) * 1000),
                                        round(min(ys[j], ys[u[2]]) * 1000),
                                        round(max(xs[i], xs[u[1]]) * 1000) + 1,
                                        round(max(ys[j], ys[u[2]]) * 1000) + 1,
                                    )
                                )
                                edge_free[edge] = (seg & obstacles[lev]).is_empty()
                        if not edge_free[edge]:
                            continue
                    nc = cost[v] + abs(xs[i] - xs[u[1]]) + abs(ys[j] - ys[u[2]]) + (1.0 if lev != u[0] else 0.0)
                    if nc < cost.get(u, 1e30):
                        cost[u] = nc
                        prev[u] = v
                        heapq.heappush(queue, (nc + float(distance[u[1], u[2]]), next(counter), u))
                if len(prev) > node_limit:
                    return False
            if target is None:
                return False
            path = []
            q = target
            while q is not None:
                path.append(q)
                q = prev[q]
            tree.update(path)
            drawn_paths.append([(l, xs[i], ys[j]) for l, i, j in path])

        # Commit exact mirrored paths for both net_p and net_n
        for path_p in drawn_paths:
            path_n = [(l, self.snap((two_ax_nm - round(x * 1000)) * 0.001), y) for l, x, y in path_p]
            self._draw_path(net_p, path_p, width_um=width_um, via_size_um=via_size_um)
            self._draw_path(net_n, path_n, width_um=width_um, via_size_um=via_size_um)

        # Final sanity DRC check between net_p and net_n on M3/M4
        for lev in (3, 4):
            rp = self._fixed.get((net_p, lev))
            rn = self._fixed.get((net_n, lev))
            if rp is not None and rn is not None and not rp.is_empty() and not rn.is_empty():
                if not (rp & rn).is_empty() or not rp.separation_check(rn, 305, False, k.Region.Euclidian).is_empty():
                    return False
        return True

    def _route_diff_pair(self, pair: dict[str, Any], margin: float) -> None:
        """Route a registered differential pair symmetrically with graceful fallback (TSUMIKI API v1.0)."""
        self._prepare()
        net_p = pair["net_p"]
        net_n = pair["net_n"]
        ps_p = [p for p in self.ports if p.net == net_p]
        ps_n = [p for p in self.ports if p.net == net_n]
        if len(ps_p) < 2 and len(ps_n) < 2:
            return
        if len(ps_p) < 2:
            self.route(net_n, margin=margin)
            return
        if len(ps_n) < 2:
            self.route(net_p, margin=margin)
            return

        rp = self._net_rules.get(net_p)
        rn = self._net_rules.get(net_n)
        w_p = float(rp["width"]) if rp else 0.30
        w_n = float(rn["width"]) if rn else 0.30
        vsz_p = float(rp["via_size"]) if rp else None
        vsz_n = float(rn["via_size"]) if rn else None
        pitch = float(self._tech["routing"]["track_pitch_um"])
        # TSUMIKI API v1.0: Raise default diff_pair center-to-center spacing from 0.70 -> 1.00 um
        eff_spacing = float(pair["spacing"]) if pair.get("spacing") is not None else max(1.00, max(w_p, w_n) + 0.70)

        mean_xp = sum(p.x for p in ps_p) / len(ps_p)
        mean_xn = sum(p.x for p in ps_n) / len(ps_n)
        if pair.get("axis") is not None:
            two_ax_nm = round(2.0 * float(pair["axis"]) * 1000)
        else:
            # Compute exact integer-nm 2*axis from paired centroids (exact on 5 nm grid)
            avg_sum_nm = round((mean_xp + mean_xn) * 1000)
            two_ax_nm = round(avg_sum_nm / 5) * 5
        ax_um = two_ax_nm * 0.0005

        snap = self._snapshot_routing_state()

        # Strategy A: exact mirror-symmetric joint routing (zero M3/M4 asymmetry)
        if abs(w_p - w_n) < 1e-6 and vsz_p == vsz_n:
            sp_trials = [eff_spacing]
            if pair.get("spacing") is None and eff_spacing > pitch + 1e-6:
                sp_trials.append(max(pitch, max(w_p, w_n) + 0.40))
            for sp_try in sp_trials:
                try:
                    if self._try_exact_mirror_diff_pair(
                        net_p, net_n, ps_p, ps_n, two_ax_nm, sp_try, margin, w_p, vsz_p
                    ):
                        return
                except RuntimeError:
                    pass
                self._restore_routing_state(snap)

        # Strategy B: mirror/parallel track-guided paired routing
        # When interdigitated/collinear ports share a Y row (e.g. ABBA INP/INN gates),
        # split symmetrically above (+eff_spacing) and below (-eff_spacing) to eliminate
        # the classic 0.6 um^2 M4 jog asymmetry between first- and second-routed nets.
        y_shared = {round(p.y, 4) for p in ps_p} & {round(q.y, 4) for q in ps_n}
        opposite_sides_pn = (max(p.x for p in ps_p) < ax_um and min(q.x for q in ps_n) > ax_um) or (
            min(p.x for p in ps_p) > ax_um and max(q.x for q in ps_n) < ax_um
        )
        if y_shared and not opposite_sides_pn:
            try:
                pref_ys_p = {self.snap(y + eff_spacing) for y in y_shared}
                pref_ys_n = {self.snap(y - eff_spacing) for y in y_shared}
                self._route_guided_single(
                    net_p,
                    margin,
                    width_um=w_p,
                    via_size_um=vsz_p,
                    pref_ys=pref_ys_p,
                    avoid_m3_ys=y_shared,
                    dir_sign=-1,
                )
                segs_p = self._routed_segments.get(net_p, [])
                xs_p = {round(x0, 6) for lv, x0, y0, x1, y1 in segs_p if lv == 4 and abs(x0 - x1) < 1e-6}
                pref_xs_n = {self.snap((two_ax_nm - round(x * 1000)) * 0.001) for x in xs_p}
                self._route_guided_single(
                    net_n,
                    margin,
                    width_um=w_n,
                    via_size_um=vsz_n,
                    pref_xs=pref_xs_n,
                    pref_ys=pref_ys_n,
                    avoid_m3_ys=y_shared,
                    dir_sign=1,
                )
                return
            except RuntimeError:
                self._restore_routing_state(snap)

        try:
            # Route smaller-pin-count net first so its clean trunk guides the partner
            first_net, second_net = (net_n, net_p) if len(ps_n) < len(ps_p) else (net_p, net_n)
            first_ps, second_ps = (ps_n, ps_p) if first_net == net_n else (ps_p, ps_n)
            w_first, vsz_first = (w_n, vsz_n) if first_net == net_n else (w_p, vsz_p)
            w_second, vsz_second = (w_p, vsz_p) if first_net == net_n else (w_n, vsz_n)
            mean_x1 = sum(p.x for p in first_ps) / len(first_ps)
            dir1 = -1 if mean_x1 <= ax_um else 1
            dir2 = -dir1

            self._route_guided_single(
                first_net, margin, width_um=w_first, via_size_um=vsz_first, dir_sign=dir1
            )
            segs1 = self._routed_segments.get(first_net, [])
            xs1 = {round(x0, 6) for lv, x0, y0, x1, y1 in segs1 if lv == 4 and abs(x0 - x1) < 1e-6}
            ys1 = {round(y0, 6) for lv, x0, y0, x1, y1 in segs1 if lv == 3 and abs(y0 - y1) < 1e-6}
            opposite_sides = (max(p.x for p in first_ps) < ax_um and min(p.x for p in second_ps) > ax_um) or (
                min(p.x for p in first_ps) > ax_um and max(p.x for p in second_ps) < ax_um
            )
            if opposite_sides:
                pref_xs = {self.snap((two_ax_nm - round(x * 1000)) * 0.001) for x in xs1}
                pref_ys = set(ys1)
            else:
                pref_xs = {self.snap((two_ax_nm - round(x * 1000)) * 0.001) for x in xs1} | {
                    self.snap(x + s * eff_spacing) for x in xs1 for s in (-1, 1)
                }
                pref_ys = {self.snap(y + s * eff_spacing) for y in ys1 for s in (-1, 1)}
            self._route_guided_single(
                second_net,
                margin,
                width_um=w_second,
                via_size_um=vsz_second,
                pref_xs=pref_xs,
                pref_ys=pref_ys,
                dir_sign=dir2,
            )
            return
        except RuntimeError:
            self._restore_routing_state(snap)

        # Strategy C: graceful fallback to standard routing (never breaks solvability)
        self.route(net_p, margin=margin)
        self.route(net_n, margin=margin)

    def _apply_shield_nets(self) -> None:
        """Add DRC-clean, strictly-stitched flanking shield wires along long M3/M4 trunks (TSUMIKI API v1.0).

        Zero-floating-island guarantee: a shield segment is ONLY committed if it physically
        stitches to existing `shield` metal (same-layer overlap/extension or DRC-clear via34).
        In TSUMIKI API v1.0, registered `diff_pair()` nets automatically receive 0.60 um flanking VSS
        shields wherever channel space permits, and all power-net shields/straps/pads strictly
        preserve >= 0.60 um width (never violating power_wide_ok).
        """
        self._shield_segments_placed = {}
        eff_shields: dict[str, dict[str, Any]] = {net: dict(cfg) for net, cfg in self._shield_nets.items()}
        for pair in self._diff_pairs:
            sh_opt = pair.get("shield", True)
            if sh_opt is False or sh_opt is None:
                continue
            if isinstance(sh_opt, str):
                sh_net = sh_opt
            else:
                sh_net = None
                for cand in ("VSS", "GND", "AVSS", "VGND"):
                    if (cand, 3) in self._fixed or (cand, 4) in self._fixed:
                        sh_net = cand
                        break
            if sh_net is None:
                continue
            for dnet in (pair["net_p"], pair["net_n"]):
                if dnet != sh_net and dnet not in eff_shields:
                    eff_shields[dnet] = {
                        "net": dnet,
                        "shield": sh_net,
                        "gap": 0.35,
                        "width": 0.60 if self._is_power_net(sh_net) else 0.30,
                        "auto_diff_pair": True,
                    }
        if not eff_shields:
            return
        dbu = self._backend.dbu_um
        x_lim0, y_lim0, x_lim1, y_lim1 = getattr(self, "_routing_bounds", (-math.inf, -math.inf, math.inf, math.inf))

        for net, cfg in eff_shields.items():
            shield = cfg["shield"]
            w_sh = float(cfg["width"])
            enforce_wide = self._is_power_net(shield) and w_sh >= 0.60 - 1e-6
            min_w_um = w_sh if enforce_wide else 0.30
            min_w_nm = round(min_w_um * 1000)
            half_s_nm = max(150, round(w_sh * 500)) if enforce_wide else 150
            pad_hw_nm = max(300, half_s_nm)
            pad_hh_nm = max(300, half_s_nm) if enforce_wide else 200
            segs = list(self._routed_segments.get(net, []))
            if not segs:
                continue
            connected = {
                3: self._fixed.get((shield, 3), k.Region()).dup().merged(),
                4: self._fixed.get((shield, 4), k.Region()).dup().merged(),
            }
            if connected[3].is_empty() and connected[4].is_empty():
                continue

            # Merge collinear segments of `net` into maximal straight trunks per layer
            trunks: list[tuple[int, float, float, float]] = []  # (lev, fixed_coord, lo, hi)
            for lev in (3, 4):
                by_track: dict[float, list[tuple[float, float]]] = collections.defaultdict(list)
                for l, x0, y0, x1, y1 in segs:
                    if l != lev:
                        continue
                    if lev == 3 and abs(y0 - y1) < 1e-6:
                        lo, hi = min(x0, x1), max(x0, x1)
                        if hi - lo > 1e-6:
                            by_track[round(y0, 4)].append((lo, hi))
                    elif lev == 4 and abs(x0 - x1) < 1e-6:
                        lo, hi = min(y0, y1), max(y0, y1)
                        if hi - lo > 1e-6:
                            by_track[round(x0, 4)].append((lo, hi))
                for track, intervals in sorted(by_track.items()):
                    intervals.sort()
                    cur_lo, cur_hi = intervals[0]
                    for lo, hi in intervals[1:]:
                        if lo <= cur_hi + 0.01:
                            cur_hi = max(cur_hi, hi)
                        else:
                            if cur_hi - cur_lo >= 1.0:
                                trunks.append((lev, track, cur_lo, cur_hi))
                            cur_lo, cur_hi = lo, hi
                    if cur_hi - cur_lo >= 1.0:
                        trunks.append((lev, track, cur_lo, cur_hi))

            if not trunks:
                continue

            # Build foreign keepout regions for `shield` on M3 and M4 (includes `net` itself!)
            keepouts: dict[int, k.Region] = {}
            for lev in (3, 4):
                norm, wide = self._foreign_upper_regions(shield, lev, post_route=True)
                ko = k.Region()
                if not norm.is_empty():
                    ko += norm.sized(415 if w_sh >= 1.45 else 315, 415 if w_sh >= 1.45 else 315, 2)
                if not wide.is_empty():
                    ko += wide.sized(415, 415, 2)
                keepouts[lev] = ko.merged()

            def _own_spacing_ok(cand_reg: k.Region, lev: int) -> bool:
                if not (cand_reg & keepouts[lev]).is_empty():
                    return False
                if connected[lev].is_empty():
                    return True
                cb = cand_reg.bbox().enlarged(800)
                local_own = (connected[lev] & k.Region(cb)).merged()
                if local_own.is_empty():
                    return True
                merged = (local_own + cand_reg).merged()
                if not merged.space_check(305, False, k.Region.Euclidian).is_empty():
                    return False
                if not merged.width_check(299, False, k.Region.Euclidian).is_empty():
                    return False
                if enforce_wide:
                    base_errs = local_own.width_check(min_w_nm - 1, False, k.Region.Euclidian).count()
                    new_errs = merged.width_check(min_w_nm - 1, False, k.Region.Euclidian).count()
                    if new_errs > base_errs:
                        return False
                return True

            def _via34_point_clear(vx: float, vy: float, extra_lev: int | None = None, extra_reg: k.Region | None = None, extra_other_reg: k.Region | None = None) -> bool:
                if any(
                    abs(vx - a) < 0.42 and abs(vy - b) < 0.42
                    for pts in self._via3.values()
                    for a, b in pts
                ):
                    return False
                pad = k.Region(
                    k.Box(
                        round(vx * 1000) - pad_hw_nm,
                        round(vy * 1000) - pad_hh_nm,
                        round(vx * 1000) + pad_hw_nm,
                        round(vy * 1000) + pad_hh_nm,
                    )
                )
                r3 = pad
                r4 = pad
                if extra_reg is not None and extra_lev == 3:
                    r3 = (r3 + extra_reg).merged()
                elif extra_reg is not None and extra_lev == 4:
                    r4 = (r4 + extra_reg).merged()
                if extra_other_reg is not None and extra_lev == 3:
                    r4 = (r4 + extra_other_reg).merged()
                elif extra_other_reg is not None and extra_lev == 4:
                    r3 = (r3 + extra_other_reg).merged()
                return _own_spacing_ok(r3, 3) and _own_spacing_ok(r4, 4)

            def _commit_shield_box(box: k.Box, lev: int) -> None:
                reg = k.Region(box)
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(box)
                self._record_fixed(shield, lev, reg, f"shield:{net}")
                connected[lev] = (connected[lev] + reg).merged()

            def _commit_shield_via34(vx: float, vy: float) -> None:
                self._via(shield, vx, vy, 3, 4, via_size=0.38)
                if enforce_wide:
                    w_pad = max(0.60, w_sh)
                    for lv in (3, 4):
                        self._pad(shield, lv, vx, vy, w=w_pad, h=w_pad, owner=f"shield:{net}")
                connected[3] = (connected[3] + self._fixed.get((shield, 3), k.Region())).merged()
                connected[4] = (connected[4] + self._fixed.get((shield, 4), k.Region())).merged()

            w_net = max(0.30, float(self._net_rules.get(net, {}).get("width", 0.30)))
            placed_count = 0

            for lev, track, lo, hi in trunks:
                eff_gap = max(
                    float(cfg["gap"]) if cfg["gap"] is not None else 0.40,
                    0.45 if (w_net >= 1.45 or net in self._wide_metal_nets.get(lev, set())) else 0.35,
                )
                offset = self.snap(w_net / 2.0 + eff_gap + w_sh / 2.0)
                hw_nm = round(w_sh * 500)
                other_lev = 7 - lev

                for side in (-1, 1):
                    sc = self.snap(track + side * offset)
                    if lev == 3:
                        c_lo = max(lo, x_lim0 + 0.3 + w_sh / 2.0) if math.isfinite(x_lim0) else lo
                        c_hi = min(hi, x_lim1 - 0.3 - w_sh / 2.0) if math.isfinite(x_lim1) else hi
                        if math.isfinite(y_lim0) and sc < y_lim0 + 0.2 + w_sh / 2.0:
                            continue
                        if math.isfinite(y_lim1) and sc > y_lim1 - 0.2 - w_sh / 2.0:
                            continue
                        if c_hi - c_lo < 1.0:
                            continue
                        flank = k.Region(
                            k.Box(round(c_lo * 1000), round(sc * 1000) - hw_nm, round(c_hi * 1000), round(sc * 1000) + hw_nm)
                        )
                    else:
                        c_lo = max(lo, y_lim0 + 0.2 + w_sh / 2.0) if math.isfinite(y_lim0) else lo
                        c_hi = min(hi, y_lim1 - 0.2 - w_sh / 2.0) if math.isfinite(y_lim1) else hi
                        if math.isfinite(x_lim0) and sc < x_lim0 + 0.3 + w_sh / 2.0:
                            continue
                        if math.isfinite(x_lim1) and sc > x_lim1 - 0.3 - w_sh / 2.0:
                            continue
                        if c_hi - c_lo < 1.0:
                            continue
                        flank = k.Region(
                            k.Box(round(sc * 1000) - hw_nm, round(c_lo * 1000), round(sc * 1000) + hw_nm, round(c_hi * 1000))
                        )

                    clear_reg = (flank - keepouts[lev]).merged()
                    if clear_reg.is_empty():
                        continue
                    for poly in clear_reg.decompose_trapezoids_to_region().each():
                        pb = poly.bbox()
                        pw_um = pb.width() * dbu
                        ph_um = pb.height() * dbu
                        plen = pw_um if lev == 3 else ph_um
                        pthick = ph_um if lev == 3 else pw_um
                        if plen < 1.0 - 1e-6 or pthick < min_w_um - 0.001:
                            continue
                        # Re-snap piece bbox onto 5 nm grid inward
                        p_box = k.Box(
                            ((pb.left + 4) // 5) * 5,
                            ((pb.bottom + 4) // 5) * 5,
                            (pb.right // 5) * 5,
                            (pb.top // 5) * 5,
                        )
                        if p_box.width() < (1000 if lev == 3 else min_w_nm) or p_box.height() < (min_w_nm if lev == 3 else 1000):
                            continue
                        p_reg = k.Region(p_box)
                        if not _own_spacing_ok(p_reg, lev):
                            continue

                        # S1: Direct same-layer overlap with connected shield metal
                        touch = (p_reg & connected[lev]).merged()
                        if not touch.is_empty():
                            tb = touch.bbox()
                            if tb.width() >= max(295, min_w_nm - 5) and tb.height() >= max(295, min_w_nm - 5):
                                _commit_shield_box(p_box, lev)
                                placed_count += 1
                                continue

                        # S2: Short same-layer extension (up to 6.0 um) along trunk axis into connected[lev]
                        stitched = False
                        if not connected[lev].is_empty():
                            for ext_dir in (-1, 1):
                                if lev == 3:
                                    probe = k.Box(
                                        p_box.left - 6000 if ext_dir < 0 else p_box.right,
                                        p_box.bottom,
                                        p_box.left if ext_dir < 0 else p_box.right + 6000,
                                        p_box.top,
                                    )
                                else:
                                    probe = k.Box(
                                        p_box.left,
                                        p_box.bottom - 6000 if ext_dir < 0 else p_box.top,
                                        p_box.right,
                                        p_box.bottom if ext_dir < 0 else p_box.top + 6000,
                                    )
                                hit = (k.Region(probe) & connected[lev]).merged()
                                if hit.is_empty():
                                    continue
                                # Pick nearest contact point
                                hb = hit.bbox()
                                ov_nm = max(300, min_w_nm)
                                if lev == 3:
                                    ext_box = k.Box(
                                        min(p_box.left, hb.right - ov_nm) if ext_dir < 0 else p_box.left,
                                        p_box.bottom,
                                        p_box.right if ext_dir < 0 else max(p_box.right, hb.left + ov_nm),
                                        p_box.top,
                                    )
                                else:
                                    ext_box = k.Box(
                                        p_box.left,
                                        min(p_box.bottom, hb.top - ov_nm) if ext_dir < 0 else p_box.bottom,
                                        p_box.right,
                                        p_box.top if ext_dir < 0 else max(p_box.top, hb.bottom + ov_nm),
                                    )
                                ext_box = k.Box(
                                    (ext_box.left // 5) * 5,
                                    (ext_box.bottom // 5) * 5,
                                    ((ext_box.right + 4) // 5) * 5,
                                    ((ext_box.top + 4) // 5) * 5,
                                )
                                ext_reg = k.Region(ext_box)
                                if not (ext_reg & connected[lev]).is_empty() and _own_spacing_ok(ext_reg, lev):
                                    _commit_shield_box(ext_box, lev)
                                    placed_count += 1
                                    stitched = True
                                    break
                        if stitched:
                            continue

                        # S2b: Perpendicular same-layer strap (up to 6.0 um) on `lev` directly into connected[lev]
                        if not connected[lev].is_empty():
                            if lev == 3:
                                anchors = [
                                    (p_box.center().x, p_box.center().y),
                                    (p_box.left + half_s_nm, p_box.center().y),
                                    (p_box.right - half_s_nm, p_box.center().y),
                                ]
                            else:
                                anchors = [
                                    (p_box.center().x, p_box.center().y),
                                    (p_box.center().x, p_box.bottom + half_s_nm),
                                    (p_box.center().x, p_box.top - half_s_nm),
                                ]
                            ov_nm = max(300, min_w_nm)
                            for ax_nm, ay_nm in anchors:
                                ax_nm = (ax_nm // 5) * 5
                                ay_nm = (ay_nm // 5) * 5
                                for pdir in (-1, 1):
                                    if lev == 3:
                                        probe = k.Box(
                                            ax_nm - half_s_nm,
                                            p_box.bottom - 6000 if pdir < 0 else p_box.top,
                                            ax_nm + half_s_nm,
                                            p_box.bottom if pdir < 0 else p_box.top + 6000,
                                        )
                                    else:
                                        probe = k.Box(
                                            p_box.left - 6000 if pdir < 0 else p_box.right,
                                            ay_nm - half_s_nm,
                                            p_box.left if pdir < 0 else p_box.right + 6000,
                                            ay_nm + half_s_nm,
                                        )
                                    hit = (k.Region(probe) & connected[lev]).merged()
                                    if hit.is_empty():
                                        continue
                                    hb = hit.bbox()
                                    if lev == 3:
                                        s_box = k.Box(
                                            ax_nm - half_s_nm,
                                            min(p_box.bottom, hb.top - ov_nm) if pdir < 0 else p_box.bottom,
                                            ax_nm + half_s_nm,
                                            p_box.top if pdir < 0 else max(p_box.top, hb.bottom + ov_nm),
                                        )
                                    else:
                                        s_box = k.Box(
                                            min(p_box.left, hb.right - ov_nm) if pdir < 0 else p_box.left,
                                            ay_nm - half_s_nm,
                                            p_box.right if pdir < 0 else max(p_box.right, hb.left + ov_nm),
                                            ay_nm + half_s_nm,
                                        )
                                    s_box = k.Box(
                                        (s_box.left // 5) * 5,
                                        (s_box.bottom // 5) * 5,
                                        ((s_box.right + 4) // 5) * 5,
                                        ((s_box.top + 4) // 5) * 5,
                                    )
                                    comb = (p_reg + k.Region(s_box)).merged()
                                    if not (k.Region(s_box) & connected[lev]).is_empty() and _own_spacing_ok(comb, lev):
                                        _commit_shield_box(p_box, lev)
                                        _commit_shield_box(s_box, lev)
                                        placed_count += 1
                                        stitched = True
                                        break
                                if stitched:
                                    break
                        if stitched:
                            continue

                        # S3: Direct cross-layer crossing with connected[other_lev] via a clean M3-M4 via
                        if not connected[other_lev].is_empty():
                            cross = (p_reg & connected[other_lev]).merged()
                            if not cross.is_empty():
                                for cpoly in cross.each():
                                    cb = cpoly.bbox()
                                    vx = self.snap(cb.center().x * dbu)
                                    vy = self.snap(cb.center().y * dbu)
                                    if _via34_point_clear(vx, vy, extra_lev=lev, extra_reg=p_reg):
                                        _commit_shield_box(p_box, lev)
                                        _commit_shield_via34(vx, vy)
                                        placed_count += 1
                                        stitched = True
                                        break
                        if stitched:
                            continue

                        # S4: Short orthogonal 1-via stitch (up to 8.0 um) on other_lev into connected[other_lev]
                        if not connected[other_lev].is_empty():
                            # Sample up to 3 candidate via anchors along the shield piece (center, near ends)
                            end_ins = max(300, half_s_nm)
                            if lev == 3:
                                vy_c = self.snap(p_box.center().y * dbu)
                                v_cands = [
                                    (self.snap(p_box.center().x * dbu), vy_c),
                                    (self.snap((p_box.left + end_ins) * dbu), vy_c),
                                    (self.snap((p_box.right - end_ins) * dbu), vy_c),
                                ]
                            else:
                                vx_c = self.snap(p_box.center().x * dbu)
                                v_cands = [
                                    (vx_c, self.snap(p_box.center().y * dbu)),
                                    (vx_c, self.snap((p_box.bottom + end_ins) * dbu)),
                                    (vx_c, self.snap((p_box.top - end_ins) * dbu)),
                                ]
                            for vx, vy in v_cands:
                                if not _via34_point_clear(vx, vy):
                                    continue
                                vx_nm, vy_nm = round(vx * 1000), round(vy * 1000)
                                for sdir in (-1, 1):
                                    if other_lev == 4:
                                        probe = k.Box(
                                            vx_nm - half_s_nm,
                                            vy_nm - 8000 if sdir < 0 else vy_nm,
                                            vx_nm + half_s_nm,
                                            vy_nm if sdir < 0 else vy_nm + 8000,
                                        )
                                    else:
                                        probe = k.Box(
                                            vx_nm - 8000 if sdir < 0 else vx_nm,
                                            vy_nm - half_s_nm,
                                            vx_nm if sdir < 0 else vx_nm + 8000,
                                            vy_nm + half_s_nm,
                                        )
                                    hit = (k.Region(probe) & connected[other_lev]).merged()
                                    if hit.is_empty():
                                        continue
                                    hb = hit.bbox()
                                    if other_lev == 4:
                                        y_a = min(vy_nm, hb.top - half_s_nm) if sdir < 0 else vy_nm - half_s_nm
                                        y_b = vy_nm + half_s_nm if sdir < 0 else max(vy_nm, hb.bottom + half_s_nm)
                                        stub_box = k.Box(vx_nm - half_s_nm, (y_a // 5) * 5, vx_nm + half_s_nm, ((y_b + 4) // 5) * 5)
                                    else:
                                        x_a = min(vx_nm, hb.right - half_s_nm) if sdir < 0 else vx_nm - half_s_nm
                                        x_b = vx_nm + half_s_nm if sdir < 0 else max(vx_nm, hb.left + half_s_nm)
                                        stub_box = k.Box((x_a // 5) * 5, vy_nm - half_s_nm, ((x_b + 4) // 5) * 5, vy_nm + half_s_nm)
                                    stub_reg = k.Region(stub_box)
                                    if (
                                        not (stub_reg & connected[other_lev]).is_empty()
                                        and _via34_point_clear(vx, vy, extra_lev=lev, extra_reg=p_reg, extra_other_reg=stub_reg)
                                    ):
                                        _commit_shield_box(p_box, lev)
                                        _commit_shield_box(stub_box, other_lev)
                                        _commit_shield_via34(vx, vy)
                                        placed_count += 1
                                        stitched = True
                                        break
                                if stitched:
                                    break
            self._shield_segments_placed[net] = placed_count

    # ------------------------------------------------------------------
    # Harness-only methods (blocked by sandbox AST check in model code)
    # ------------------------------------------------------------------
    def route_all(self, order=None):
        """Harness-only deterministic router (enforces device completeness first)."""
        self.validate_complete()
        bb = self.top.bbox()
        dbu = self._backend.dbu_um
        initial = (bb.left * dbu, bb.bottom * dbu, bb.right * dbu, bb.top * dbu)
        limits = [-math.inf, -math.inf, math.inf, math.inf]
        for net, rule in self._external_pin_rules.items():
            p = self._external_pins.get(net)
            if p is None:
                continue
            idx = {"west": 0, "south": 1, "east": 2, "north": 3}.get(rule.get("edge"))
            if idx is None:
                continue
            pos = p.x if idx in (0, 2) else p.y
            if abs(pos - initial[idx]) <= rule.get("edge_tolerance_um", 0.3) + 1e-9:
                limits[idx] = initial[idx]
        self._routing_bounds = tuple(limits)
        self._prepare()
        nets = sorted({p.net for p in self.ports})
        counts = collections.Counter(p.net for p in self.ports)
        orders = (
            [list(order)]
            if order is not None
            else [
                nets,
                sorted(nets, key=lambda n: (-counts[n], n)),
                sorted(nets, key=lambda n: (counts[n], n)),
                list(reversed(nets)),
                sorted(nets, key=lambda n: (n not in ("VDD", "VSS", "GND"), n)),
                sorted(nets, key=lambda n: (n in ("VDD", "VSS", "GND"), n)),
            ]
        )
        if order is None:
            priority = sorted(self._passive_nets - self._bulk_nets)
            if priority and self._mim_router:
                orders.insert(0, priority + [n for n in nets if n not in priority])
            orders.extend(
                sorted(nets, key=lambda n: hashlib.sha256((str(i) + ":" + n).encode()).digest()) for i in range(4)
            )
            if len(nets) <= 3:
                orders.extend(list(p) for p in itertools.permutations(nets))
            priority_wide = list(self._floorplan_rails) + [
                n for n in self._net_rules if n not in self._floorplan_rails and self._net_rules[n]["width"] >= 0.60
            ]
            if priority_wide:
                wide_orders = [priority_wide + [n for n in ordering if n not in priority_wide] for ordering in orders[:4]]
                orders = wide_orders + orders[:6]
            if self._diff_pairs:
                dp_nets = [n for pair in self._diff_pairs for n in (pair["net_p"], pair["net_n"]) if n in counts]
                dp_orders = [dp_nets + [n for n in ordering if n not in dp_nets] for ordering in orders[:4]]
                orders = dp_orders + orders[:6]

        snap = self._snapshot_routing_state()
        seen = set()
        errors: list[Exception] = []
        self._routing_attempts = []
        attempts = [(ordering, margin) for margin in ([2.8] if order is not None else [2.8, 5.6]) for ordering in orders]
        for ordering, margin in attempts:
            attempt = (tuple(ordering), margin)
            if attempt in seen:
                continue
            seen.add(attempt)
            self._restore_routing_state(snap)
            try:
                routed_in_attempt: set[str] = set()
                ordering_set = set(ordering)
                for net in ordering:
                    if net in routed_in_attempt:
                        continue
                    pair = self._diff_pair_map.get(net)
                    if (
                        pair is not None
                        and pair["net_p"] in ordering_set
                        and pair["net_n"] in ordering_set
                        and pair["net_p"] not in routed_in_attempt
                        and pair["net_n"] not in routed_in_attempt
                    ):
                        self._route_diff_pair(pair, margin=margin)
                        routed_in_attempt.add(pair["net_p"])
                        routed_in_attempt.add(pair["net_n"])
                    else:
                        self.route(net, margin=margin)
                        routed_in_attempt.add(net)
                self._upgrade_wide_trunks_and_rail_vias()
                self._apply_shield_nets()
                self.finish()
                self._routing_attempts.append({"order": ordering, "margin": margin, "pass": True})
                return
            except RuntimeError as e:
                errors.append(e)
                self._routing_attempts.append({"order": ordering, "margin": margin, "pass": False, "error": str(e)})

        last_err = errors[-1]
        details = dict(getattr(last_err, "details", {}))
        details["orders_tried"] = len(seen)
        hint = getattr(last_err, "hint", None)
        raise RoutingError(
            f"Router exhausted {len(seen)} deterministic orders; last failure: {last_err}",
            details=details,
            hint=hint,
        ) from last_err

    def finish(self):
        """Harness-only post-route notch cleanup (identical mask semantics to API24)."""
        self.validate_complete()
        lm_space_nm = round(float(self._tech["lower_metal"]["min_space_um"]) / self._backend.dbu_um)
        for (net, lev), original in self._lower_metal.items():
            if net == "PCellBlock":
                continue
            bridge = original.merged().sized(70).sized(-70) - original
            foreign = k.Region()
            for (other, layer), region in self._lower_metal.items():
                if layer == lev and other != net:
                    foreign += region
            if (
                not bridge.is_empty()
                and (bridge & foreign).is_empty()
                and foreign.separation_check(bridge, lm_space_nm, False, k.Region.Euclidian).is_empty()
                and (original + bridge).merged().width_check(lm_space_nm, False, k.Region.Euclidian).is_empty()
            ):
                self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(bridge)

        physical_graph = None
        if self._mim_wide:
            self._backend._ensure_native()
            physical_graph = self._backend._pins_mod.PinGraph(self.ly, self.top)

        for lev in (3, 4):
            reg = k.Region()
            for (net, l), r in self._fixed.items():
                if l != lev:
                    continue
                base = r.merged().sized(150).sized(-150)
                wide = self._mim_wide.get((net, l))
                if wide is not None and physical_graph is not None:
                    roots = {
                        physical_graph.root(i)
                        for i in physical_graph.by["m" + str(lev)]
                        if not (k.Region(physical_graph.nodes[i][1]) & wide).is_empty()
                    }
                    connected = k.Region()
                    for i in physical_graph.by["m" + str(lev)]:
                        if physical_graph.root(i) in roots:
                            connected.insert(physical_graph.nodes[i][1])
                    connected = (connected & r).merged()
                    extra = connected.sized(200).sized(-200) - r
                    foreign = k.Region()
                    for (other, ll), rr in list(self._fixed.items()) + list(self._reserved.items()):
                        if ll == lev and other != net:
                            foreign += rr
                    for polygon in extra.each():
                        bridge = k.Region(polygon)
                        contacts = (bridge.sized(1) & r).merged()
                        reason = "accept"
                        if contacts.count() < 2:
                            reason = "not_two_disjoint_physical_contacts"
                        elif not (bridge & foreign).is_empty():
                            reason = "foreign_overlap"
                        elif not foreign.separation_check(bridge, 400, False, k.Region.Euclidian).is_empty():
                            reason = "foreign_spacing_below_400nm"
                        if reason == "accept":
                            base += bridge

                    current = base.merged()
                    wide_region = current.sized(-1500).sized(1500) & current
                    narrow_edges = current.edges() - wide_region
                    wide_edges = wide_region.edges().outside_part(current)
                    pairs = wide_edges.separation_check(narrow_edges, 400, False, k.Edges.Euclidian) + wide_edges.space_check(
                        400, False, k.Edges.Euclidian
                    )
                    for pair in pairs.each():
                        b = pair.bbox()
                        box = k.Box(
                            ((b.left - 150) // 5) * 5 - 5,
                            ((b.bottom - 150) // 5) * 5 - 5,
                            ((b.right + 150 + 4) // 5) * 5 + 5,
                            ((b.top + 150 + 4) // 5) * 5 + 5,
                        )
                        bridge = k.Region(box) - base
                        if bridge.is_empty():
                            continue
                        contact_patches = []
                        for edge in (pair.first, pair.second):
                            eb = edge.bbox()
                            probe = k.Region(k.Box(eb.left - 1, eb.bottom - 1, eb.right + 1, eb.top + 1))
                            contact_patches.append((probe & connected).merged())
                        two_contacts = all(not patch.is_empty() for patch in contact_patches) and (
                            contact_patches[0] & contact_patches[1]
                        ).is_empty()
                        reason = "accept"
                        if not two_contacts:
                            reason = "not_two_distinct_edge_local_original_contacts"
                        elif not (bridge & foreign).is_empty():
                            reason = "foreign_overlap"
                        elif not foreign.separation_check(bridge, 400, False, k.Region.Euclidian).is_empty():
                            reason = "foreign_spacing_below_400nm"
                        if reason == "accept" and not (current + k.Region(box)).width_check(
                            300, False, k.Region.Euclidian
                        ).is_empty():
                            reason = "new_width_below_300nm"
                        if reason == "accept":
                            base += bridge
                reg += base
            self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).clear()
            self.top.shapes(self.ly.layer(*self._backend.metal_gds_layer(lev))).insert(reg.merged())

    def pin(self, net: str, p: Port):
        """Harness-only top-level pin label writer (M2)."""
        if net in self._labels:
            raise ValueError(f"Duplicate external label for net {net!r}.")
        ly, dt = self._backend.pin_label_gds_layer(p.layer)
        self.top.shapes(self.ly.layer(ly, dt)).insert(k.Text(net, k.Trans(round(p.x * 1000), round(p.y * 1000))))
        self._labels.add(net)

    def label_ports(self, ports: list[str] | tuple[str, ...] | None = None):
        """Harness-only top-level port labeler (M2)."""
        for net in (self._binding.ports if ports is None else ports):
            p = self._external_pins.get(net) or next((pt for pt in self.ports if pt.net == net), None)
            if p is None:
                missing = self._unplaced_device_ids()
                raise MissingDeviceError(
                    f"Missing physical terminal for task port {net!r}.",
                    details={"port": net, "unplaced": missing},
                    hint=f"Place the devices connected to port {net!r} (unplaced: {missing}).",
                )
            self.pin(net, p)

    def save(self, path: str | Path = "output.gds"):
        """Harness-only GDS writer."""
        self.top.flatten(-1)
        self.ly.write(str(path))
