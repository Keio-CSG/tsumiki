"""Backend-driven API_DOC generator for TSUMIKI Layout API v1.0.

All process-specific parameters (grid, routing layers/widths/spaces, guard/well
rules, device bindings, ALW bounds) are read from the active PDKBackend tech
description. Examples are strictly T1-level (M8). Includes an exact Qwen3 BPE
token counter (pure Python, reading a local tokenizer.json if provided).
"""
from __future__ import annotations

import functools
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any

import os
_DEFAULT_QWEN3_TOKENIZER = (
    Path(os.environ["TSUMIKI_TOKENIZER_JSON"]) if os.environ.get("TSUMIKI_TOKENIZER_JSON") else None
)


def count_qwen3_tokens(text: str, tokenizer_json: str | Path | None = None) -> int:
    """Exact Qwen3 byte-level BPE token count (pure Python, no external deps)."""
    tok_path = Path(tokenizer_json) if tokenizer_json else _DEFAULT_QWEN3_TOKENIZER
    if tok_path is None or not tok_path.is_file():
        raise FileNotFoundError(f"Qwen3 tokenizer.json not found at {tok_path}")
    data = json.loads(tok_path.read_text(encoding="utf-8"))
    rank = {
        (tuple(m) if isinstance(m, list) else tuple(m.split(" "))): i
        for i, m in enumerate(data["model"]["merges"])
    }
    letter = r"[^\W\d_]"
    digit = r"\d"
    nln = r"(?:[^\r\n\w]|_)"
    nsln = r"(?:[^\s\w]|_)"
    pat = re.compile(
        rf"(?i:'s|'t|'re|'ve|'m|'ll|'d)|{nln}?{letter}+|{digit}| ?{nsln}+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+"
    )
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = list(bs)
    extra = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + extra)
            extra += 1
    b2u = dict(zip(bs, map(chr, cs)))

    @functools.lru_cache(maxsize=200000)
    def bpe_len(word: str) -> int:
        w = list(word)
        while len(w) > 1:
            best = None
            bi = None
            for i in range(len(w) - 1):
                r = rank.get((w[i], w[i + 1]))
                if r is not None and (best is None or r < best):
                    best = r
                    bi = (w[i], w[i + 1])
            if best is None:
                break
            out = []
            i = 0
            while i < len(w):
                if i < len(w) - 1 and (w[i], w[i + 1]) == bi:
                    out.append(w[i] + w[i + 1])
                    i += 2
                else:
                    out.append(w[i])
                    i += 1
            w = out
        return len(w)

    norm = unicodedata.normalize("NFC", text)
    total = 0
    for m in pat.finditer(norm):
        total += bpe_len("".join(b2u[b] for b in m.group(0).encode("utf-8")))
    return total


