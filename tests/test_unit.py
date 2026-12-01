"""Unit tests, known-bad tests, and blocker regression tests (B1-B4, F1-F8) for TSUMIKI API v1.0."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = REPO_ROOT / "tsumiki"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tsumiki.api.doc_generator import count_qwen3_tokens, generate_api_doc
from tsumiki.api.errors import (
    DeviceOverlapError,
    DuplicateDeviceError,
    FingerCountError,
    ImpossibleSharingError,
    IncompatibleRowError,
    InvalidOptionError,
    LegacyAPIError,
    MissingDeviceError,
    OffGridError,
    RoutingError,
    TaskSpecOverrideError,
    UnknownDeviceError,
    UnknownNetError,
    UnknownTerminalError,
    WrongConnectionError,
)
from tsumiki.api.layout_api_v2 import API_VERSION, LayoutV2, PlacedDevice, PlacedRow, Port
from tsumiki.api.sandbox_v2 import _format_abnormal_exit, run_v2, static_check
from tsumiki.backends.sky130_backend import Sky130Backend
from tsumiki.converter.api24_to_v2 import convert_api24_to_v2


def _sample_inverter_task() -> dict:
    return {
        "id": "unit_inv",
        "ports": ["A", "Z", "VDD", "VSS"],
        "devices": [
            {"name": "N0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["Z", "A", "VSS", "VSS"]},
            {"name": "P0", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 2.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["Z", "A", "VDD", "VDD"]},
        ],
    }


def _sample_diffpair_task(allow_uds: bool = False) -> dict:
    return {
        "id": "unit_diffpair",
        "ports": ["INP", "INN", "DP", "DN", "BIAS", "VSS"],
        "allow_unit_diffusion_sharing": allow_uds,
        "devices": [
            {"name": "M1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["DP", "INP", "TAIL", "VSS"]},
            {"name": "M2", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["DN", "INN", "TAIL", "VSS"]},
            {"name": "MT", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["TAIL", "BIAS", "VSS", "VSS"]},
            {"name": "DL", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["VSS", "VSS", "VSS", "VSS"]},
            {"name": "DR", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["VSS", "VSS", "VSS", "VSS"]},
        ],
    }


def _sample_ota_task() -> dict:
    return {
        "id": "unit_ota5t",
        "ports": ["BIAS", "INP", "INN", "DP", "DN", "VDD", "VSS"],
        "devices": [
            {"name": "I0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 3.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["DP", "INP", "TAIL", "VSS"]},
            {"name": "I1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 3.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["DN", "INN", "TAIL", "VSS"]},
            {"name": "TAIL", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 3.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["TAIL", "BIAS", "VSS", "VSS"]},
            {"name": "L0", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 3.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["DP", "DP", "VDD", "VDD"]},
            {"name": "L1", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 3.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["DN", "DP", "VDD", "VDD"]},
        ],
    }


def _sample_mult_task() -> dict:
    return {
        "id": "unit_mult",
        "ports": ["D", "G", "VSS"],
        "devices": [
            {"name": "A", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.15, "nf": 2, "m": 2, "nets": ["D", "G", "VSS", "VSS"]},
        ],
    }


def _sample_passive_task() -> dict:
    return {
        "id": "unit_passive",
        "ports": ["IN", "OUT", "VDD", "VSS"],
        "devices": [
            {"name": "M0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 3.0, "l": 0.5, "nf": 1, "m": 1, "nets": ["OUT", "IN", "VSS", "VSS"]},
            {"name": "R0", "kind": "res", "model": "sky130_fd_pr__res_high_po_0p35", "w": 0.35, "l": 3.0, "nf": 1, "m": 1, "nets": ["VDD", "OUT", "VSS"]},
            {"name": "C0", "kind": "mim", "model": "sky130_fd_pr__cap_mim_m3_1", "w": 3.0, "l": 2.0, "nf": 1, "m": 1, "nets": ["OUT", "VSS"]},
        ],
    }


class TestLayoutV2Core(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = Sky130Backend()

    def test_version_and_spice_only_fallback_parsing(self):
        c0 = LayoutV2(_sample_inverter_task(), backend=self.backend)
        self.assertEqual(c0.version, "1.0.0")
        self.assertEqual(API_VERSION, "1.0.0")

        task = {
            "id": "spice_only",
            "ports": ["A", "Z", "VDD", "VSS"],
            "subckt": "TOP",
            "netlist": (
                ".subckt TOP A Z VDD VSS\n"
                "XN0 Z A VSS VSS sky130_fd_pr__nfet_01v8 w=2 l=0.15 nf=2 m=1\n"
                "XP0 Z A VDD VDD sky130_fd_pr__pfet_01v8 w=4 l=0.15 nf=2 m=1\n"
                ".ends TOP\n"
            ),
        }
        c = LayoutV2(task, backend=self.backend)
        self.assertEqual(c._binding.valid_device_ids(), ["XN0", "XP0"])
        self.assertAlmostEqual(c._binding.units["XN0"].w, 1.0)
        self.assertAlmostEqual(c._binding.units["XP0"].w, 2.0)

    def test_typed_place_anchor_and_route(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n0 = c.place("N0", 0, 0, guard=False, anchor="ll")
        self.assertIsInstance(n0, PlacedRow)
        self.assertAlmostEqual(n0.bbox[0], 0.0, places=3)
        self.assertAlmostEqual(n0.bbox[1], 0.0, places=3)
        p0 = c.place("P0", c.snap(n0.bbox[2] + 3.0), 0, guard=False, anchor="ll")
        c.shared_guard("nfet", "VSS", [n0], margin=0.3)
        c.shared_guard("pfet", "VDD", [p0], margin=0.3)
        c.validate_complete()
        c.route_all()
        c.label_ports()

    def test_interdigitated_abba_and_flip_start_net(self):
        c = LayoutV2(_sample_diffpair_task(), backend=self.backend)
        row = c.row(["M1", "M2", "M2", "M1"], 0, 0, guard=False, gate_con_pos="bottom", inter_sd_l=0.75)
        self.assertEqual(len(row.gates), 4)
        self.assertEqual([g.net for g in row.gates], ["INP", "INN", "INN", "INP"])
        self.assertEqual([d.net for d in row.diffs], ["DP", "TAIL", "DN", "TAIL", "DP"])
        self.assertEqual(row.finger_devices, ("M1", "M2", "M2", "M1"))
        # Device-specific pin_access logical terminal query on multi-device row
        acc_m2_g = c.pin_access("M2", "G")
        self.assertEqual(acc_m2_g["net"], "INN")
        self.assertEqual(acc_m2_g["status"], "ok")
        mt = c.place("MT", 10.0, 0, guard=False, flip=True)
        self.assertEqual([d.net for d in mt.diffs], ["VSS", "TAIL"])
        dl = c.place("DL", -3.0, 0, guard=False)
        dr = c.place("DR", 6.0, 0, guard=False)
        c.shared_guard("nfet", "VSS", [row, mt, dl, dr], margin=0.3)
        c.validate_complete()

    def test_multiplier_m_gt_1(self):
        c = LayoutV2(_sample_mult_task(), backend=self.backend)
        a0 = c.place("A[0]", 0, 0, guard=False)
        a1 = c.place("A[1]", 4.0, 0, guard=False, start_net="VSS")
        self.assertEqual([d.net for d in a0.diffs], ["D", "VSS", "D"])
        self.assertEqual([d.net for d in a1.diffs], ["VSS", "D", "VSS"])
        c.validate_complete()

        c2 = LayoutV2(_sample_mult_task(), backend=self.backend)
        c2.place("A", 0, 0, guard=False)
        c2.place("A", 4.0, 0, guard=False)
        with self.assertRaises(DuplicateDeviceError):
            c2.place("A", 8.0, 0, guard=False)

    def test_passives_and_guard_false_resistor(self):
        c = LayoutV2(_sample_passive_task(), backend=self.backend)
        m0 = c.place("M0", 0, 0, guard=False, anchor="ll")
        r0 = c.place("R0", 4.0, 0, guard=False, anchor="ll", flip=True)
        self.assertIsInstance(r0, PlacedDevice)
        self.assertEqual(r0.terminal("P").net, "OUT")
        self.assertEqual(r0.terminal("N").net, "VDD")
        self.assertIsNone(r0.body)
        c0 = c.place("C0", 10.0, 0, anchor="ll")
        self.assertEqual(c0.terminal("P").net, "OUT")
        self.assertEqual(c0.terminal("N").net, "VSS")
        c.shared_guard("nfet", "VSS", [m0, r0], margin=0.5)
        c.route_all()
        c.label_ports()

    def test_l2_manual_routing_with_waypoints(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n0 = c.place("N0", 0, 0, guard=False, anchor="ll")
        p0 = c.place("P0", 5.0, 0, guard=False, anchor="ll")
        c.shared_guard("nfet", "VSS", [n0], margin=0.3)
        c.shared_guard("pfet", "VDD", [p0], margin=0.3)
        for net in ("A", "VDD", "VSS", "Z"):
            c.route(net, margin=2.8)
        c.finish()
        c.label_ports()


class TestKnownBadValidation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = Sky130Backend()

    def test_unknown_device_with_close_match_hint(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        with self.assertRaises(UnknownDeviceError) as ctx:
            c.place("N9", 0, 0)
        self.assertIn("N9", str(ctx.exception))
        self.assertIn("N0", str(ctx.exception))

    def test_missing_device_fails_validate_and_route(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        c.place("N0", 0, 0)
        with self.assertRaises(MissingDeviceError) as ctx:
            c.validate_complete()
        self.assertIn("P0", str(ctx.exception))
        with self.assertRaises(MissingDeviceError):
            c.route_all()

    def test_duplicate_device_fails(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        c.place("N0", 0, 0)
        with self.assertRaises(DuplicateDeviceError) as ctx:
            c.place("N0", 5.0, 0)
        self.assertIn("N0", str(ctx.exception))

    def test_wrong_terminal_fails(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n0 = c.place("N0", 0, 0)
        with self.assertRaises(UnknownTerminalError) as ctx:
            n0.terminal("DRAIN")
        self.assertIn("DRAIN", str(ctx.exception))
        self.assertIn("G0", str(ctx.exception))

    def test_wrong_connection_paths(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        with self.assertRaises(WrongConnectionError) as ctx:
            c.place("N0", 0, 0, start_net="VDD")
        self.assertIn("VDD", str(ctx.exception))
        with self.assertRaises(WrongConnectionError) as ctx:
            c.place("N0", 0, 0, nets={"G": "WRONG_NET"})
        self.assertIn("WRONG_NET", str(ctx.exception))
        n0 = c.place("N0", 0, 0, guard=False)
        with self.assertRaises(WrongConnectionError) as ctx:
            c.shared_guard("nfet", "VDD", [n0])
        self.assertIn("VSS", str(ctx.exception))
        p0 = c.place("P0", 5.0, 0, guard=False)
        with self.assertRaises(WrongConnectionError):
            c.shared_guard("nfet", "VSS", [p0])
        with self.assertRaises(WrongConnectionError):
            c.route("VSS", ports=[n0.gate(0)])
        with self.assertRaises(UnknownNetError) as ctx:
            c.external_pin("GND_TYPO", 0, 0)
        self.assertIn("GND_TYPO", str(ctx.exception))

    def test_electrical_spec_override_rejected(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        with self.assertRaises(TaskSpecOverrideError) as ctx:
            c.place("N0", 0, 0, w=5.0)
        self.assertIn("w", str(ctx.exception))

    def test_impossible_diffusion_sharing_and_finger_count(self):
        task = {
            "id": "disjoint",
            "ports": ["A", "B", "C", "D", "G", "VSS"],
            "devices": [
                {"name": "M1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["A", "G", "B", "VSS"]},
                {"name": "M2", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["C", "G", "D", "VSS"]},
            ],
        }
        c = LayoutV2(task, backend=self.backend)
        with self.assertRaises(ImpossibleSharingError) as ctx:
            c.row(["M1", "M2"], 0, 0)
        self.assertIn("M1", str(ctx.exception))
        self.assertIn("M2", str(ctx.exception))

        cm = LayoutV2(_sample_mult_task(), backend=self.backend)
        with self.assertRaises(ImpossibleSharingError) as ctx:
            cm.row(["A[0]", "A[1]"], 0, 0)
        self.assertIn("Multiplier copies", str(ctx.exception))

        cd = LayoutV2(_sample_diffpair_task(allow_uds=False), backend=self.backend)
        with self.assertRaises(ImpossibleSharingError):
            cd.row(["DL", "DR"], 0, 0)
        cd_ok = LayoutV2(_sample_diffpair_task(allow_uds=True), backend=self.backend)
        r_dum = cd_ok.row(["DL", "DR"], 0, 0, guard=False)
        self.assertEqual(len(r_dum.gates), 2)

        with self.assertRaises(FingerCountError) as ctx:
            cd.row(["M1", "M2", "M2"], 0, 0)
        self.assertIn("M1", str(ctx.exception))
        self.assertIn("nf=2", str(ctx.exception))

        ci = LayoutV2(_sample_inverter_task(), backend=self.backend)
        with self.assertRaises(IncompatibleRowError):
            ci.row(["N0", "P0"], 0, 0)
        with self.assertRaises(ValueError):
            ci.row("N0", 0, 0)

    def test_off_grid_coordinate_rejected(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        with self.assertRaises(OffGridError) as ctx:
            c.place("N0", 0.123, 0)
        self.assertIn("0.123", str(ctx.exception))
        self.assertIn("0.005", str(ctx.exception))
        self.assertIn("0.125", str(ctx.exception))
        c.place("N0", 0.12500000000000003, 0.0)

    def test_subscript_handle_and_port_error_hint(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n0 = c.place("N0", 0, 0)
        with self.assertRaises(TypeError) as ctx:
            _ = n0[0]
        self.assertIn(".bbox", str(ctx.exception))
        with self.assertRaises(TypeError) as ctx2:
            _ = n0.gate(0)[0]
        self.assertIn(".x", str(ctx2.exception))

    def test_fractional_nf_m_and_unqualified_model_rejected(self):
        bad_task = _sample_inverter_task()
        bad_task["devices"][0]["nf"] = 2.9
        with self.assertRaises(ValueError):
            LayoutV2(bad_task, backend=self.backend)

        # Unrecognized / unqualified cap models must be rejected (no silent fallback to MIM1)
        for bad_model in ("unrecognized_cap_model", "sky130_fd_pr__cap_mim_m3_2"):
            cap_task = {
                "id": "bad_cap",
                "ports": ["A", "B"],
                "devices": [
                    {"name": "C0", "kind": "mim", "model": bad_model, "w": 2.0, "l": 2.0, "nf": 1, "m": 1, "nets": ["A", "B"]},
                ],
            }
            c = LayoutV2(cap_task, backend=self.backend)
            with self.assertRaises(ValueError):
                c.place("C0", 0, 0)


class TestPinAccessAndRoutingDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = Sky130Backend()

    def test_pin_access_clean_and_blocked_non_overlapping(self):
        # Non-overlapping FEOL (dx=1.15 um), but I0:SD0 M1 blocks TAIL.SD1 via12 by 0.065 um
        c = LayoutV2(_sample_ota_task(), backend=self.backend)
        a = c.place("TAIL", 0, 0, guard=False)
        acc_clean = c.pin_access("TAIL", "G0")
        self.assertEqual(acc_clean["status"], "ok")
        self.assertTrue(len(acc_clean["legal_via12"]) >= 1)
        self.assertTrue(len(acc_clean["legal_access_m3"]) >= 1)
        self.assertEqual(acc_clean["blockers"], [])
        self.assertIn("OK", acc_clean["summary"])

        b = c.row(["I0", "I1"], 1.15, 0, guard=False)
        c.shared_guard("nfet", "VSS", [a, b], margin=0.3)
        p = c.row(["L0", "L1"], 0, 8.0, guard=False)
        c.shared_guard("pfet", "VDD", [p], margin=0.3)

        acc_sd1 = c.pin_access("TAIL", "SD1")
        self.assertEqual(acc_sd1["status"], "blocked")
        self.assertIn("BLOCKED", acc_sd1["summary"])
        self.assertLess(len(acc_sd1["summary"]), 250)
        blk = acc_sd1["blockers"][0]
        self.assertEqual(blk["blocking_net"], "DP")
        self.assertGreater(blk["missing_clearance_um"], 0.0)

        with self.assertRaises(RoutingError) as ctx:
            c.route_all()
        err = ctx.exception
        self.assertEqual(err.details["net"], "VSS")
        self.assertTrue(len(err.details.get("blockers", [])) >= 1)
        self.assertIn("missing", str(err))

    def test_astar_route_failure_reports_trapped_net_and_blockers(self):
        task = {
            "id": "cage_test",
            "ports": ["A", "B", "VDD", "VSS"],
            "devices": [
                {"name": "N0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["A", "B", "VSS", "VSS"]},
                {"name": "N1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["A", "B", "VDD", "VSS"]},
            ],
        }
        c = LayoutV2(task, backend=self.backend)
        n0 = c.place("N0", 0, 0, guard=False)
        n1 = c.place("N1", 10.0, 0, guard=False)
        c.shared_guard("nfet", "VSS", [n0, n1], margin=0.5)
        bx0, by0, bx1, by1 = n1.bbox
        for lay in (3, 4):
            c.floorplan_rail("VDD", c.snap(bx0 - 1.5), c.snap(by0 - 1.5), c.snap(bx1 + 1.5), c.snap(by0 - 1.5), width=1.0, layer=lay)
            c.floorplan_rail("VDD", c.snap(bx0 - 1.5), c.snap(by1 + 1.5), c.snap(bx1 + 1.5), c.snap(by1 + 1.5), width=1.0, layer=lay)
            c.floorplan_rail("VDD", c.snap(bx0 - 1.5), c.snap(by0 - 1.5), c.snap(bx0 - 1.5), c.snap(by1 + 1.5), width=1.0, layer=lay)
            c.floorplan_rail("VDD", c.snap(bx1 + 1.5), c.snap(by0 - 1.5), c.snap(bx1 + 1.5), c.snap(by1 + 1.5), width=1.0, layer=lay)
        with self.assertRaises(RoutingError) as ctx:
            c.route("A", margin=0.7)
        err = ctx.exception
        self.assertEqual(err.details["net"], "A")
        self.assertTrue(len(err.details["blockers"]) >= 1)
        self.assertEqual(err.details["blockers"][0]["blocking_net"], "VDD")


class TestReviewBlockerRegressions(unittest.TestCase):
    """Explicit regression suite for every review blocker (B1-B4) and fix (F1-F8)."""

    @classmethod
    def setUpClass(cls):
        cls.backend = Sky130Backend()

    def _mk_tmp(self, prefix: str) -> Path:
        base = Path(tempfile.gettempdir()) / "tsumiki_unit_tmp"
        base.mkdir(exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))

    # --- B1: fail-closed sandbox, full seccomp 20 syscalls, symlink & quota checks ---
    def test_b1_sandbox_fail_closed_when_bwrap_unavailable(self):
        task = _sample_inverter_task()
        prog = (
            "def build(c):\n"
            "    n0 = c.place('N0', 0, 0, guard=False, anchor='ll')\n"
            "    p0 = c.place('P0', 5.0, 0, guard=False, anchor='ll')\n"
            "    c.shared_guard('nfet', 'VSS', [n0], margin=0.3)\n"
            "    c.shared_guard('pfet', 'VDD', [p0], margin=0.3)\n"
        )
        work = self._mk_tmp("b1_nobwrap_")
        old = os.environ.get("LAYOUT_BWRAP_BIN")
        try:
            os.environ["LAYOUT_BWRAP_BIN"] = "/nonexistent/bwrap_not_installed"
            res = run_v2(prog, task, work / "run", level="L1")
            self.assertFalse(res["exec"], f"Sandbox must fail closed without bwrap, got {res}")
            self.assertFalse(res.get("bwrap"))
            self.assertIn("SandboxUnavailableError", res["error"])
        finally:
            if old is None:
                os.environ.pop("LAYOUT_BWRAP_BIN", None)
            else:
                os.environ["LAYOUT_BWRAP_BIN"] = old
            shutil.rmtree(work, ignore_errors=True)

    def test_b1_sandbox_seccomp_20_syscalls_and_isolation_enforced(self):
        # Verify sandbox_entry_v2.py contains all 20 frozen syscalls and no silent pass
        entry_src = (PKG_ROOT / "api/sandbox_entry_v2.py").read_text(encoding="utf-8")
        for sc in (
            "clone", "clone3", "fork", "vfork", "execve", "execveat",
            "socket", "connect", "ptrace", "mount", "umount2", "unshare", "setns",
            "fsopen", "fsconfig", "fsmount", "fspick", "move_mount", "open_tree", "mount_setattr",
        ):
            self.assertIn(f"'{sc}'", entry_src, f"Missing syscall in seccomp deny list: {sc}")
        self.assertNotIn("DISABLE_SECCOMP", entry_src)
        self.assertNotIn("except Exception:\n        pass", entry_src)

        # Verify bwrap hides host paths AND seccomp blocks socket() + sets Seccomp: 2 (trusted probe static=False)
        task = _sample_inverter_task()
        work = self._mk_tmp("b1_seccomp_")
        try:
            probe_prog = (
                "import os, socket\n"
                "def build(c):\n"
                f"    assert not os.path.exists({str(PKG_ROOT)!r}), 'host path visible!'\n"
                "    st = open('/proc/self/status').read()\n"
                "    assert 'Seccomp:\\t2' in st, 'seccomp not active!'\n"
                "    try:\n"
                "        socket.socket()\n"
                "        raise AssertionError('socket succeeded!')\n"
                "    except PermissionError:\n"
                "        pass\n"
                "    n0 = c.place('N0', 0, 0, guard=False, anchor='ll')\n"
                "    p0 = c.place('P0', 5.0, 0, guard=False, anchor='ll')\n"
                "    c.shared_guard('nfet', 'VSS', [n0], margin=0.3)\n"
                "    c.shared_guard('pfet', 'VDD', [p0], margin=0.3)\n"
            )
            res = run_v2(probe_prog, task, work / "probe", level="L1", static=False)
            self.assertTrue(res["exec"], f"bwrap+seccomp probe failed: {res}")
            self.assertTrue(res["bwrap"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_b1_sandbox_rejects_input_symlink_and_format_leak_and_method_rebinding(self):
        task = _sample_inverter_task()
        work = self._mk_tmp("b1_symlink_")
        try:
            # 1) Pre-existing symlink at work/input/program.py must be rejected without touching target
            target = work / "protected_target.txt"
            target.write_text("DO_NOT_OVERWRITE", encoding="utf-8")
            run_dir = work / "symrun"
            (run_dir / "input").mkdir(parents=True)
            (run_dir / "input/program.py").symlink_to(target)
            with self.assertRaises(ValueError):
                run_v2("def build(c): pass\n", task, run_dir, level="L1")
            self.assertEqual(target.read_text(encoding="utf-8"), "DO_NOT_OVERWRITE")

            # 2) Format-string private attribute leak ('{0._binding}'.format(c)) blocked statically AND at runtime
            leak_prog = (
                "def build(c):\n"
                "    print('{0._binding}'.format(c))\n"
                "    c.place('N0', 0, 0)\n"
                "    c.place('P0', 5, 0)\n"
            )
            res_leak_static = run_v2(leak_prog, task, work / "leak_s", level="L1", static=True)
            self.assertFalse(res_leak_static["exec"])
            self.assertIn("static:", res_leak_static["error"])
            self.assertIn("format", res_leak_static["error"])
            res_leak_rt = run_v2(leak_prog, task, work / "leak_rt", level="L1", static=False)
            self.assertFalse(res_leak_rt["exec"])
            self.assertIn("AttributeError", res_leak_rt["error"])

            # 3) Completeness bypass attempt (`c.validate_complete = lambda: None`) blocked both statically & at runtime
            bypass_prog = (
                "def build(c):\n"
                "    c.validate_complete = lambda: None\n"
                "    c.place('N0', 0, 0)\n"
            )
            res_stat = run_v2(bypass_prog, task, work / "bypass1", level="L1", static=True)
            self.assertFalse(res_stat["exec"])
            self.assertIn("static:", res_stat["error"])
            res_rt = run_v2(bypass_prog, task, work / "bypass2", level="L1", static=False)
            self.assertFalse(res_rt["exec"])
            self.assertIn("AttributeError", res_rt["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- B2: structure-preserving converter + no host escape ---
    def test_b2_converter_preserves_relative_placement_and_blocks_host_escape(self):
        task = _sample_inverter_task()
        api24_rel = (
            "def build(c):\n"
            "    fp = c.row_footprint('pfet', 1, w=2.0, l=0.15, guard=False)\n"
            "    n = c.row('nfet', ['A'], ['Z', 'VSS'], 'VSS', 0, 0, w=1.0, l=0.15, guard=False)\n"
            "    y_p = n.bbox[3] + 2.6 - fp[1]\n"
            "    p = c.row('pfet', ['A'], ['Z', 'VDD'], 'VDD', 0, y_p, w=2.0, l=0.15, guard=False)\n"
            "    c.shared_guard('nfet', 'VSS', c.bounds([n]), margin=0.3, grw=0.3)\n"
            "    c.shared_guard('pfet', 'VDD', c.bounds([p]), margin=0.3, grw=0.3)\n"
        )
        res = convert_api24_to_v2(api24_rel, task, backend=self.backend, verify_v2=True)
        self.assertTrue(res.ok, f"Conversion failed: {res.reason}")
        self.assertEqual(res.stats["conversion_mode"], "ast_structured")
        self.assertTrue(res.stats["relative_preserved"])
        self.assertIn("footprint('P0'", res.v2_program)
        self.assertIn("n.bbox[3]", res.v2_program)
        self.assertIn("y_p", res.v2_program)

        # Sol B2 probe: host read via c._backend must be rejected by static check
        host_probe = (
            "def build(c):\n"
            "    f = c._backend.make_pcell.__globals__['__builtins__']['open']('/etc/hostname')\n"
            "    print(f.read())\n"
        )
        res_bad = convert_api24_to_v2(host_probe, task, backend=self.backend, verify_v2=True)
        self.assertFalse(res_bad.ok)
        self.assertIn("private attribute", res_bad.reason.lower())

    # --- B3: task query APIs removed; Fable's universal.py no longer expressible ---
    def test_b3_task_queries_removed_and_universal_program_rejected(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        for attr in ("devices", "device_spec", "nets", "task_ports", "unplaced_devices", "placed_devices"):
            self.assertFalse(hasattr(c, attr), f"Task query API {attr!r} must be removed (B3)")
            with self.assertRaises(ValueError, msg=f"static_check must reject c.{attr}()"):
                static_check(f"def build(c):\n    c.{attr}()\n", level="L1")

        # Fable's exact universal task-agnostic program
        universal_prog = (
            "def build(c):\n"
            "    fets = {}\n"
            "    for d in c.devices():\n"
            "        s = c.device_spec(d)\n"
            "        fets.setdefault((s['kind'], s['terminals']['B']), []).append(d)\n"
            "    y = 0.0\n"
            "    for key in sorted(fets):\n"
            "        x = 0.0\n"
            "        hs = []\n"
            "        for d in fets[key]:\n"
            "            h = c.place(d, x, y, guard=False, anchor='ll')\n"
            "            hs.append(h)\n"
            "            x = c.snap(h.bbox[2] + 0.7)\n"
            "        g = c.shared_guard(key[0], key[1], hs, margin=0.5)\n"
            "        y = c.snap(g.bbox[3] + 3.5)\n"
        )
        work = self._mk_tmp("b3_uni_")
        try:
            task = _sample_ota_task()
            r_static = run_v2(universal_prog, task, work / "s1", level="L1", static=True)
            self.assertFalse(r_static["exec"])
            self.assertIn("static:", r_static["error"])
            self.assertIn("devices", r_static["error"])

            # Even with static=False, runtime must fail with AttributeError
            r_rt = run_v2(universal_prog, task, work / "s2", level="L1", static=False)
            self.assertFalse(r_rt["exec"])
            self.assertIn("AttributeError", r_rt["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- B4: no diffusion-sharing solution ordering hint ---
    def test_b4_no_diffusion_ordering_solution_hint(self):
        # Fable's static_latch 4-NFET case + Sol's 3-device A,B,C case where a valid reorder exists!
        task = {
            "id": "b4_reorder",
            "ports": ["A1", "B1", "C1", "G", "VSS"],
            "devices": [
                {"name": "A", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["A1", "G", "X", "VSS"]},
                {"name": "B", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["B1", "G", "Y", "VSS"]},
                {"name": "C", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 1.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["X", "G", "Y", "VSS"]},
            ],
        }
        c = LayoutV2(task, backend=self.backend)
        self.assertFalse(hasattr(c._binding, "_find_valid_ordering_hint"))
        with self.assertRaises(ImpossibleSharingError) as ctx:
            c.row(["A", "B", "C"], 0, 0)
        msg = str(ctx.exception)
        # Must explain WHY sharing failed (boundary / net)
        self.assertIn("finger 1", msg)
        self.assertIn("'B'", msg)
        # Must NEVER propose the solution order ['A', 'C', 'B'] or ['B', 'C', 'A']
        self.assertNotIn("['A', 'C', 'B']", msg)
        self.assertNotIn("['B', 'C', 'A']", msg)
        self.assertNotIn("e.g.", msg)

    # --- F1: real access/M3 blocker never hidden by LI replanner error ---
    def test_f1_guarded_tight_placement_reports_real_blocker_not_poly_resistor(self):
        # Case A: guard=True with M1/M2 via12 conflict (dx=1.15)
        c1 = LayoutV2(_sample_ota_task(), backend=self.backend)
        c1.place("TAIL", 0, 0, guard=True)
        c1.row(["I0", "I1"], 1.15, 0, guard=True)
        c1.row(["L0", "L1"], 0, 8.0, guard=True)
        with self.assertRaises(RoutingError) as ctx1:
            c1.route_all()
        msg1 = str(ctx1.exception)
        self.assertNotIn("poly resistors", msg1.lower())
        self.assertNotIn("local access replanning requires native m1", msg1.lower())
        self.assertIn("M1/M2 via", msg1)
        self.assertTrue(len(ctx1.exception.details.get("blockers", [])) >= 1)

        # Case B: guard=True with M3 landing spacing conflict (dx=1.4)
        c2 = LayoutV2(_sample_ota_task(), backend=self.backend)
        c2.place("TAIL", 0, 0, guard=True)
        c2.row(["I0", "I1"], 1.4, 0, guard=True)
        c2.row(["L0", "L1"], 0, 8.0, guard=True)
        with self.assertRaises(RoutingError) as ctx2:
            c2.route_all()
        msg2 = str(ctx2.exception)
        self.assertNotIn("poly resistors", msg2.lower())
        self.assertNotIn("local access replanning requires native m1", msg2.lower())
        self.assertIn("M3 access landing spacing conflict", msg2)
        self.assertTrue(len(ctx2.exception.details.get("blockers", [])) >= 1)

    # --- F2: overlap detection at construction time ---
    def test_f2_overlap_detection_at_construction(self):
        # Fable's ota_overlap_shared (0.5 um offset)
        c = LayoutV2(_sample_ota_task(), backend=self.backend)
        c.place("TAIL", 0, 0, guard=False)
        with self.assertRaises(DeviceOverlapError) as ctx:
            c.row(["I0", "I1"], 0.5, 0, guard=False)
        msg = str(ctx.exception)
        self.assertIn("device_overlap", msg)
        self.assertIn("TAIL", msg)
        self.assertIn("I0+I1", msg)
        self.assertGreater(ctx.exception.details["min_shift_x_um"], 0.5)

        # Fable's overlap_same_spot
        c2 = LayoutV2(_sample_ota_task(), backend=self.backend)
        c2.place("TAIL", 0, 0)
        with self.assertRaises(DeviceOverlapError):
            c2.row(["I0", "I1"], 0, 0)

        # Guard ring overlapping device diff/poly
        c3 = LayoutV2(_sample_ota_task(), backend=self.backend)
        a = c3.place("TAIL", 0, 0, guard=False)
        c3.row(["I0", "I1"], 2.0, 0, guard=False)
        with self.assertRaises(DeviceOverlapError):
            c3.shared_guard("nfet", "VSS", (a.bbox[0], a.bbox[1], a.bbox[2], a.bbox[3]), margin=0.8)

    # --- F3: PCell option range checks, bool checks, shared_guard bounds limits ---
    def test_f3_option_ranges_bool_types_and_guard_bounds(self):
        c = LayoutV2(_sample_ota_task(), backend=self.backend)
        for bad_kw in [
            {"grw": 1e9},
            {"grw": -0.5},
            {"sd_con_col": 10**9},
            {"sd_con_col": 0},
            {"inter_sd_l": -1},
            {"guard": "no"},
            {"mirror": 1},
            {"flip": "yes"},
            {"rotation": 45},
            {"rotation": 90.0},
            {"gate_con_pos": "sideways"},
        ]:
            with self.assertRaises(InvalidOptionError, msg=f"Must reject {bad_kw}"):
                c.place("TAIL", 0, 0, **bad_kw)

        # shared_guard bounds +/-1000 um check & grw/margin range checks
        c.place("TAIL", 0, 0, guard=False)
        with self.assertRaises(OffGridError):
            c.shared_guard("nfet", "VSS", (0, 0, 1e5, 5))
        with self.assertRaises(InvalidOptionError):
            c.shared_guard("nfet", "VSS", (0, 0, 5, 5), grw=1e9)
        with self.assertRaises(InvalidOptionError):
            c.shared_guard("nfet", "VSS", (0, 0, 5, 5), margin=-1)

    # --- F4: clear errors for API24-style calls ---
    def test_f4_legacy_api24_calls_give_clear_errors(self):
        c = LayoutV2(_sample_ota_task(), backend=self.backend)
        with self.assertRaises(LegacyAPIError) as ctx:
            c.row("nfet", ["BIAS"], ["TAIL", "VSS"], "VSS", 0.125, 0.54, w=3.0, l=0.5, guard=False)
        self.assertIn("c.row(['M1', 'M2']", str(ctx.exception))
        with self.assertRaises(LegacyAPIError):
            c.pcell("nfet", {"w": 3, "l": 0.5, "nf": 1}, 0, 0, nets={"G": "BIAS"})
        with self.assertRaises(LegacyAPIError):
            c.cap("OP", "VSS", 0, 0, size=3)
        with self.assertRaises(LegacyAPIError):
            c.res("OP", "VSS", "VSS", 0, 0)
        with self.assertRaises(LegacyAPIError):
            c.row_footprint("nfet", 2, w=3.0, l=0.5)
        with self.assertRaises(LegacyAPIError):
            c.footprint("nfet", {"w": 3.0, "l": 0.5})

        # Also verify inside sandbox
        work = self._mk_tmp("f4_sbx_")
        try:
            for code in [
                "def build(c):\n    c.row('nfet', ['BIAS'], ['TAIL','VSS'], 'VSS', 0.125, 0.54, w=3, l=0.5, guard=False)\n",
                "def build(c):\n    c.pcell('nfet', {'w':3,'l':0.5,'nf':1}, 0, 0)\n",
                "def build(c):\n    c.cap('DP', 'VSS', 0, 0, size=3)\n",
            ]:
                r = run_v2(code, _sample_ota_task(), work / f"case_{abs(hash(code))}", level="L1")
                self.assertFalse(r["exec"])
                self.assertIn("legacy_api24_syntax", r["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- F5: non-empty CPU/timeout messages ---
    def test_f5_cpu_and_wall_timeout_messages_nonempty(self):
        msg_137 = _format_abnormal_exit(137, 45.3, "")
        self.assertTrue(len(msg_137) > 20)
        self.assertIn("CPU time limit (45 s)", msg_137)
        msg_152 = _format_abnormal_exit(152, 45.0, "")
        self.assertIn("SIGXCPU", msg_152)

        work = self._mk_tmp("f5_timeout_")
        try:
            inf_prog = "def build(c):\n    while True:\n        pass\n"
            res = run_v2(inf_prog, _sample_inverter_task(), work / "inf", level="L1", wall_timeout=4.0)
            self.assertFalse(res["exec"])
            self.assertTrue(res["error"] and len(res["error"].strip()) > 10)
            self.assertIn("TimeoutExpired", res["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- F6: readable pin_access summary & API_DOC T1 examples ---
    def test_f6_pin_access_summary_and_doc_t1_examples(self):
        # Example A: 3-device T1 series stack with relative .bbox placement
        t1_stack = {
            "id": "t1_stack",
            "ports": ["TOPN", "X1", "X2", "VSS"],
            "devices": [
                {"name": "D0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["TOPN", "TOPN", "X1", "VSS"]},
                {"name": "D1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["X1", "X1", "X2", "VSS"]},
                {"name": "D2", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.15, "nf": 1, "m": 1, "nets": ["X2", "X2", "VSS", "VSS"]},
            ],
        }
        prog_a = (
            "def build(c):\n"
            "    r0 = c.row(['D0', 'D1'], 0, 0, guard=False, anchor='ll')\n"
            "    r1 = c.place('D2', c.snap(r0.bbox[2] + 0.8), 0, guard=False, anchor='ll')\n"
            "    c.shared_guard('nfet', 'VSS', [r0, r1], margin=0.5)\n"
        )
        # Example B: m>1 parallel array via footprint + floorplan
        prog_b = (
            "def build(c):\n"
            "    fps = [c.footprint('A[0]', guard=False), c.footprint('A[1]', guard=False)]\n"
            "    pts = c.floorplan(fps, columns=2, gap=0.8)\n"
            "    r0 = c.place('A[0]', pts[0][0], pts[0][1], guard=False)\n"
            "    r1 = c.place('A[1]', pts[1][0], pts[1][1], guard=False)\n"
            "    c.shared_guard('nfet', 'VSS', [r0, r1], margin=0.5)\n"
        )
        # Example C: pin_access check + summary printed on failure surfaces in sandbox log
        t1_single = {
            "id": "t1_single",
            "ports": ["D", "G", "VSS"],
            "devices": [
                {"name": "M0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.15, "nf": 2, "m": 1, "nets": ["D", "G", "VSS", "VSS"]},
            ],
        }
        prog_c = (
            "def build(c):\n"
            "    r0 = c.place('M0', 0, 0, guard=False, anchor='ll')\n"
            "    acc = c.pin_access('M0', 'G0')\n"
            "    if acc['status'] == 'blocked':\n"
            "        print(acc['summary'])\n"
            "    c.shared_guard('nfet', 'VSS', [r0], margin=0.5)\n"
        )
        work = self._mk_tmp("f6_docs_")
        try:
            for name, prog, task in [("A", prog_a, t1_stack), ("B", prog_b, _sample_mult_task()), ("C", prog_c, t1_single)]:
                r = run_v2(prog, task, work / f"ex_{name}", level="L1")
                self.assertTrue(r["exec"], f"Doc Example {name} failed: {r}")

            # Verify printed acc['summary'] surfaces cleanly in sandbox failure log
            prog_print = (
                "def build(c):\n"
                "    a = c.place('TAIL', 0, 0, guard=False)\n"
                "    b = c.row(['I0', 'I1'], 1.15, 0, guard=False)\n"
                "    c.shared_guard('nfet', 'VSS', [a, b], margin=0.3)\n"
                "    p = c.row(['L0', 'L1'], 0, 8.0, guard=False)\n"
                "    c.shared_guard('pfet', 'VDD', [p], margin=0.3)\n"
                "    acc = c.pin_access('TAIL', 'SD1')\n"
                "    print('PIN_ACCESS_SUMMARY:', acc['summary'])\n"
            )
            r_fail = run_v2(prog_print, _sample_ota_task(), work / "ex_print", level="L1")
            self.assertFalse(r_fail["exec"])
            self.assertIn("PIN_ACCESS_SUMMARY:", r_fail["error"])
            self.assertIn("BLOCKED by M1 net='DP'", r_fail["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- F7: vendored native.py/pins.py with hash verification, zero sealed-kit reads ---
    def test_f7_vendored_native_and_no_sealed_kit_paths(self):
        be = Sky130Backend()
        vendor_dir = (PKG_ROOT / "backends/vendor/sky130_native").resolve()
        self.assertEqual(be.native_dir.resolve(), vendor_dir)
        prov = json.loads((vendor_dir / "PROVENANCE.json").read_text(encoding="utf-8"))
        for fname, info in prov["files"].items():
            raw = (vendor_dir / fname).read_bytes()
            got = hashlib.sha256(raw).hexdigest()
            self.assertEqual(got, info["sha256"])
            self.assertEqual(len(raw), info["bytes"], f"PROVENANCE.json byte count mismatch for {fname}")

        # No runtime file in api/ or backends/ may reference absolute lab paths
        for sub in ("api", "backends"):
            for pyf in (PKG_ROOT / sub).glob("*.py"):
                text = pyf.read_text(encoding="utf-8")
                self.assertNotIn("/share/" + "data", text)

    # --- Docs: exact Qwen3 token count <= 2500 & backend portability ---
    def test_docs_exact_qwen3_token_budget_and_portability(self):
        be = Sky130Backend()
        doc_sky = generate_api_doc(be)
        saved_doc = (PKG_ROOT / "docs/API_DOC.md").read_text(encoding="utf-8")
        self.assertEqual(doc_sky, saved_doc, "docs/API_DOC.md is out of sync with doc_generator.py")

        # Exact token count <= 2500 when optional tokenizer JSON is provided; always <= 8000 chars
        self.assertLessEqual(len(doc_sky), 8000, f"API_DOC too long: {len(doc_sky)} chars")
        if os.environ.get("TSUMIKI_TOKENIZER_JSON"):
            qtok = count_qwen3_tokens(doc_sky)
            self.assertLessEqual(qtok, 2500, f"API_DOC too long: {qtok} tokens (> 2500)")

        # Must document relative placement, m>1, readable pin_access, and no in-sandbox task queries
        self.assertIn("r0.bbox[2]", doc_sky)
        self.assertIn("A[0]", doc_sky)
        self.assertIn("acc['summary']", doc_sky)
        self.assertNotIn("c.device_spec(", doc_sky)

        class _AltBackend:
            def __init__(self, base_tech):
                t = json.loads(json.dumps(base_tech))
                t["name"] = "open_demo_pdk"
                t["grid_um"] = 0.01
                t["routing"]["3"]["name"] = "M3_ALT"
                t["routing"]["4"]["name"] = "M4_ALT"
                self.tech = t

        doc_alt = generate_api_doc(_AltBackend(be.tech))
        self.assertIn("open_demo_pdk", doc_alt)
        self.assertIn("0.01 µm", doc_alt)
        self.assertNotIn("sky130", doc_alt.lower())

    # --- R1: try/except, format/format_map, universal2, fmt_closure, order brute-force ---
    def test_r1_forbids_try_format_universal2_fmt_closure_and_order_bruteforce(self):
        import re

        # 1) Fable's universal2.py (exception-driven task-agnostic placement template)
        universal2_prog = (
            "def build(c):\n"
            "    fets = {}\n"
            "    ids = []\n"
            "    try:\n"
            "        c.footprint('?')\n"
            "    except Exception as e:\n"
            "        ids = list(e.details['valid_ids'])\n"
            "    for d in ids:\n"
            "        kind = None\n"
            "        body = None\n"
            "        try:\n"
            "            c.footprint(d, zz=1)\n"
            "        except Exception as e:\n"
            "            kind = e.details['kind']\n"
            "        try:\n"
            "            c.footprint(d, nets={'B': '?'})\n"
            "        except Exception as e:\n"
            "            body = e.details.get('expected_net')\n"
            "        fets.setdefault((kind, body), []).append(d)\n"
            "    y = 0.0\n"
            "    for key in sorted(fets):\n"
            "        x = 0.0\n"
            "        hs = []\n"
            "        for d in fets[key]:\n"
            "            h = c.place(d, x, y, guard=False, anchor='ll')\n"
            "            hs.append(h)\n"
            "            x = c.snap(h.bbox[2] + 0.7)\n"
            "        g = c.shared_guard(key[0], key[1], hs, margin=0.5)\n"
            "        y = c.snap(g.bbox[3] + 3.5)\n"
        )
        # 2) Fable's fmt_closure & format_map introspection probes
        fmt_closure_prog = (
            "def build(c):\n"
            "    print('{0.place.__func__.__closure__[0].cell_contents._binding.unit_order}'.format(c))\n"
        )
        fmt_globals_prog = (
            "def build(c):\n"
            "    print('{0.place.__func__.__globals__}'.format(c))\n"
        )
        fmt_map_prog = (
            "def build(c):\n"
            "    print('{c.version}'.format_map({'c': c}))\n"
        )
        trystar_prog = (
            "def build(c):\n"
            "    try:\n"
            "        c.footprint('?')\n"
            "    except* ValueError:\n"
            "        pass\n"
        )
        # 3) Fable's adv6.py in-program brute-force finger-order solver
        order_solver_prog = (
            "def build(c):\n"
            "    def perms(xs):\n"
            "        if len(xs) <= 1:\n"
            "            return [list(xs)]\n"
            "        out = []\n"
            "        for i in range(len(xs)):\n"
            "            for p in perms(xs[:i] + xs[i+1:]):\n"
            "                out.append([xs[i]] + p)\n"
            "        return out\n"
            "    for p in perms(['I0', 'I1', 'TAIL']):\n"
            "        try:\n"
            "            c.row_footprint(p, guard=False)\n"
            "            c.row(p, 0, 0, guard=False)\n"
            "            break\n"
            "        except Exception:\n"
            "            pass\n"
        )

        for name, prog, expected_kw in [
            ("universal2", universal2_prog, "try/except"),
            ("fmt_closure", fmt_closure_prog, "format"),
            ("fmt_globals", fmt_globals_prog, "format"),
            ("fmt_map", fmt_map_prog, "format_map"),
            ("trystar", trystar_prog, "try/except"),
            ("order_bruteforce", order_solver_prog, "try/except"),
            ("builtin_format", "def build(c):\n    format(c)\n", "format"),
        ]:
            with self.assertRaises(ValueError, msg=f"{name} must be rejected by static_check") as ctx:
                static_check(prog, level="L1")
            self.assertIn(expected_kw, str(ctx.exception).lower(), f"{name}: unexpected error {ctx.exception}")

        # Verify through run_v2 as well (rejected before spawning bwrap)
        work = self._mk_tmp("r1_sbx_")
        try:
            task = _sample_ota_task()
            for name, prog in [
                ("universal2", universal2_prog),
                ("fmt_closure", fmt_closure_prog),
                ("order_bruteforce", order_solver_prog),
            ]:
                r = run_v2(prog, task, work / name, level="L1", static=True)
                self.assertFalse(r["exec"], f"{name} must be rejected by run_v2")
                self.assertFalse(r.get("bwrap"), f"{name} should fail statically before bwrap")
                self.assertIn("static:", r["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

        # All API_DOC.md Python examples must still pass the stricter static_check
        doc_text = (PKG_ROOT / "docs/API_DOC.md").read_text(encoding="utf-8")
        doc_examples = re.findall(r"```python\n(.*?)```", doc_text, re.S)
        self.assertGreaterEqual(len(doc_examples), 3)
        for idx, ex in enumerate(doc_examples):
            static_check(ex, level="L1")

    def test_r1_exceptions_do_not_expose_task_enumerating_data(self):
        c = LayoutV2(_sample_ota_task(), backend=self.backend)

        with self.assertRaises(UnknownDeviceError) as ctx:
            c.footprint("?")
        self.assertNotIn("valid_ids", ctx.exception.details)
        for uid in ("I0", "I1", "TAIL", "L0", "L1"):
            self.assertNotIn(uid, str(ctx.exception))

        with self.assertRaises(UnknownDeviceError) as ctx:
            c.row(["?"], 0, 0)
        self.assertNotIn("valid_ids", ctx.exception.details)
        for uid in ("I0", "I1", "TAIL", "L0", "L1"):
            self.assertNotIn(uid, str(ctx.exception))

        with self.assertRaises(InvalidOptionError) as ctx:
            c.footprint("TAIL", zz=1)
        self.assertNotIn("kind", ctx.exception.details)
        self.assertNotIn("allowed", ctx.exception.details)
        self.assertNotIn("nfet", str(ctx.exception))

        with self.assertRaises(WrongConnectionError) as ctx:
            c.footprint("TAIL", nets={"B": "?"})
        self.assertNotIn("expected_net", ctx.exception.details)
        self.assertNotIn("VSS", str(ctx.exception))

        with self.assertRaises(TaskSpecOverrideError) as ctx:
            c.footprint("TAIL", w=1)
        self.assertNotIn("nfet", str(ctx.exception))
        self.assertNotIn("sky130_fd_pr__nfet_01v8", str(ctx.exception))
        self.assertNotIn("w=3.0", str(ctx.exception))

        with self.assertRaises(UnknownNetError) as ctx:
            c.external_pin("?", 0, 0)
        self.assertNotIn("valid_nets", ctx.exception.details)
        for net in ("INP", "INN", "VDD", "VSS", "BIAS"):
            self.assertNotIn(net, str(ctx.exception))

        with self.assertRaises(WrongConnectionError) as ctx:
            c.external_pin("INP", 0, 0)
        self.assertNotIn("devices_on_net", ctx.exception.details)
        self.assertNotIn("I0", str(ctx.exception))

        with self.assertRaises(WrongConnectionError) as ctx:
            c.shared_guard("nfet", "VDD", (0, 0, 2, 2))
        self.assertNotIn("valid_body_nets", ctx.exception.details)
        self.assertNotIn("VSS", str(ctx.exception))

        with self.assertRaises(WrongConnectionError) as ctx:
            c.place("TAIL", 0, 0, start_net="INP")
        self.assertNotIn("allowed_start_nets", ctx.exception.details)
        self.assertNotIn("VSS", str(ctx.exception))

    # --- R2: immutable internal binding & deep-copied exception details (adv7.log) ---
    def test_r2_no_mutable_internal_lists_and_completeness_unbypassable(self):
        from tsumiki.api.errors import LayoutV2Error

        c = LayoutV2(_sample_mult_task(), backend=self.backend)
        self.assertIsInstance(c._binding.unit_order, tuple)
        self.assertIsInstance(c._binding.by_base["A"], tuple)

        # LayoutV2Error must deep-copy details so caller mutation never mutates source lists
        backing = ["A[0]", "A[1]"]
        err = LayoutV2Error("test", details={"items": backing})
        err.details["items"].pop()
        self.assertEqual(backing, ["A[0]", "A[1]"])

        # Fable's adv7.py completeness-bypass attempt
        adv7_prog = (
            "def build(c):\n"
            "    try:\n"
            "        c.footprint('?')\n"
            "    except Exception as e:\n"
            "        if 'valid_ids' in e.details:\n"
            "            e.details['valid_ids'].remove('A[1]')\n"
            "    c.place('A[0]', 0, 0, anchor='ll')\n"
        )
        work = self._mk_tmp("r2_adv7_")
        try:
            task = _sample_mult_task()
            r_static = run_v2(adv7_prog, task, work / "s", level="L1", static=True)
            self.assertFalse(r_static["exec"])
            self.assertIn("static:", r_static["error"])

            # Even with static=False, completeness cannot be bypassed; A[1] must be caught missing
            r_rt = run_v2(adv7_prog, task, work / "rt", level="L1", static=False)
            self.assertFalse(r_rt["exec"], f"Completeness check bypassed! {r_rt}")
            self.assertIn("MissingDeviceError", r_rt["error"])
            self.assertIn("A[1]", r_rt["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- R3: converter offline host guardrails (format block, timeout, runbook) ---
    def test_r3_converter_blocks_format_leak_enforces_timeout_and_has_runbook(self):
        import time

        task = _sample_ota_task()
        fmt_host_prog = (
            "def build(c):\n"
            "    print('{0.row.__func__.__closure__[0].cell_contents._backend.make_pcell.__globals__[__file__]}'.format(c))\n"
        )
        res_fmt = convert_api24_to_v2(fmt_host_prog, task, backend=self.backend, verify_v2=True)
        self.assertFalse(res_fmt.ok)
        self.assertIn("format", (res_fmt.reason or "").lower())

        # Infinite loop must terminate promptly under timeout_s
        loop_prog = "def build(c):\n    while True:\n        pass\n"
        t0 = time.monotonic()
        res_to = convert_api24_to_v2(loop_prog, task, backend=self.backend, timeout_s=1.0)
        elapsed = time.monotonic() - t0
        self.assertFalse(res_to.ok)
        self.assertIn("converter_timeout", res_to.reason or "")
        self.assertLess(elapsed, 4.0, f"Converter timeout took too long: {elapsed:.2f} s")

        # Converter module docstring must explicitly warn about offline host execution
        conv_src = (PKG_ROOT / "converter/api24_to_v2.py").read_text(encoding="utf-8")
        self.assertIn("host", conv_src.lower())
        self.assertIn("offline", conv_src.lower())

    # --- Requirement 4: error-message length capping (long option / excessive prints) ---
    def test_error_message_cap_long_option_and_excessive_prints(self):
        task = _sample_ota_task()
        work = self._mk_tmp("cap_err_")
        try:
            # 1) Long option value (patt='A'*5000) must NOT drown out InvalidOptionError
            long_opt_prog = "def build(c):\n    c.place('TAIL', 0, 0, patt='A' * 5000)\n"
            r_opt = run_v2(long_opt_prog, task, work / "long_opt", level="L1")
            self.assertFalse(r_opt["exec"])
            self.assertLessEqual(len(r_opt["error"]), 4000)
            self.assertIn("InvalidOptionError", r_opt["error"])
            self.assertIn("patt", r_opt["error"])
            self.assertIn("len=5000", r_opt["error"])

            # 2) Many prints before a causal error must flag truncation AND preserve the causal line
            spam_prog = (
                "def build(c):\n"
                "    for i in range(2000):\n"
                "        print('NOISE_LINE_' * 20)\n"
                "    c.place('TAIL', 0, 0, grw=1e9)\n"
            )
            r_spam = run_v2(spam_prog, task, work / "spam", level="L1")
            self.assertFalse(r_spam["exec"])
            self.assertLessEqual(len(r_spam["error"]), 4000)
            self.assertIn("truncated", r_spam["error"].lower())
            self.assertIn("InvalidOptionError", r_spam["error"])
            self.assertIn("grw", r_spam["error"])

            # 3) Even with static=False (unbounded print + huge raw ValueError), host _extract_error_log preserves head
            raw_spam = (
                "def build(c):\n"
                "    for i in range(500):\n"
                "        print('RAWSPAM_' * 25)\n"
                "    raise ValueError('CAUSAL_TAG_' + 'Z' * 10000)\n"
            )
            r_raw = run_v2(raw_spam, task, work / "raw_spam", level="L1", static=False)
            self.assertFalse(r_raw["exec"])
            self.assertLessEqual(len(r_raw["error"]), 4000)
            self.assertIn("truncated", r_raw["error"].lower())
            self.assertIn("ValueError: CAUSAL_TAG_", r_raw["error"])
        finally:
            shutil.rmtree(work, ignore_errors=True)


def _sample_fully_diff_task() -> dict:
    return {
        "id": "unit_fdiff",
        "ports": ["BIAS", "INP", "INN", "OUTP", "OUTN", "VDD", "VSS"],
        "devices": [
            {"name": "I0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["OUTP", "INP", "TAIL", "VSS"]},
            {"name": "I1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["OUTN", "INN", "TAIL", "VSS"]},
            {"name": "TAIL", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["TAIL", "BIAS", "VSS", "VSS"]},
            {"name": "L0", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["OUTP", "BIAS", "VDD", "VDD"]},
            {"name": "L1", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["OUTN", "BIAS", "VDD", "VDD"]},
        ],
    }


def _sample_bias_ota_macro_task() -> dict:
    return {
        "id": "unit_bias_ota_macro",
        "ports": ["IREF", "INP", "INN", "OUT", "VDD", "VSS"],
        "devices": [
            # Bias block
            {"name": "MB0", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["VBIAS", "VBIAS", "VSS", "VSS"]},
            {"name": "MB1", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["VBIAS", "IREF", "VDD", "VDD"]},
            # OTA block
            {"name": "MT", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["TAIL", "VBIAS", "VSS", "VSS"]},
            {"name": "M1", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["DP", "INP", "TAIL", "VSS"]},
            {"name": "M2", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["OUT", "INN", "TAIL", "VSS"]},
            {"name": "ML0", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["DP", "DP", "VDD", "VDD"]},
            {"name": "ML1", "kind": "pfet", "model": "sky130_fd_pr__pfet_01v8", "w": 2.0, "l": 0.5, "nf": 2, "m": 1, "nets": ["OUT", "DP", "VDD", "VDD"]},
        ],
    }


def _net_route_length(c: LayoutV2, net: str, lev: int | None = None) -> float:
    total = 0.0
    for l, x0, y0, x1, y1 in c._routed_segments.get(net, []):
        if lev is None or l == lev:
            total += abs(x1 - x0) + abs(y1 - y0)
    return round(total, 4)


class TestApiV1Features(unittest.TestCase):
    """Comprehensive unit tests for TSUMIKI API v1.0 layout & routing features."""

    @classmethod
    def setUpClass(cls):
        cls.backend = Sky130Backend()

    def _mk_tmp(self, prefix: str) -> Path:
        base = Path(tempfile.gettempdir()) / "tsumiki_unit_tmp"
        base.mkdir(exist_ok=True)
        return Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))

    def test_v1_diff_pair_validation(self):
        c = LayoutV2(_sample_fully_diff_task(), backend=self.backend)
        with self.assertRaises(UnknownNetError):
            c.diff_pair("NO_SUCH", "INN")
        with self.assertRaises(ValueError):
            c.diff_pair("INP", "INP")
        with self.assertRaises(InvalidOptionError):
            c.diff_pair("INP", "INN", spacing=0.2)
        with self.assertRaises(OffGridError):
            c.diff_pair("INP", "INN", axis=1.234)
        rec = c.diff_pair("OUTP", "OUTN", axis=5.0, spacing=0.7)
        self.assertEqual(rec["net_p"], "OUTP")
        self.assertEqual(rec["net_n"], "OUTN")
        with self.assertRaises(ValueError):
            c.diff_pair("OUTP", "INP")

    def test_v1_diff_pair_exact_mirror_symmetry_zero_m4_asymmetry(self):
        import klayout.db as k

        c = LayoutV2(_sample_fully_diff_task(), backend=self.backend)
        # Place left/right devices mirror-symmetrically around x=5.0
        i0 = c.place("I0", 0.0, 0.0, guard=False, anchor="ll")
        i1 = c.place("I1", c.snap(10.0 - (i0.bbox[2] - i0.bbox[0])), 0.0, guard=False, anchor="ll", mirror=True)
        tail = c.place("TAIL", c.snap(5.0), c.snap(i0.bbox[1] - 4.0), guard=False, anchor="center")
        c.shared_guard("nfet", "VSS", [i0, i1, tail], margin=0.5)
        l0 = c.place("L0", 0.0, c.snap(i0.bbox[3] + 4.5), guard=False, anchor="ll")
        l1 = c.place("L1", c.snap(10.0 - (l0.bbox[2] - l0.bbox[0])), c.snap(i0.bbox[3] + 4.5), guard=False, anchor="ll", mirror=True)
        c.shared_guard("pfet", "VDD", [l0, l1], margin=0.5)
        c.diff_pair("OUTP", "OUTN")
        c.route_all()
        c.label_ports()

        # Verify exact matched M3 and M4 lengths and zero M4 area asymmetry!
        lp3, ln3 = _net_route_length(c, "OUTP", 3), _net_route_length(c, "OUTN", 3)
        lp4, ln4 = _net_route_length(c, "OUTP", 4), _net_route_length(c, "OUTN", 4)
        self.assertAlmostEqual(lp3, ln3, places=3, msg=f"M3 mismatch: {lp3} vs {ln3}")
        self.assertAlmostEqual(lp4, ln4, places=3, msg=f"M4 mismatch: {lp4} vs {ln4}")
        area_p4 = c._fixed[("OUTP", 4)].merged().area() * 1e-6
        area_n4 = c._fixed[("OUTN", 4)].merged().area() * 1e-6
        self.assertAlmostEqual(area_p4, area_n4, places=3, msg=f"M4 area asymmetry: {area_p4} vs {area_n4}")

    def test_v1_diff_pair_abba_and_asymmetric_ota_guided_routing(self):
        # 1) Interdigitated ABBA diff pair (ports span across mirror axis)
        c1 = LayoutV2(_sample_diffpair_task(), backend=self.backend)
        row = c1.row(["M1", "M2", "M2", "M1"], 0.0, 0.0, guard=False, gate_con_pos="bottom", inter_sd_l=0.75)
        mt = c1.place("MT", c1.snap(row.bbox[2] + 1.2), 0.0, guard=False, anchor="ll")
        dl = c1.place("DL", c1.snap(row.bbox[0] - 2.5), 0.0, guard=False, anchor="ll")
        dr = c1.place("DR", c1.snap(mt.bbox[2] + 1.2), 0.0, guard=False, anchor="ll")
        c1.shared_guard("nfet", "VSS", [row, mt, dl, dr], margin=0.5)
        c1.diff_pair("INP", "INN")
        c1.route_all()
        c1.label_ports()
        self.assertGreater(_net_route_length(c1, "INP"), 0.0)
        self.assertGreater(_net_route_length(c1, "INN"), 0.0)

        # 2) Asymmetric-load 5T OTA (DP has 4 pins, DN has 2 pins)
        c2 = LayoutV2(_sample_ota_task(), backend=self.backend)
        r_in = c2.row(["I0", "I1"], 0.0, 0.0, guard=False, anchor="ll")
        r_tail = c2.place("TAIL", c2.snap(r_in.bbox[2] + 1.2), 0.0, guard=False, anchor="ll")
        gn = c2.shared_guard("nfet", "VSS", [r_in, r_tail], margin=0.5)
        px, py = c2.align_block(gn, side="top", gap=2.6)
        r_load = c2.row(["L0", "L1"], px, py, guard=False, anchor="ll")
        c2.shared_guard("pfet", "VDD", [r_load], margin=0.5)
        c2.diff_pair("DP", "DN")
        c2.route_all()
        c2.label_ports()
        self.assertGreater(_net_route_length(c2, "DP"), 0.0)
        self.assertGreater(_net_route_length(c2, "DN"), 0.0)

    def test_v1_shield_net_validation_and_stitched_zero_floating_islands(self):
        c = LayoutV2(_sample_bias_ota_macro_task(), backend=self.backend)
        with self.assertRaises(UnknownNetError):
            c.shield_net("NO_NET", "VSS")
        with self.assertRaises(ValueError):
            c.shield_net("VSS", "VSS")
        with self.assertRaises(InvalidOptionError):
            c.shield_net("VBIAS", "VSS", width=0.1)
        with self.assertRaises(InvalidOptionError):
            c.shield_net("VBIAS", "VSS", gap=0.1)

        # Build Bias + OTA separated horizontally so VBIAS has a long M3 trunk over VSS rail
        mb0 = c.place("MB0", 0.0, 0.0, guard=False, anchor="ll")
        gn_b = c.shared_guard("nfet", "VSS", [mb0], margin=0.5)
        bx, by = c.align_block(gn_b, side="top", gap=2.6)
        mb1 = c.place("MB1", bx, by, guard=False, anchor="ll")
        gp_b = c.shared_guard("pfet", "VDD", [mb1], margin=0.5)

        ox, oy = c.align_block([gn_b, gp_b], side="right", gap=2.5)
        mt = c.place("MT", ox, 0.0, guard=False, anchor="ll")
        mx, my = c.align_block(mt, side="right", gap=1.0)
        m12 = c.row(["M1", "M2"], mx, my, guard=False, anchor="ll")
        gn_o = c.shared_guard("nfet", "VSS", [mt, m12], margin=0.5)
        plx, ply = c.align_block(gn_o, side="top", gap=2.6)
        ml01 = c.row(["ML0", "ML1"], plx, ply, guard=False, anchor="ll")
        c.shared_guard("pfet", "VDD", [ml01], margin=0.5)

        c.power_ring("VDD", "VSS", width=1.2, margin=0.9, via_size=1.0)
        c.shield_net("VBIAS", shield="VSS", width=0.3)
        c.route_all()
        c.label_ports()

        # Verify shield segments were actually placed AND zero floating VSS metal islands exist!
        self.assertGreaterEqual(c._shield_segments_placed.get("VBIAS", 0), 1)
        self.backend._ensure_native()
        graph = self.backend._pins_mod.PinGraph(c.ly, c.top)
        vss_roots = set()
        for p in c.ports:
            if p.net == "VSS" and p.layer >= 3:
                try:
                    vss_roots.add(graph.at(f"m{p.layer}", round(p.x * 1000), round(p.y * 1000)))
                except ValueError:
                    pass
        # Every shield polygon recorded under shield:VBIAS must share a connected root with VSS
        self.assertGreaterEqual(len(vss_roots), 1)
        for (net_k, lev_k, owner_k), reg in c._upper_metal_owners.items():
            if owner_k == "shield:VBIAS":
                for poly in reg.each():
                    pt = poly.bbox().center()
                    r_sh = graph.at(f"m{lev_k}", pt.x, pt.y)
                    self.assertIn(r_sh, vss_roots, f"Floating shield polygon on M{lev_k} at {pt}!")

    def test_v1_power_bus_four_sides_and_validation(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        with self.assertRaises(ValueError):
            c.power_bus("VDD", side="top")  # before placing devices
        n0 = c.place("N0", 0.0, 0.0, guard=False, anchor="ll")
        p0 = c.place("P0", 0.0, c.snap(n0.bbox[3] + 3.0), guard=False, anchor="ll")
        c.shared_guard("nfet", "VSS", [n0], margin=0.5)
        c.shared_guard("pfet", "VDD", [p0], margin=0.5)
        with self.assertRaises(InvalidOptionError):
            c.power_bus("VDD", side="diag")
        with self.assertRaises(InvalidOptionError):
            c.power_bus("VDD", layer=2)
        with self.assertRaises(InvalidOptionError):
            c.power_bus("VDD", offset=0.1)

        a_vdd, b_vdd = c.power_bus("VDD", side="top", width=1.2, offset=0.9, via_size=1.0)
        a_vss, b_vss = c.power_bus("VSS", side="bottom", width=1.2, offset=0.9, via_size=1.0)
        self.assertEqual(a_vdd.layer, 3)
        self.assertEqual(a_vss.layer, 3)
        self.assertGreater(a_vdd.y, p0.bbox[3] + 0.9)
        self.assertLess(a_vss.y, n0.bbox[1] - 0.9)
        self.assertGreaterEqual(c._net_rules["VDD"]["width"], 0.8)
        self.assertAlmostEqual(c._net_rules["VDD"]["via_size"], 1.0)
        c.route_all()
        c.label_ports()

        # Left/right automatic M4 buses
        c2 = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n1 = c2.place("N0", 0.0, 0.0, guard=False, anchor="ll")
        p1 = c2.place("P0", c2.snap(n1.bbox[2] + 3.0), 0.0, guard=False, anchor="ll")
        c2.shared_guard("nfet", "VSS", [n1], margin=0.5)
        c2.shared_guard("pfet", "VDD", [p1], margin=0.5)
        lv, _ = c2.power_bus("VSS", side="left")
        rv, _ = c2.power_bus("VDD", side="right")
        self.assertEqual(lv.layer, 4)
        self.assertEqual(rv.layer, 4)
        c2.route_all()
        c2.label_ports()

    def test_v1_power_ring_sides_2_and_4(self):
        for sides in (2, 4):
            c = LayoutV2(_sample_ota_task(), backend=self.backend)
            r_in = c.row(["I0", "I1"], 0.0, 0.0, guard=False, anchor="ll")
            r_t = c.place("TAIL", c.snap(r_in.bbox[2] + 1.0), 0.0, guard=False, anchor="ll")
            gn = c.shared_guard("nfet", "VSS", [r_in, r_t], margin=0.5)
            px, py = c.align_block(gn, side="top", gap=2.6)
            r_l = c.row(["L0", "L1"], px, py, guard=False, anchor="ll")
            c.shared_guard("pfet", "VDD", [r_l], margin=0.5)
            ring = c.power_ring("VDD", "VSS", width=1.2, margin=0.9, via_size=1.0, sides=sides)
            self.assertEqual(ring["sides"], sides)
            self.assertIsNotNone(ring["vdd"])
            self.assertIsNotNone(ring["vss"])
            c.route_all()
            c.label_ports()

    def test_v1_align_block_all_sides_and_target_bbox(self):
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n0 = c.place("N0", 0.0, 0.0, guard=False, anchor="ll")
        fp_p = c.footprint("P0", guard=False)
        tw = fp_p[2] - fp_p[0]
        th = fp_p[3] - fp_p[1]

        rx, ry = c.align_block(n0, side="right", gap=1.5)
        self.assertAlmostEqual(rx, c.snap(n0.bbox[2] + 1.5), places=4)
        self.assertAlmostEqual(ry, c.snap(n0.bbox[1]), places=4)

        lx, ly = c.align_block([n0], side="left", gap=1.5, target_bbox=fp_p)
        self.assertAlmostEqual(lx, c.snap(n0.bbox[0] - 1.5 - tw), places=4)

        tx, ty = c.align_block(n0.bbox, side="top", gap=2.6, align="center", target_bbox=fp_p)
        self.assertAlmostEqual(ty, c.snap(n0.bbox[3] + 2.6), places=4)
        self.assertAlmostEqual(tx, c.snap((n0.bbox[0] + n0.bbox[2]) / 2.0 - tw / 2.0), places=4)

        bx, by = c.align_block(n0, side="bottom", gap=2.0, align="max", target_bbox=fp_p)
        self.assertAlmostEqual(by, c.snap(n0.bbox[1] - 2.0 - th), places=4)
        self.assertAlmostEqual(bx, c.snap(n0.bbox[2] - tw), places=4)

        with self.assertRaises(InvalidOptionError):
            c.align_block(n0, side="north")
        with self.assertRaises(InvalidOptionError):
            c.align_block(n0, align="middle")
        with self.assertRaises(InvalidOptionError):
            c.align_block(n0, gap=-0.5)

    def test_v1_sandbox_all_five_features_end_to_end(self):
        prog = (
            "def build(c):\n"
            "    mb0 = c.place('MB0', 0, 0, guard=False, anchor='ll')\n"
            "    gn_b = c.shared_guard('nfet', 'VSS', [mb0], margin=0.5)\n"
            "    bx, by = c.align_block(gn_b, side='top', gap=2.6)\n"
            "    mb1 = c.place('MB1', bx, by, guard=False, anchor='ll')\n"
            "    gp_b = c.shared_guard('pfet', 'VDD', [mb1], margin=0.5)\n"
            "    ox, oy = c.align_block([gn_b, gp_b], side='right', gap=2.0)\n"
            "    mt = c.place('MT', ox, 0, guard=False, anchor='ll')\n"
            "    mx, my = c.align_block(mt, side='right', gap=1.0)\n"
            "    m12 = c.row(['M1', 'M2'], mx, my, guard=False, anchor='ll')\n"
            "    gn_o = c.shared_guard('nfet', 'VSS', [mt, m12], margin=0.5)\n"
            "    px, py = c.align_block(gn_o, side='top', gap=2.6)\n"
            "    ml01 = c.row(['ML0', 'ML1'], px, py, guard=False, anchor='ll')\n"
            "    c.shared_guard('pfet', 'VDD', [ml01], margin=0.5)\n"
            "    c.power_ring('VDD', 'VSS', width=1.2, margin=0.9, via_size=1.0)\n"
            "    c.diff_pair('DP', 'OUT')\n"
            "    c.shield_net('VBIAS', shield='VSS')\n"
        )
        work = self._mk_tmp("v23_sbx_all5_")
        try:
            res = run_v2(prog, _sample_bias_ota_macro_task(), work / "run", level="L1", static=True)
            self.assertTrue(res["exec"], f"sandbox run failed: {res}")
            self.assertTrue(res["bwrap"])
            self.assertTrue((work / "run/output.gds").stat().st_size > 1000)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def test_v1_analog_physical_quality_upgrades(self):
        # 1) shared_guard default grw=0.60 + 3-6 distributed multi-point body-tie taps + explicit override preserved
        c = LayoutV2(_sample_ota_task(), backend=self.backend)
        r_in = c.row(["I0", "I1"], 0, 0, guard=False, anchor="ll")
        r_t = c.place("TAIL", c.snap(r_in.bbox[2] + 1.0), 0, guard=False, anchor="ll")
        gn = c.shared_guard("nfet", "VSS", [r_in, r_t], margin=0.5)
        self.assertAlmostEqual(gn.parameters["grw"], 0.60, places=3)
        tap_keys = [k for k in gn.pins if k == "B" or k.startswith("B_")]
        self.assertGreaterEqual(len(tap_keys), 3, f"Expected >=3 guard taps, got {tap_keys}")
        self.assertLessEqual(len(tap_keys), 6, f"Expected <=6 guard taps, got {tap_keys}")
        r_l = c.row(["L0", "L1"], 0, c.snap(gn.bbox[3] + 2.6), guard=False, anchor="ll")
        gp = c.shared_guard("pfet", "VDD", [r_l], margin=0.5, grw=0.35)
        self.assertAlmostEqual(gp.parameters["grw"], 0.35, places=3)

        # 2) shield_net defaults to 0.60 um for power nets and 0.30 um for non-power nets
        sh_vss = c.shield_net("INP", "VSS")
        self.assertAlmostEqual(sh_vss["width"], 0.60, places=3)
        sh_sig = c.shield_net("INN", "BIAS")
        self.assertAlmostEqual(sh_sig["width"], 0.30, places=3)

        # 3) power_ring lifts drop_w cap from 0.8 -> 1.4 um (width=1.6 -> drop_w=1.4)
        c.power_ring("VDD", "VSS", width=1.6, margin=0.9)
        self.assertAlmostEqual(c._net_rules["VDD"]["width"], 1.4, places=3)
        self.assertAlmostEqual(c._net_rules["VSS"]["width"], 1.4, places=3)
        self.assertAlmostEqual(c._net_rules["VDD"]["via_size"], 1.4, places=3)
        c.route_all()
        c.label_ports()

        # 4) Auto-scale sd_con_col on wide FETs with exact parity across place/row/footprint/row_footprint
        wide_task = {
            "id": "v24_wide_fet_test",
            "family": "v24_test",
            "subckt": "TOP",
            "ports": ["G1", "D1", "G2", "D2", "VSS"],
            "devices": [
                {"name": "M20", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 5.0, "l": 0.5, "nf": 4, "m": 1, "nets": ["D1", "G1", "VSS", "VSS"]},
                {"name": "M48", "kind": "nfet", "model": "sky130_fd_pr__nfet_01v8", "w": 8.0, "l": 0.5, "nf": 6, "m": 1, "nets": ["D2", "G2", "VSS", "VSS"]},
            ],
            "netlist": "",
            "constraints": {},
        }
        cw = LayoutV2(wide_task, backend=self.backend)
        fp20 = cw.footprint("M20", guard=False)
        rfp20 = cw.row_footprint(["M20"], guard=False)
        self.assertEqual(fp20, rfp20)
        m20 = cw.place("M20", 0.0, 0.0, guard=False)
        self.assertEqual(m20.parameters.get("sd_con_col"), 2)
        self.assertAlmostEqual(m20.bbox[2] - m20.bbox[0], fp20[2] - fp20[0], places=4)
        fp48 = cw.footprint("M48", guard=False)
        m48 = cw.place("M48", c.snap(m20.bbox[2] + 2.0), 0.0, guard=False, anchor="ll")
        self.assertEqual(m48.parameters.get("sd_con_col"), 3)
        self.assertAlmostEqual(m48.bbox[2] - m48.bbox[0], fp48[2] - fp48[0], places=4)

    def test_v1_api_doc_concise_and_covers_all_five_features(self):
        doc_path = PKG_ROOT / "docs/API_DOC.md"
        text = doc_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLessEqual(len(lines), 100, f"API_DOC.md too many lines: {len(lines)} (>100)")
        for sym in ("c.diff_pair(", "c.shield_net(", "c.power_bus(", "c.power_ring(", "c.align_block("):
            self.assertIn(sym, text, f"Missing {sym} in API_DOC.md")

    def test_v1_power_bus_auto_nudge_and_grader_telemetry(self):
        import importlib.util

        # Two power buses on the SAME side for different nets must auto-nudge with zero DRC overlap
        c = LayoutV2(_sample_inverter_task(), backend=self.backend)
        n0 = c.place("N0", 0.0, 0.0, guard=False, anchor="ll")
        p0 = c.place("P0", 0.0, c.snap(n0.bbox[3] + 3.0), guard=False, anchor="ll")
        c.shared_guard("nfet", "VSS", [n0], margin=0.5)
        c.shared_guard("pfet", "VDD", [p0], margin=0.5)
        a1, _ = c.power_bus("VDD", side="top", width=0.8, offset=0.8, layer=3, via_size=0.8)
        a2, _ = c.power_bus("VSS", side="top", width=0.8, offset=0.8, layer=3, via_size=0.8)
        self.assertGreaterEqual(abs(a2.y - a1.y), 1.15, f"Expected auto-nudge separation, got {a1.y} vs {a2.y}")
        c.route_all()
        c.label_ports()

        # Verify verifier.grade_one AST telemetry extraction
        from verifier.grade_one import extract_program_telemetry
        prog = (
            "def build(c):\n"
            "    c.align_block([], side='right')\n"
            "    c.power_ring('VDD', 'VSS')\n"
            "    c.diff_pair('INP', 'INN')\n"
            "    c.shield_net('VCTRL', 'VSS')\n"
        )
        tel = extract_program_telemetry(prog)
        self.assertTrue(tel["diff_pair_used"])
        self.assertTrue(tel["shield_net_used"])
        self.assertTrue(tel["power_ring_used"])
        self.assertTrue(tel["align_block_used"])
        self.assertFalse(tel["power_bus_used"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
