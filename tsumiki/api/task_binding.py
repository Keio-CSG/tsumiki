"""Task netlist / device binding, diffusion-sharing solver, and structural checks.

This module is strictly PDK-agnostic: it parses the task's public device table
(or SPICE subckt fallback), expands multiplier copies (m > 1) into typed unit
IDs, validates row compatibility and unmerged nf/m active-island grouping, and
deterministically solves diffusion-sharing trails.
"""
from __future__ import annotations

import collections
import difflib
import math
from dataclasses import dataclass
from typing import Any

from .errors import (
    FingerCountError,
    ImpossibleSharingError,
    IncompatibleRowError,
    UnknownDeviceError,
    UnknownNetError,
    WrongConnectionError,
    short_repr,
)


def _close_hint(bad: str, valid: list[str] | tuple[str, ...], *, what: str = "device IDs") -> str:
    """Suggest at most one close typo match without enumerating all valid task IDs/nets (R1)."""
    matches = difflib.get_close_matches(bad, valid, n=1, cutoff=0.5)
    if matches:
        return f"Did you mean {matches[0]!r}? Check {what} in the task prompt."
    return f"Check {what} in the task prompt."


@dataclass(frozen=True)
class DeviceUnit:
    """One logical placement unit (one multiplier copy of a task device)."""

    unit_id: str          # 'M1' if m==1 else 'M1[0]', 'M1[1]', ...
    base_name: str        # task device name, e.g. 'M1'
    copy_index: int       # 0 .. m-1
    m_total: int          # multiplier m of the parent device
    kind: str             # 'nfet', 'pfet', 'mim', 'res', ...
    model: str            # PDK SPICE model string from task
    w: float              # per-finger width (FET) or physical width (passive), um
    l: float              # channel/resistor/cap length, um
    nf: int               # finger count (>=1 for FET; 1 for passive)
    nets: tuple[str, ...] # ordered terminal nets from task
    terminals: dict[str, str]  # terminal_name -> net_name

    @property
    def is_fet(self) -> bool:
        return self.kind in ("nfet", "pfet")

    @property
    def drain(self) -> str:
        return self.terminals["D"]

    @property
    def gate(self) -> str:
        return self.terminals["G"]

    @property
    def source(self) -> str:
        return self.terminals["S"]

    @property
    def body(self) -> str | None:
        return self.terminals.get("B")

    def row_compat_key(self) -> tuple[str, str, float, float, str | None]:
        return (self.kind, self.model, round(self.w, 6), round(self.l, 6), self.body)

    def electrical_signature(self) -> tuple[Any, ...]:
        """Exact signature used by the GDS grader's finger_groups check."""
        if self.is_fet:
            return (
                self.kind,
                round(self.w, 4),
                round(self.l, 4),
                self.gate,
                tuple(sorted([self.drain, self.source])),
                self.body,
            )
        return (
            self.kind,
            self.model,
            round(self.w, 4),
            round(self.l, 4),
            tuple(sorted(self.nets[:2])),
            self.body,
        )

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.unit_id,
            "device_name": self.base_name,
            "copy_index": self.copy_index,
            "m": self.m_total,
            "kind": self.kind,
            "model": self.model,
            "w": self.w,
            "l": self.l,
            "nf": self.nf,
            "terminals": dict(self.terminals),
        }