def generate_api_doc(backend: Any) -> str:
    """Render compact API_DOC.md (target <= 2,500 Qwen3 tokens) from active backend."""
    t = backend.tech
    tech_sha = hashlib.sha256(
        json.dumps(t, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()[:16]

    rt = t["routing"]
    gr = t["guard_rules"]
    pr = t["pin_and_rail"]
    alw = t["alw"]
    bindings = t["device_bindings"]

    routing_desc = "; ".join(
        f"M{lv} ({rt[str(lv)]['name']}, {rt[str(lv)]['direction']}, "
        f"w>={rt[str(lv)]['min_width_um']}um, s>={rt[str(lv)]['min_space_um']}um)"
        for lv in rt["levels"]
    )
    fet_opts = ", ".join(bindings["nfet"]["layout_options"])
    res_opts = ", ".join(bindings["res"]["layout_options"])
    dev_kinds = ", ".join(sorted(bindings.keys()))

    doc = f"""# TSUMIKI Layout API v1.0 ({t['api_version']} / PDK: {t['name']})

Write Python `def build(c): ...`. Units: µm, grid `{t['grid_um']} µm` (off-grid raises `OffGridError`; use `c.snap(v)`). Place all task devices before routing; the harness validates completeness, routes (L1), labels pins, and saves GDS. Grader reads **only the written GDS** (same-name labels never connect).

## 1. Typed Task Binding
Read device IDs, `w`/`l`/`nf`/`m`, and terminal nets from the **task prompt** (no in-sandbox task queries). Model, `w`/`l`/`nf`/`m`, and connectivity are auto-bound; **never** pass `w`/`l`/`nf`/`type`/`model`/`nets`/`gates`/`diffs`/`body` (`TaskSpecOverrideError`/`WrongConnectionError`) or legacy API24 `c.pcell`/`c.cap`/`c.res`/`c.row('nfet', ...)` (`LegacyAPIError`). Place every device — and each copy `'A[0]'..'A[m-1]'` when `m>1` — **exactly once** without active/poly/MIM overlap (`DeviceOverlapError`).
You own all layout decisions: row grouping/interdigitation/CC/dummies, coordinates, `rotation` (`0/90/180/270`), `mirror`, `flip`/`start_net`, guards, contact opts, power rails, pins, and (L2) routing.

## 2. Primitives
- **`c.place(device_id, x=0, y=0, *, guard=True, rotation=0, mirror=False, flip=False, start_net=None, anchor='origin', **opts)`**
  Places one device (`{dev_kinds}`). Returns handle (`PlacedRow` for FET, `PlacedDevice` for passive) with `.bbox=(x0,y0,x1,y1)`, `.terminal(name)`, `.body` (plus `.gate(i)`, `.diff(i)`, `.device_terminals(id)` on rows). Do not subscript handles/Ports (`.bbox` may be indexed). `anchor` in `'origin'|'ll'|'center'`. `flip=True` reverses S/D or swaps `P`/`N`; `start_net` fixes `SD0`. `guard`/`mirror`/`flip` must be `bool`. FET opts: `{fet_opts}`. Res opts: `{res_opts}` (`guard=False` sets `gr=0` under shared guard).
- **`c.row(devices, x=0, y=0, *, guard=True, rotation=0, mirror=False, flip=False, start_net=None, anchor='origin', **opts)`**
  Shared-diffusion row of compatible FETs (same kind/model/`w`/`l`/body). Pass distinct IDs once (`['M1','M2']`) or repeat each `nf` times (`['M1','M2','M2','M1']`). Multiplier copies (`'A[0]'`,`'A[1]'`) cannot share a row (`ImpossibleSharingError`).
- **Placement & multi-block helpers**:
  - `c.footprint(device_id, *, guard=True, rotation=0, mirror=False, **opts)` / `c.row_footprint(devices, ...)` -> `(x0,y0,x1,y1)`
  - `c.floorplan(items, columns=3, gap={rt['track_pitch_um']})` -> origin shifts `[(dx,dy), ...]`
  - `c.align_block(ref_items, *, side='right', gap=1.2, align='min', target_bbox=None)` -> snapped `(x,y)` aligned to `c.bounds(ref_items)` (`side` in `'right'|'left'|'top'|'bottom'`; pass `target_bbox` for `'left'`/`'bottom'` with `anchor='ll'`).
  - `c.bounds(items)` -> union bbox; `c.placement_bounds()` -> all-layer bbox; `c.get(device_id)`; `c.snap(v)`.
- **Guards, pins, power, diff-pair & shielding**:
  - `c.shared_guard(kind, body, bounds, margin={gr['default_margin_um']}, grw={gr['default_grw_um']})`: `kind` in `('nfet','pfet')`; never mix distinct PFET bulk nets.
  - `c.external_pin(net, x, y, layer={pr['external_pin_layers'][0]})`: `{pr['external_pin_size_um'][0]}x{pr['external_pin_size_um'][1]} µm` M{pr['external_pin_layers'][0]}/M{pr['external_pin_layers'][-1]} pad (edge tol `{pr['external_pin_edge_tol_um']} µm`).
  - `c.floorplan_rail(net, x0, y0, x1, y1, width=1.0, layer={pr['rail_layers'][-1]})`: M{pr['rail_layers'][0]}/M{pr['rail_layers'][-1]} rail (`{pr['rail_width_range_um'][0]}..{pr['rail_width_range_um'][1]} µm`).
  - `c.net_rule(net, *, width=0.6, via_size=None)`: M3/M4 width (`0.3..3.0 µm`) & multi-cut via size (`0.38..2.0 µm`; `0.8/1.0`=4-cut, `1.2`=6-cut, `1.5`=9-cut). Use `sd_con_col=2..4` on wide FETs.
  - `c.power_bus(net, side='top', *, width=1.2, offset=0.9, layer=None, via_size=1.0)`: bold full-span edge bus (`'top'|'bottom'|'left'|'right'`, default M3 top/bottom, M4 left/right) + wide `net_rule` & multi-cut vias.
  - `c.power_ring(vdd='VDD', vss='VSS', *, width=1.2, margin=0.9, via_size=1.0, sides=2)`: bold top `VDD` + bottom `VSS` M3 rails (`sides=2`, or 4-sided interleaved `sides=4`) + wide drops & multi-cut vias.
  - `c.diff_pair(net_p, net_n, *, axis=None, spacing=None)`: priority symmetric matched-track M3/M4 routing around `axis` (auto-fallback if congested).
  - `c.shield_net(net, shield='VSS', *, gap=None, width=0.3)`: flanks long M3/M4 trunks of sensitive `net` with DRC-clean `shield` wires stitched to `shield` (zero floating islands).
- **Diagnostics & L2**:
  - `c.pin_access(device_id, terminal=None)` -> `{{status ('ok'|'blocked'|'li_only'), summary, legal_via12, legal_access_m3, legal_via34, blockers}}`. Print `acc['summary']` on failure. Router failures raise `RoutingError`.
  - L2 only: `c.route(net, ports=None, waypoints=None, margin={rt['default_margin_um']})` (`margin` in `{rt['margin_range_um'][0]}..{rt['margin_range_um'][1]} µm`).

## 3. Active PDK Rules ({t['name']}, tech_sha={tech_sha})
- **Grid/routing**: grid `{t['grid_um']} µm`, coords `[-{t['coord_limit_um']}, {t['coord_limit_um']}] µm`, pitch `{rt['track_pitch_um']} µm`; {routing_desc}.
- **Guards/domains**: PFET `shared_guard` nwell ext `{gr['pfet_nwell_ext_um']} µm`; separate PFET wells `>={gr['nwell_space_um']} µm`; bare n/p gap `~{gr['conservative_bare_domain_gap_um']} µm` (`difftap>={gr['difftap_space_um']} µm`, implant `>={gr['implant_space_um']} µm`); bare poly res `margin={gr['res_bare_guard_margin_um']} µm`.
- **Gates**: DRC=0, unique LVS, unmerged W/L/nf/m, constraints, area `<={alw['area_ratio_limit']}x`, `rho>={alw['rho_min']}`, aspect `<={alw['aspect_max']}`.

## 4. T1-Level Examples (M8)
```python
# Ex A: shared row + relative .bbox; Ex B: m>1 copies via footprint+floorplan
def build(c):
    r0 = c.row(['D0', 'D1'], 0, 0, guard=False, anchor='ll')
    r1 = c.place('D2', c.snap(r0.bbox[2] + 0.8), 0, guard=False, anchor='ll')
    c.shared_guard('nfet', 'VSS', [r0, r1], margin={gr['default_margin_um']})
```
```python
def build(c):
    fps = [c.footprint('A[0]', guard=False), c.footprint('A[1]', guard=False)]
    pts = c.floorplan(fps, columns=2, gap=0.8)
    r0 = c.place('A[0]', pts[0][0], pts[0][1], guard=False)
    r1 = c.place('A[1]', pts[1][0], pts[1][1], guard=False)
    c.shared_guard('nfet', 'VSS', [r0, r1], margin={gr['default_margin_um']})
```
```python
# Ex C: pin_access + align_block, power_ring, diff_pair, shield_net
def build(c):
    r0 = c.row(['I0', 'I1'], 0, 0, guard=False, anchor='ll')
    acc = c.pin_access('I0', 'G0')
    if acc['status'] == 'blocked':
        print(acc['summary'])
    gn = c.shared_guard('nfet', 'VSS', [r0], margin={gr['default_margin_um']})
    px, py = c.align_block([gn], side='top', gap=2.6)
    r1 = c.row(['L0', 'L1'], px, py, guard=False, anchor='ll')
    c.shared_guard('pfet', 'VDD', [r1], margin={gr['default_margin_um']})
    c.power_ring('VDD', 'VSS', width=1.2, margin=0.9, via_size=1.0)
    c.diff_pair('INP', 'INN')
    c.shield_net('BIAS', shield='VSS')
```

## 5. Sandbox Rules
Only `import math` and `from layout_api_v2 import Port`. No classes, `try`/`except`, `with`, generators, `format`/`format_map`, `getattr`, files, network, or harness-only calls (`route_all`, `finish`, `pin`, `label_ports`, `save`, `validate_complete`; in L1 also `route`, `wire`, `via`). Limits: CPU 45 s, wall 60 s, RAM 3 GiB.
"""
    return doc


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tsumiki.backends.sky130_backend import Sky130Backend

    be = Sky130Backend()
    out = Path(__file__).resolve().parents[1] / "docs/API_DOC.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    text = generate_api_doc(be)
    out.write_text(text, encoding="utf-8")
    words = len(text.split())
    try:
        qtok = count_qwen3_tokens(text)
        print(f"Wrote {out}: {len(text)} bytes, {words} words, {qtok} Qwen3 tokens (target <= 2500)")
    except FileNotFoundError:
        print(f"Wrote {out}: {len(text)} bytes, {words} words (Qwen3 tokenizer unavailable)")
