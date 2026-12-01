"""Canonical TSUMIKI API v1.0 system prompts for LLM evaluation."""
from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DOC_PATH = REPO_ROOT / "tsumiki/docs/API_DOC.md"
API_DOC = API_DOC_PATH.read_text(encoding="utf-8")

GUIDED_HEADER = (
    "Write only the complete Python def build(c) program, with no reasoning or prose. "
    "Use the documented device-level placement API only (no macros, no task-query calls), "
    "pack devices compactly inside shared guard rings (keeping distinct PFET bulk nets in separate nwell guards) "
    "so total area stays well within limits and active density rho >= 0.12, "
    "place matched/differential pairs symmetrically and m>1 copies in clean horizontal rows, "
    "use c.align_block(...) to compose multi-block macros with clean aspect ratios, "
    "use c.power_ring('VDD', 'VSS', width=1.2, margin=0.9, via_size=1.0) or c.power_bus(...) for bold wide macro power rails and multi-cut vias "
    "(or c.net_rule(net, width=0.65, via_size=0.8) for additional supply nets ONLY; keep signal, gate, and bias nets at default 0.30 um width), "
    "and use c.diff_pair(net_p, net_n) for differential signal pairs and c.shield_net(net, shield='VSS') for sensitive analog nodes when appropriate.\n\n"
)

NEUTRAL_HEADER = (
    "Write only the complete Python def build(c) program, with no reasoning or prose. "
    "Use the documented device-level placement API only (no macros, no task-query calls). "
    "Pack devices compactly inside shared guard rings (keeping distinct PFET bulk nets in separate nwell guards) "
    "so total area stays within the task area bound, aspect ratio <= 4.0, and active density rho >= 0.10. "
    "Satisfy all task symmetry, matching (ABBA common-centroid where required), dummy, and net_classes constraints. "
    "Optional helpers such as c.align_block, c.power_ring, c.power_bus, c.net_rule, c.diff_pair, and c.shield_net "
    "are available when helpful, but not mandatory unless required by task constraints. "
    "Useful FET placement options: gate_con_pos='top' places gate contacts on top, inter_sd_l (um) widens inter-finger source/drain pitch for wide metal access, "
    "and sd_con_col (1..3) sets source/drain contact columns on wide FETs.\n\n"
)

UNIFIED_SYS_PROMPT = GUIDED_HEADER + API_DOC
NEUTRAL_SYS_PROMPT = NEUTRAL_HEADER + API_DOC