def parse_spice_devices(netlist: str, subckt: str | None = None) -> tuple[list[dict[str, Any]], list[str]]:
    """Fallback parser if a task provides only SPICE netlist without 'devices' list."""
    lines: list[str] = []
    for raw in netlist.splitlines():
        s = raw.strip()
        if s.startswith("+") and lines:
            lines[-1] += " " + s[1:]
        else:
            lines.append(s)
    devices: list[dict[str, Any]] = []
    ports: list[str] = []
    enabled = subckt is None
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        head = parts[0].lower()
        if head == ".subckt":
            enabled = subckt is None or parts[1].lower() == subckt.lower()
            if enabled:
                ports = parts[2:]
            continue
        if head == ".ends":
            enabled = False
            continue
        if not enabled or parts[0][0].upper() not in ("X", "M"):
            continue
        mid = next((i for i, tok in enumerate(parts) if "__" in tok and "=" not in tok), None)
        if mid is None or mid < 2:
            continue
        inst_name = parts[0]
        if inst_name.upper().startswith("X") and len(inst_name) > 1:
            # Keep exact instance name as given if needed; strip leading X only if matched against task convention
            pass
        nodes = parts[1:mid]
        model = parts[mid]
        props = {q.split("=", 1)[0].lower(): q.split("=", 1)[1] for q in parts[mid + 1 :] if "=" in q}

        def num(key: str, default: float) -> float:
            val = props.get(key, str(default))
            mult = 1.0
            if val.endswith("u"):
                val = val[:-1]
                mult = 1e-6
            return float(val) * mult

        nf = int(round(num("nf", 1)))
        m = int(round(num("m", 1)))
        if "nfet" in model:
            kind = "nfet"
            w = num("w", 1.0) / nf
            l = num("l", 0.15)
        elif "pfet" in model:
            kind = "pfet"
            w = num("w", 1.0) / nf
            l = num("l", 0.15)
        elif "cap_mim" in model:
            kind = "mim"
            w = num("w", 2.0)
            l = num("l", 2.0)
            nf = 1
        elif "__res_" in model:
            kind = "res"
            w = num("w", 0.69 if model.endswith("0p69") else 0.35)
            l = num("l", 2.0)
            nf = 1
        else:
            kind = "unknown"
            w = num("w", 0.0)
            l = num("l", 0.0)
        devices.append(
            {
                "name": inst_name,
                "kind": kind,
                "model": model,
                "nets": nodes,
                "w": w,
                "l": l,
                "nf": nf,
                "m": m,
            }
        )
    return devices, ports


def _build_terminal_map(kind: str, nets: list[str]) -> dict[str, str]:
    if kind in ("nfet", "pfet"):
        if len(nets) != 4:
            raise ValueError(f"FET device expects 4 nets [D, G, S, B], got {nets!r}")
        return {"D": nets[0], "G": nets[1], "S": nets[2], "B": nets[3]}
    if kind == "mim":
        if len(nets) < 2:
            raise ValueError(f"MIM capacitor expects 2 nets [P, N], got {nets!r}")
        out = {"P": nets[0], "N": nets[1]}
        if len(nets) >= 3:
            out["B"] = nets[2]
        return out
    if kind == "res":
        if len(nets) < 2:
            raise ValueError(f"Resistor expects 2 or 3 nets [P, N, (B)], got {nets!r}")
        out = {"P": nets[0], "N": nets[1]}
        if len(nets) >= 3:
            out["B"] = nets[2]
        return out
    return {f"T{i}": n for i, n in enumerate(nets)}


