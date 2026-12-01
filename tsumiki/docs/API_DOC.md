# TSUMIKI Layout API v1.0 (1.0.0 / PDK: sky130A)

Write Python `def build(c): ...`. Units: µm, grid `0.005 µm` (off-grid raises `OffGridError`; use `c.snap(v)`). Place all task devices before routing; the harness validates completeness, routes (L1), labels pins, and saves GDS. Grader reads **only the written GDS** (same-name labels never connect).

## 1. Typed Task Binding
Read device IDs, `w`/`l`/`nf`/`m`, and terminal nets from the **task prompt** (no in-sandbox task queries). Model, `w`/`l`/`nf`/`m`, and connectivity are auto-bound; **never** pass `w`/`l`/`nf`/`type`/`model`/`nets`/`gates`/`diffs`/`body` (`TaskSpecOverrideError`/`WrongConnectionError`) or legacy API24 `c.pcell`/`c.cap`/`c.res`/`c.row('nfet', ...)` (`LegacyAPIError`). Place every device — and each copy `'A[0]'..'A[m-1]'` when `m>1` — **exactly once** without active/poly/MIM overlap (`DeviceOverlapError`).
You own all layout decisions: row grouping/interdigitation/CC/dummies, coordinates, `rotation` (`0/90/180/270`), `mirror`, `flip`/`start_net`, guards, contact opts, power rails, pins, and (L2) routing.

## 2. Primitives
- **`c.place(device_id, x=0, y=0, *, guard=True, rotation=0, mirror=False, flip=False, start_net=None, anchor='origin', **opts)`**
  Places one device (`mim, nfet, pfet, res`). Returns handle (`PlacedRow` for FET, `PlacedDevice` for passive) with `.bbox=(x0,y0,x1,y1)`, `.terminal(name)`, `.body` (plus `.gate(i)`, `.diff(i)`, `.device_terminals(id)` on rows). Do not subscript handles/Ports (`.bbox` may be indexed). `anchor` in `'origin'|'ll'|'center'`. `flip=True` reverses S/D or swaps `P`/`N`; `start_net` fixes `SD0`. `guard`/`mirror`/`flip` must be `bool`. FET opts: `bulk, grw, gate_con_pos, sd_con_col, inter_sd_l, con_bet_fin, interdig, patt`. Res opts: `gr, grw` (`guard=False` sets `gr=0` under shared guard).
- **`c.row(devices, x=0, y=0, *, guard=True, rotation=0, mirror=False, flip=False, start_net=None, anchor='origin', **opts)`**
  Shared-diffusion row of compatible FETs (same kind/model/`w`/`l`/body). Pass distinct IDs once (`['M1','M2']`) or repeat each `nf` times (`['M1','M2','M2','M1']`). Multiplier copies (`'A[0]'`,`'A[1]'`) cannot share a row (`ImpossibleSharingError`).
- **Placement & multi-block helpers**:
  - `c.footprint(device_id, *, guard=True, rotation=0, mirror=False, **opts)` / `c.row_footprint(devices, ...)` -> `(x0,y0,x1,y1)`
  - `c.floorplan(items, columns=3, gap=0.7)` -> origin shifts `[(dx,dy), ...]`
  - `c.align_block(ref_items, *, side='right', gap=1.2, align='min', target_bbox=None)` -> snapped `(x,y)` aligned to `c.bounds(ref_items)` (`side` in `'right'|'left'|'top'|'bottom'`; pass `target_bbox` for `'left'`/`'bottom'` with `anchor='ll'`).
  - `c.bounds(items)` -> union bbox; `c.placement_bounds()` -> all-layer bbox; `c.get(device_id)`; `c.snap(v)`.
