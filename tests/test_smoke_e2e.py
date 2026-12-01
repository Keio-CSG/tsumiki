"""End-to-end smoke tests for TSUMIKI v1.0 (compile + Magic DRC + Netgen LVS + ngspice RC-PEX)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.eval_non_llm import _emit_layout_program
from verifier.grade_one import grade_program
from verifier.pdk_config import get_pdk_config


def _eda_available() -> bool:
    cfg = get_pdk_config()
    return bool(
        cfg.magic_rc
        and cfg.magic_rc.is_file()
        and cfg.netgen_setup
        and cfg.netgen_setup.is_file()
        and shutil.which(cfg.magic_bin)
        and shutil.which(cfg.netgen_bin)
    )


@unittest.skipUnless(_eda_available(), "SKY130 PDK + Magic + Netgen required for E2E smoke tests")
class TestSmokeE2E(unittest.TestCase):
    def test_easy_benchmark_circuit_drc_lvs(self):
        bench = json.loads((REPO_ROOT / "benchmarks/easy_108.json").read_text())
        self.assertEqual(len(bench["tasks"]), 108)
        # Pick a compact single-block circuit from easy_108.json
        entry = next(t for t in bench["tasks"] if len(t["task"]["devices"]) <= 8 and not (t["task"].get("constraints") or {}).get("symmetric_pairs"))
        prog = _emit_layout_program(entry["task"], mode="row_placer", seed=2026112701)

        with tempfile.TemporaryDirectory(prefix="tsumiki_e2e_easy_") as td:
            res = grade_program(
                program=prog,
                task=entry["task"],
                out_dir=Path(td) / "grade",
                functional_required=False,
                run_klayout=False,
            )
            st = res["stages"]
            self.assertTrue(st["exec"], f"exec failed: {res['execution']}")
            self.assertTrue(st["DRC"], f"DRC failed: {res['grade']['physical'].get('drc_errors')}")
            self.assertTrue(st["LVS"], f"LVS failed: {res['grade']['physical'].get('lvs_summary')}")
            self.assertTrue(st["structure"], f"Structure failed: {res['grade']['physical'].get('structure')}")

    def test_rc_pex_ota_2stage_miller_full_signoff(self):
        cfg = get_pdk_config()
        if not (cfg.spice_lib and cfg.spice_lib.is_file() and shutil.which(cfg.ngspice_bin)):
            self.skipTest("ngspice + SKY130 SPICE models required for RC-PEX test")

        bench = json.loads((REPO_ROOT / "benchmarks/rc_pex_20.json").read_text())
        self.assertEqual(len(bench["tasks"]), 20)
        entry = next(t for t in bench["tasks"] if t["task_id"] == "pex_ota_2stage_miller")
        prog = (REPO_ROOT / "examples/ota_2stage_miller.py").read_text(encoding="utf-8")

        with tempfile.TemporaryDirectory(prefix="tsumiki_e2e_pex_") as td:
            res = grade_program(
                program=prog,
                task=entry["task"],
                out_dir=Path(td) / "grade",
                functional_required=True,
                manifest_path=REPO_ROOT / entry["manifest_path"],
                package_dir=REPO_ROOT / entry["package_dir"],
                run_klayout=False,
            )
            st = res["stages"]
            self.assertTrue(st["exec"], f"exec failed: {res['execution']}")
            self.assertTrue(st["DRC"], f"DRC failed: {res['grade']['physical'].get('drc_count')}")
            self.assertTrue(st["LVS"], "LVS failed")
            self.assertTrue(st["structure"], "Structure failed")
            self.assertTrue(st["constraints"], f"Constraints failed: {res['grade']['physical'].get('constraints')}")
            self.assertTrue(st["area"], "Area bound failed")
            self.assertTrue(st["ALW_eligibility"], f"ALW failed: {res['telemetry']}")
            self.assertTrue(st["PEX"], f"RC-PEX failed: {res['grade']['ALW_style'].get('electrical')}")
            self.assertTrue(st["full_pass"], f"Expected FULL PASS, got stages={st}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