class TaskBinding:
    """Immutable typed schema of a task's devices, multiplier copies, and nets."""

    def __init__(self, task: dict[str, Any]):
        self.task_id: str = str(task.get("id", "unnamed_task"))
        self.ports: tuple[str, ...] = tuple(task.get("ports", ()))
        self.allow_unit_diffusion_sharing: bool = bool(task.get("allow_unit_diffusion_sharing", False))
        self.external_pin_rules: dict[str, Any] = dict(
            task.get("external_pins")
            or task.get("constraints", {}).get("external_pins", {})
            or {}
        )

        raw_devices = task.get("devices")
        if not raw_devices:
            netlist = task.get("netlist", "")
            if not netlist:
                raise ValueError("Task specification must provide 'devices' or 'netlist'.")
            raw_devices, parsed_ports = parse_spice_devices(netlist, task.get("subckt"))
            if not self.ports:
                self.ports = tuple(parsed_ports)

        self.units: dict[str, DeviceUnit] = {}
        unit_order: list[str] = []
        by_base: dict[str, list[str]] = {}
        all_nets: set[str] = set(self.ports)

        for raw in raw_devices:
            name = str(raw["name"])
            kind = str(raw["kind"])
            model = str(raw.get("model", ""))
            raw_w = raw["w"]
            raw_l = raw["l"]
            if isinstance(raw_w, bool) or isinstance(raw_l, bool):
                raise ValueError(f"Device {name!r} has boolean w/l")
            w = float(raw_w)
            l = float(raw_l)
            if not (math.isfinite(w) and w > 0 and math.isfinite(l) and l > 0):
                raise ValueError(f"Device {name!r} has non-positive or non-finite w={w}, l={l}")
            raw_nf = raw.get("nf", 1)
            raw_m = raw.get("m", 1)
            if isinstance(raw_nf, bool) or isinstance(raw_m, bool):
                raise ValueError(f"Device {name!r} has boolean nf/m")
            if isinstance(raw_nf, float) and not raw_nf.is_integer():
                raise ValueError(f"Device {name!r} has non-integer nf={raw_nf!r}")
            if isinstance(raw_m, float) and not raw_m.is_integer():
                raise ValueError(f"Device {name!r} has non-integer m={raw_m!r}")
            nf = int(raw_nf)
            m = int(raw_m)
            if nf < 1 or m < 1:
                raise ValueError(f"Device {name!r} has invalid nf={nf} or m={m}")
            nets = [str(n) for n in raw["nets"]]
            all_nets.update(nets)
            tmap = _build_terminal_map(kind, nets)
            if name in by_base:
                raise ValueError(f"Duplicate device name {name!r} in task specification")
            by_base[name] = []
            for idx in range(m):
                uid = name if m == 1 else f"{name}[{idx}]"
                unit = DeviceUnit(
                    unit_id=uid,
                    base_name=name,
                    copy_index=idx,
                    m_total=m,
                    kind=kind,
                    model=model,
                    w=w,
                    l=l,
                    nf=nf,
                    nets=tuple(nets),
                    terminals=tmap,
                )
                self.units[uid] = unit
                unit_order.append(uid)
                by_base[name].append(uid)

        # R2: freeze internal index containers as immutable tuples
        self.unit_order: tuple[str, ...] = tuple(unit_order)
        self.by_base: dict[str, tuple[str, ...]] = {k: tuple(v) for k, v in by_base.items()}
        self.nets: frozenset[str] = frozenset(all_nets)
        self.body_nets: frozenset[str] = frozenset(
            u.body for u in self.units.values() if u.body is not None
        )

        # Precompute which electrical signatures are shareable per grader's finger_groups()
        self._sig_shareable: dict[tuple[Any, ...], bool] = {}
        for u in self.units.values():
            if not u.is_fet:
                continue
            sig = u.electrical_signature()
            ok_unit = u.nf == 1 and u.m_total == 1
            self._sig_shareable[sig] = self._sig_shareable.get(sig, True) and ok_unit

    def valid_device_ids(self) -> list[str]:
        return list(self.unit_order)

    def resolve_unit_for_query(self, device_id: str) -> DeviceUnit:
        """Resolve a device ID (or bare base name for m>1) for read-only queries."""
        if not isinstance(device_id, str):
            raise UnknownDeviceError(
                f"Device ID must be a string, got {type(device_id).__name__}: {short_repr(device_id)}.",
                details={"invalid_type": type(device_id).__name__},
                hint="Pass a device ID string from the task prompt.",
            )
        if device_id in self.units:
            return self.units[device_id]
        if device_id in self.by_base:
            return self.units[self.by_base[device_id][0]]
        all_names = list(self.unit_order) + [b for b in self.by_base if b not in self.units]
        raise UnknownDeviceError(
            f"Unknown device ID {short_repr(device_id)}.",
            details={"invalid_id": short_repr(device_id)},
            hint=_close_hint(device_id, all_names, what="device IDs"),
        )

    def validate_net(self, net: str, *, context: str = "net") -> str:
        if not isinstance(net, str) or net not in self.nets:
            valid = sorted(self.nets)
            raise UnknownNetError(
                f"Unknown {context} {short_repr(net)} (not present in task netlist).",
                details={"invalid_net": short_repr(net), "context": context},
                hint=_close_hint(str(net), valid, what="net names"),
            )
        return net

    def resolve_row_fingers(
        self,
        devices: list[str] | tuple[str, ...],
        placed_units: set[str],
        *,
        for_footprint: bool = False,
    ) -> tuple[list[DeviceUnit], list[DeviceUnit]]:
        """Validate and expand a device/finger sequence for c.row() or c.row_footprint().

        Returns (finger_units, distinct_units_in_row).
        """
        if isinstance(devices, str):
            raise ValueError(
                f"c.row() expects a list/tuple of device IDs, got bare string {short_repr(devices)}. "
                f"Hint: use c.row([{short_repr(devices)}], ...) or c.place({short_repr(devices)}, ...)."
            )
        if not isinstance(devices, (list, tuple)) or len(devices) == 0:
            raise ValueError("c.row() requires a non-empty list/tuple of FET device IDs from the task prompt.")

        # Map each token to a concrete unit_id.
        # If a bare m>1 base name appears (e.g. 'A' for m=2, nf=3), bind all occurrences
        # within this single row to ONE unplaced copy (because multiplier copies cannot share a row).
        bare_binding: dict[str, str] = {}
        resolved_ids: list[str] = []
        for tok in devices:
            if not isinstance(tok, str):
                raise UnknownDeviceError(
                    f"Device ID in c.row() must be a string, got {type(tok).__name__}: {short_repr(tok)}.",
                    details={"invalid_type": type(tok).__name__},
                    hint="Pass FET device ID strings from the task prompt.",
                )
            if tok in self.units:
                resolved_ids.append(tok)
            elif tok in self.by_base:
                if tok not in bare_binding:
                    copies = self.by_base[tok]
                    if for_footprint:
                        bare_binding[tok] = copies[0]
                    else:
                        avail = [cid for cid in copies if cid not in placed_units]
                        if not avail:
                            from .errors import DuplicateDeviceError

                            raise DuplicateDeviceError(
                                f"All m={len(copies)} copies of device {tok!r} have already been placed ({list(copies)}).",
                                details={"device": tok, "m": len(copies)},
                                hint="Each multiplier copy must be placed exactly once.",
                            )
                        bare_binding[tok] = avail[0]
                resolved_ids.append(bare_binding[tok])
            else:
                all_names = list(self.unit_order) + [b for b in self.by_base if b not in self.units]
                raise UnknownDeviceError(
                    f"Unknown device ID {short_repr(tok)} in c.row().",
                    details={"invalid_id": short_repr(tok)},
                    hint=_close_hint(tok, all_names, what="device IDs"),
                )

        # Check all resolved units are FETs
        for uid in resolved_ids:
            u = self.units[uid]
            if not u.is_fet:
                raise IncompatibleRowError(
                    f"Device {uid!r} is not a FET and cannot be placed in a FET finger row.",
                    details={"device": uid},
                    hint=f"Use c.place({uid!r}, x, y) for passive/non-FET devices.",
                )

        # Check duplicate placement (only when actually placing, not footprint)
        if not for_footprint:
            for uid in dict.fromkeys(resolved_ids):
                if uid in placed_units:
                    from .errors import DuplicateDeviceError

                    u = self.units[uid]
                    extra = ""
                    if u.m_total > 1:
                        rem = [c for c in self.by_base[u.base_name] if c not in placed_units]
                        extra = f" Remaining unplaced copies of {u.base_name!r}: {rem}."
                    raise DuplicateDeviceError(
                        f"Device {uid!r} has already been placed.{extra}",
                        details={"device": uid},
                        hint="Every task device (and each multiplier copy) must be placed exactly once.",
                    )

        # Check that two explicit multiplier copies of the same base device are not in the same row
        base_to_uids: dict[str, set[str]] = collections.defaultdict(set)
        for uid in resolved_ids:
            base_to_uids[self.units[uid].base_name].add(uid)
        for base, uids in base_to_uids.items():
            if len(uids) > 1:
                raise ImpossibleSharingError(
                    f"Multiplier copies {sorted(uids)} of device {base!r} cannot share the same row/active island.",
                    details={"device": base, "copies": sorted(uids)},
                    hint="Place each multiplier copy in its own separate c.row() or c.place() call.",
                )

        # Validate finger counts: exact per-finger pattern OR distinct whole-device shorthand
        counts = collections.Counter(resolved_ids)
        distinct_uids = list(dict.fromkeys(resolved_ids))
        exact_match = all(counts[uid] == self.units[uid].nf for uid in distinct_uids)
        whole_device_shorthand = all(c == 1 for c in counts.values())

        if exact_match:
            finger_units = [self.units[uid] for uid in resolved_ids]
        elif whole_device_shorthand:
            finger_units = [self.units[uid] for uid in distinct_uids for _ in range(self.units[uid].nf)]
        else:
            mismatches = [
                f"{uid!r} (got {counts[uid]}, requires nf={self.units[uid].nf})"
                for uid in distinct_uids
                if counts[uid] != self.units[uid].nf
            ]
            raise FingerCountError(
                f"Invalid finger count in c.row({short_repr(list(devices), 120)}): {', '.join(mismatches)}.",
                details={"counts": dict(counts)},
                hint=(
                    "Repeat each device ID exactly nf times for an explicit finger pattern "
                    "(e.g. ['M1', 'M2', 'M2', 'M1']), or list each distinct device ID once for contiguous fingers."
                ),
            )

        distinct_units = [self.units[uid] for uid in distinct_uids]

        # Check row physical/electrical compatibility: kind, model, w, l, body
        ref = distinct_units[0]
        for other in distinct_units[1:]:
            diffs = []
            if other.kind != ref.kind:
                diffs.append(f"kind ({ref.kind} vs {other.kind})")
            if other.model != ref.model:
                diffs.append(f"model ({ref.model} vs {other.model})")
            if abs(other.w - ref.w) > 1e-6:
                diffs.append(f"per-finger w ({ref.w} vs {other.w} um)")
            if abs(other.l - ref.l) > 1e-6:
                diffs.append(f"l ({ref.l} vs {other.l} um)")
            if other.body != ref.body:
                diffs.append(f"body net ({ref.body!r} vs {other.body!r})")
            if diffs:
                raise IncompatibleRowError(
                    f"Devices {ref.unit_id!r} and {other.unit_id!r} cannot share a row: differing {', '.join(diffs)}.",
                    details={"first": ref.unit_id, "second": other.unit_id, "differences": diffs},
                    hint="Place incompatible devices in separate c.row() or c.place() calls.",
                )

        # Check unmerged nf/m active-island grouping (matches grader verify.py finger_groups)
        by_sig: dict[tuple[Any, ...], list[DeviceUnit]] = collections.defaultdict(list)
        for u in distinct_units:
            by_sig[u.electrical_signature()].append(u)
        for sig, group in by_sig.items():
            if len(group) > 1:
                shareable = self.allow_unit_diffusion_sharing and self._sig_shareable.get(sig, False)
                if not shareable:
                    names = [u.unit_id for u in group]
                    raise ImpossibleSharingError(
                        f"Devices {names} share identical electrical signature {sig} and cannot share one active island "
                        f"(allow_unit_diffusion_sharing={self.allow_unit_diffusion_sharing}).",
                        details={
                            "devices": names,
                            "signature": str(sig),
                            "allow_unit_diffusion_sharing": self.allow_unit_diffusion_sharing,
                        },
                        hint=f"Place {names} in separate c.place()/c.row() calls so each keeps its own active island.",
                    )

        return finger_units, distinct_units

    def solve_diffusion_sharing(
        self,
        finger_units: list[DeviceUnit],
        *,
        flip: bool = False,
        start_net: str | None = None,
    ) -> tuple[list[str], list[str]]:
        """Derive (gates, diffs) for finger_units; raises actionable error if impossible.

        Mathematical guarantee: once SD[0] in {D_0, S_0} is fixed, every subsequent
        SD[i+1] is uniquely determined, so at most 2 legal trails exist.
        """
        gates = [u.gate for u in finger_units]
        u0 = finger_units[0]
        if start_net is not None:
            self.validate_net(start_net, context="start_net")
            if start_net not in (u0.drain, u0.source):
                raise WrongConnectionError(
                    f"Invalid start_net={short_repr(start_net)} for first finger {u0.unit_id!r}: "
                    f"net is not a D/S net of {u0.unit_id!r} in the task netlist.",
                    details={"device": u0.unit_id, "start_net": short_repr(start_net)},
                    hint="Pass one of the first finger's D/S nets from the task prompt, or omit start_net.",
                )
            candidate_starts = [start_net]
        else:
            raw_starts = [u0.source, u0.drain] if flip else [u0.drain, u0.source]
            candidate_starts = list(dict.fromkeys(raw_starts))

        def trace(s0: str) -> tuple[list[str] | None, dict[str, Any] | None]:
            diffs = [s0]
            curr = s0
            for idx, u in enumerate(finger_units):
                if curr == u.drain:
                    nxt = u.source
                elif curr == u.source:
                    nxt = u.drain
                else:
                    prev = finger_units[idx - 1]
                    return None, {
                        "failed_finger_index": idx,
                        "prev_device": prev.unit_id,
                        "prev_ds": [prev.drain, prev.source],
                        "curr_device": u.unit_id,
                        "curr_ds": [u.drain, u.source],
                        "required_shared_net": curr,
                        "start_net": s0,
                    }
                diffs.append(nxt)
                curr = nxt
            return diffs, None

        failures: list[dict[str, Any]] = []
        for s0 in candidate_starts:
            diffs, fail = trace(s0)
            if diffs is not None:
                return gates, diffs
            if fail is not None:
                failures.append(fail)

        # Build actionable diagnostic message
        f0 = failures[0]
        alt_valid: list[str] = []
        if start_net is not None:
            for other_s in dict.fromkeys([u0.drain, u0.source]):
                if other_s != start_net:
                    d_alt, _ = trace(other_s)
                    if d_alt is not None:
                        alt_valid.append(other_s)

        if alt_valid:
            hint = (
                f"start_net={alt_valid[0]!r} produces a valid diffusion trail for this finger order. "
                "Change start_net or omit it."
            )
        else:
            # M8 (B4 fix): explain WHY abutment failed, never search/suggest a solution finger order.
            hint = (
                "Adjacent fingers must share a source/drain net to abut in one active island. "
                "Reorder fingers so consecutive devices share a D/S net, or split incompatible "
                "devices into separate c.row() or c.place() calls."
            )

        seq = [u.unit_id for u in finger_units]
        raise ImpossibleSharingError(
            f"Impossible diffusion sharing for row {seq}: at finger {f0['failed_finger_index']} "
            f"({f0['curr_device']!r}, D/S={f0['curr_ds']}), previous finger {f0['prev_device']!r} "
            f"leaves net {f0['required_shared_net']!r} on the shared diffusion, which is not a D/S net of "
            f"{f0['curr_device']!r}.",
            details={
                "sequence": list(seq),
                "failed_finger_index": f0["failed_finger_index"],
                "prev_device": f0["prev_device"],
                "curr_device": f0["curr_device"],
                "required_shared_net": f0["required_shared_net"],
            },
            hint=hint,
        )