- **Guards, pins, power, diff-pair & shielding**:
  - `c.shared_guard(kind, body, bounds, margin=0.5, grw=0.6)`: `kind` in `('nfet','pfet')`; never mix distinct PFET bulk nets.
  - `c.external_pin(net, x, y, layer=3)`: `0.6x0.4 µm` M3/M4 pad (edge tol `0.3 µm`).
  - `c.floorplan_rail(net, x0, y0, x1, y1, width=1.0, layer=4)`: M3/M4 rail (`0.3..20.0 µm`).
  - `c.net_rule(net, *, width=0.6, via_size=None)`: M3/M4 width (`0.3..3.0 µm`) & multi-cut via size (`0.38..2.0 µm`; `0.8/1.0`=4-cut, `1.2`=6-cut, `1.5`=9-cut). Use `sd_con_col=2..4` on wide FETs.
  - `c.power_bus(net, side='top', *, width=1.2, offset=0.9, layer=None, via_size=1.0)`: bold full-span edge bus (`'top'|'bottom'|'left'|'right'`, default M3 top/bottom, M4 left/right) + wide `net_rule` & multi-cut vias.
  - `c.power_ring(vdd='VDD', vss='VSS', *, width=1.2, margin=0.9, via_size=1.0, sides=2)`: bold top `VDD` + bottom `VSS` M3 rails (`sides=2`, or 4-sided interleaved `sides=4`) + wide drops & multi-cut vias.
  - `c.diff_pair(net_p, net_n, *, axis=None, spacing=None)`: priority symmetric matched-track M3/M4 routing around `axis` (auto-fallback if congested).
  - `c.shield_net(net, shield='VSS', *, gap=None, width=0.3)`: flanks long M3/M4 trunks of sensitive `net` with DRC-clean `shield` wires stitched to `shield` (zero floating islands).
- **Diagnostics & L2**:
  - `c.pin_access(device_id, terminal=None)` -> `{status ('ok'|'blocked'|'li_only'), summary, legal_via12, legal_access_m3, legal_via34, blockers}`. Print `acc['summary']` on failure. Router failures raise `RoutingError`.
  - L2 only: `c.route(net, ports=None, waypoints=None, margin=2.8)` (`margin` in `0.7..5.6 µm`).

## 3. Active PDK Rules (sky130A, tech_sha=0ffdd26a7fe09025)
- **Grid/routing**: grid `0.005 µm`, coords `[-1000.0, 1000.0] µm`, pitch `0.7 µm`; M3 (met3, horizontal, w>=0.3um, s>=0.3um); M4 (met4, vertical, w>=0.3um, s>=0.3um).
- **Guards/domains**: PFET `shared_guard` nwell ext `0.18 µm`; separate PFET wells `>=1.27 µm`; bare n/p gap `~2.6 µm` (`difftap>=0.27 µm`, implant `>=0.38 µm`); bare poly res `margin=0.5 µm`.
- **Gates**: DRC=0, unique LVS, unmerged W/L/nf/m, constraints, area `<=1.5x`, `rho>=0.1`, aspect `<=4.0`.

## 4. T1-Level Examples (M8)
```python
# Ex A: shared row + relative .bbox; Ex B: m>1 copies via footprint+floorplan
def build(c):
    r0 = c.row(['D0', 'D1'], 0, 0, guard=False, anchor='ll')
    r1 = c.place('D2', c.snap(r0.bbox[2] + 0.8), 0, guard=False, anchor='ll')
    c.shared_guard('nfet', 'VSS', [r0, r1], margin=0.5)
```
```python
def build(c):
    fps = [c.footprint('A[0]', guard=False), c.footprint('A[1]', guard=False)]
    pts = c.floorplan(fps, columns=2, gap=0.8)
    r0 = c.place('A[0]', pts[0][0], pts[0][1], guard=False)
    r1 = c.place('A[1]', pts[1][0], pts[1][1], guard=False)
    c.shared_guard('nfet', 'VSS', [r0, r1], margin=0.5)
```
```python
# Ex C: pin_access + align_block, power_ring, diff_pair, shield_net
def build(c):
    r0 = c.row(['I0', 'I1'], 0, 0, guard=False, anchor='ll')
    acc = c.pin_access('I0', 'G0')
    if acc['status'] == 'blocked':
        print(acc['summary'])
    gn = c.shared_guard('nfet', 'VSS', [r0], margin=0.5)
    px, py = c.align_block([gn], side='top', gap=2.6)
    r1 = c.row(['L0', 'L1'], px, py, guard=False, anchor='ll')
    c.shared_guard('pfet', 'VDD', [r1], margin=0.5)
    c.power_ring('VDD', 'VSS', width=1.2, margin=0.9, via_size=1.0)
    c.diff_pair('INP', 'INN')
    c.shield_net('BIAS', shield='VSS')
```

## 5. Sandbox Rules
Only `import math` and `from layout_api_v2 import Port`. No classes, `try`/`except`, `with`, generators, `format`/`format_map`, `getattr`, files, network, or harness-only calls (`route_all`, `finish`, `pin`, `label_ports`, `save`, `validate_complete`; in L1 also `route`, `wire`, `via`). Limits: CPU 45 s, wall 60 s, RAM 3 GiB.
