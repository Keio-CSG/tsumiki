"""Pin-access queries and exact geometric blocking diagnostics for API v2.

All coordinates and obstacle reports are computed strictly from the candidate's
own placed/routed KLayout geometry and active PDK backend rules. No task
answers, references, or grader internals are ever read (M1/M3).
"""
from __future__ import annotations

import math
from typing import Any

import klayout.db as k

from .errors import RoutingError


def _r6(v: float) -> float:
    return round(float(v), 6)


def _box_um(box: k.Box, dbu: float) -> list[float]:
    return [_r6(box.left * dbu), _r6(box.bottom * dbu), _r6(box.right * dbu), _r6(box.top * dbu)]


def _region_clearance_nm(shape: k.Region, obstacle: k.Region, search_nm: int) -> tuple[bool, int | None, k.Box | None]:
    """Measure exact Euclidean clearance in dbu (nm) between shape and obstacle.

    Returns (overlaps, distance_nm, closest_obstacle_bbox).
    """
    if shape.is_empty() or obstacle.is_empty():
        return False, None, None
    sb = shape.bbox().enlarged(search_nm + 10)
    if not sb.overlaps(obstacle.bbox()):
        return False, None, None
    local_obs = obstacle & k.Region(sb)
    if local_obs.is_empty():
        return False, None, None
    inter = shape & local_obs
    if not inter.is_empty():
        return True, 0, local_obs.bbox()
    eps = local_obs.separation_check(shape, search_nm, False, k.Region.Euclidian)
    if eps.is_empty():
        return False, None, None
    best_dist: int | None = None
    best_box: k.Box | None = None
    for ep in eps.each():
        d = int(ep.distance())
        if best_dist is None or d < best_dist:
            best_dist = d
            best_box = ep.first.bbox()
    return False, best_dist, best_box or local_obs.bbox()


def find_blockers(
    shape: k.Region,
    net: str,
    layer: int,
    required_um: float,
    owner_regions: dict[tuple[str, int, str], k.Region],
    *,
    stage: str,
    dbu: float = 0.001,
    search_extra_um: float = 0.5,
    max_items: int = 6,
) -> list[dict[str, Any]]:
    """Find foreign geometries violating (or narrowly clearing) required_um around shape."""
    req_nm = int(round(required_um / dbu))
    search_nm = int(round((required_um + search_extra_um) / dbu))
    hits: list[tuple[int, dict[str, Any]]] = []
    for (owner_net, lev, owner_tag), reg in owner_regions.items():
        if lev != layer or owner_net == net:
            continue
        overlaps, dist_nm, bbox = _region_clearance_nm(shape, reg, search_nm)
        if dist_nm is None or bbox is None:
            continue
        if not overlaps and dist_nm >= req_nm:
            continue
        measured_um = 0.0 if overlaps else _r6(dist_nm * dbu)
        missing_um = _r6(max(0.0, required_um - measured_um))
        hits.append(
            (
                0 if overlaps else dist_nm,
                {
                    "stage": stage,
                    "layer": f"M{layer}",
                    "blocking_net": owner_net,
                    "blocking_owner": owner_tag,
                    "blocking_bbox_um": _box_um(bbox, dbu),
                    "overlap": overlaps,
                    "measured_clearance_um": measured_um,
                    "required_clearance_um": _r6(required_um),
                    "missing_clearance_um": missing_um,
                },
            )
        )
    hits.sort(key=lambda item: (item[0], item[1]["blocking_net"], item[1]["blocking_owner"]))
    return [item[1] for item in hits[:max_items]]


def find_nearest_foreign(
    shape: k.Region,
    net: str,
    layers: list[int],
    required_um: float,
    owner_regions: dict[tuple[str, int, str], k.Region],
    *,
    stage: str,
    dbu: float = 0.001,
    search_um: float = 2.0,
    max_items: int = 6,
) -> list[dict[str, Any]]:
    """Find closest foreign geometries around a trapped frontier (even if >= required_um)."""
    search_nm = int(round(search_um / dbu))
    hits: list[tuple[int, dict[str, Any]]] = []
    for (owner_net, lev, owner_tag), reg in owner_regions.items():
        if lev not in layers or owner_net == net:
            continue
        overlaps, dist_nm, bbox = _region_clearance_nm(shape, reg, search_nm)
        if dist_nm is None or bbox is None:
            continue
        measured_um = 0.0 if overlaps else _r6(dist_nm * dbu)
        missing_um = _r6(max(0.0, required_um - measured_um))
        hits.append(
            (
                0 if overlaps else dist_nm,
                {
                    "stage": stage,
                    "layer": f"M{lev}",
                    "blocking_net": owner_net,
                    "blocking_owner": owner_tag,
                    "blocking_bbox_um": _box_um(bbox, dbu),
                    "overlap": overlaps,
                    "measured_clearance_um": measured_um,
                    "required_clearance_um": _r6(required_um),
                    "missing_clearance_um": missing_um,
                },
            )
        )
    hits.sort(key=lambda item: (item[0], item[1]["blocking_net"], item[1]["blocking_owner"]))
    return [item[1] for item in hits[:max_items]]


def _via_regions(
    backend: Any,
    lo: int,
    hi: int,
    x_um: float,
    y_um: float,
    rotation: int = 0,
) -> dict[int, k.Region]:
    dbu = backend.dbu_um
    scale = round(1.0 / dbu)
    src, cell = backend.make_pcell("vias_gen", backend.via_pcell_params(lo, hi))
    b = cell.bbox().transformed(k.Trans(rotation // 90, False, 0, 0))
    tx = round(x_um * scale - (b.left + b.right) / 2)
    ty = round(y_um * scale - (b.bottom + b.top) / 2)
    tr = k.Trans(rotation // 90, False, tx, ty)
    return {
        lev: k.Region(cell.begin_shapes_rec(src.layer(*backend.metal_gds_layer(lev)))).transformed(tr)
        for lev in (lo, hi)
        if lev >= 1
    }


def _summarize_pin_access(result: dict[str, Any]) -> str:
    """Compact one-line human/LLM-readable summary for pin_access results (F6)."""
    dev = result.get("device") or "pin"
    term = result.get("terminal") or "?"
    net = result.get("net") or "?"
    lay = result.get("native_layer", 0)
    status = result.get("status", "unknown")
    ax, ay = result.get("anchor_um", [0.0, 0.0])
    if status == "ok":
        return (
            f"{dev}.{term} (net={net!r}, M{lay}@({ax},{ay})): OK "
            f"(via12={len(result.get('legal_via12', []))}, m3={len(result.get('legal_access_m3', []))}, "
            f"via34={len(result.get('legal_via34', []))})"
        )
    if status == "li_only":
        return f"{dev}.{term} (net={net!r}, LI@({ax},{ay})): LI_ONLY (no native M1; use guard=False + c.shared_guard)"
    blks = result.get("blockers") or []
    if blks:
        b0 = blks[0]
        return (
            f"{dev}.{term} (net={net!r}, M{lay}@({ax},{ay})): BLOCKED by "
            f"{b0['layer']} net={b0['blocking_net']!r} ({b0['blocking_owner']}) "
            f"bbox={b0['blocking_bbox_um']} missing={b0['missing_clearance_um']}um"
        )
    return f"{dev}.{term} (net={net!r}, M{lay}@({ax},{ay})): BLOCKED (no legal local access)"


def _foreign_union(registry: dict[tuple[str, int], k.Region], net: str, lev: int) -> k.Region:
    out = k.Region()
    for (owner, layer), reg in registry.items():
        if layer == lev and owner != net:
            out += reg
    return out


def _is_clear(shape: k.Region, foreign: k.Region, dist_nm: int) -> bool:
    if foreign.is_empty():
        return True
    return (shape & foreign).is_empty() and foreign.separation_check(shape, dist_nm, False, k.Region.Euclidian).is_empty()


def inspect_pin_access(
    layout: Any,
    port: Any,
    *,
    device_id: str | None = None,
    terminal: str | None = None,
) -> dict[str, Any]:
    """Read-only query listing legal via / access positions and exact blockers for a pin."""
    backend = layout._backend
    tech = backend.tech
    dbu = backend.dbu_um
    lm = tech["lower_metal"]
    rt = tech["routing"]
    lm_space_um = float(lm["min_space_um"])
    lm_space_nm = int(round(lm_space_um / dbu))
    m3_space_um = float(rt["3"]["min_space_um"])
    m3_space_nm = int(round(m3_space_um / dbu))
    land_w, land_h = float(lm["m3_landing_um"][0]), float(lm["m3_landing_um"][1])
    bw = float(lm["m2_bridge_half_width_um"])
    esc_dists = [float(d) for d in lm["local_escape_distances_um"]]

    owner_lower = layout._lower_metal_owners
    owner_upper = layout._upper_metal_owners

    result: dict[str, Any] = {
        "device": device_id or getattr(port, "device", None),
        "terminal": terminal or getattr(port, "terminal", None),
        "net": port.net,
        "native_layer": int(port.layer),
        "anchor_um": [_r6(port.x), _r6(port.y)],
        "pin_boxes_um": [[_r6(v) for v in box] for box in port.boxes],
        "status": "ok",
        "legal_via12": [],
        "legal_access_m3": [],
        "legal_via34": [],
        "blockers": [],
    }

    if port.layer == 0:
        result["status"] = "li_only"
        result["note"] = (
            "Terminal is on LI (layer 0) without native M1. For guarded devices/resistors, "
            "place with guard=False under a c.shared_guard(...) so the body connects via M1."
        )
        result["summary"] = _summarize_pin_access(result)
        return result

    if port.layer == 1:
        f1 = _foreign_union(layout._lower_metal, port.net, 1)
        f2 = _foreign_union(layout._lower_metal, port.net, 2)
        f3 = _foreign_union(layout._fixed, port.net, 3) + _foreign_union(layout._reserved, port.net, 3)

        # 1) Check M1->M2 via legality at anchor (and on-pin interior sample points if anchor blocked)
        anchor_via12_ok = []
        blockers: list[dict[str, Any]] = []
        for rot in (0, 90):
            regs = _via_regions(backend, 1, 2, port.x, port.y, rot)
            if _is_clear(regs[1], f1, lm_space_nm) and _is_clear(regs[2], f2, lm_space_nm):
                anchor_via12_ok.append({"x": _r6(port.x), "y": _r6(port.y), "rotation": rot, "at_anchor": True})
            else:
                for lev in (1, 2):
                    blockers.extend(
                        find_blockers(
                            regs[lev],
                            port.net,
                            lev,
                            lm_space_um,
                            owner_lower,
                            stage=f"via12_rot{rot}",
                            dbu=dbu,
                        )
                    )
        # Also sample legal interior points on the terminal's M1 boxes (helpful for placement planning)
        extra_pts: list[tuple[float, float]] = []
        for bx0, by0, bx1, by1 in port.boxes:
            cx, cy = layout.snap((bx0 + bx1) / 2.0), layout.snap((by0 + by1) / 2.0)
            for px, py in [
                (cx, cy),
                (layout.snap(bx0 + 0.16), cy),
                (layout.snap(bx1 - 0.16), cy),
                (cx, layout.snap(by0 + 0.16)),
                (cx, layout.snap(by1 - 0.16)),
            ]:
                if bx0 <= px <= bx1 and by0 <= py <= by1 and (px, py) != (port.x, port.y):
                    extra_pts.append((px, py))
        seen_xy = {(port.x, port.y)}
        for px, py in extra_pts:
            if (px, py) in seen_xy:
                continue
            seen_xy.add((px, py))
            for rot in (0, 90):
                regs = _via_regions(backend, 1, 2, px, py, rot)
                if _is_clear(regs[1], f1, lm_space_nm) and _is_clear(regs[2], f2, lm_space_nm):
                    anchor_via12_ok.append({"x": _r6(px), "y": _r6(py), "rotation": rot, "at_anchor": False})
                    break
        result["legal_via12"] = anchor_via12_ok

        # 2) Check M2->M3 bounded local access candidates from anchor
        cand_positions = [layout._escapes.get(id(port), (port.x, port.y)), (port.x, port.y)]
        for dist in esc_dists:
            cand_positions.extend(
                [(port.x - dist, port.y), (port.x + dist, port.y), (port.x, port.y - dist), (port.x, port.y + dist)]
            )
        seen_cands: set[tuple[float, float]] = set()
        legal_m3: list[dict[str, Any]] = []
        m3_blockers: list[dict[str, Any]] = []
        for cx, cy in cand_positions:
            cx, cy = layout.snap(cx), layout.snap(cy)
            if (cx, cy) in seen_cands:
                continue
            seen_cands.add((cx, cy))
            path = k.Region(
                k.Box(
                    round((min(cx, port.x) - bw) * 1000),
                    round((min(cy, port.y) - bw) * 1000),
                    round((max(cx, port.x) + bw) * 1000),
                    round((max(cy, port.y) + bw) * 1000),
                )
            )
            via23 = _via_regions(backend, 2, 3, cx, cy, 0)
            m2 = path + via23[2]
            m3_land = k.Region(
                k.Box(
                    round((cx - land_w / 2) * 1000),
                    round((cy - land_h / 2) * 1000),
                    round((cx + land_w / 2) * 1000),
                    round((cy + land_h / 2) * 1000),
                )
            ) + via23[3]
            ok2 = _is_clear(m2, f2, lm_space_nm)
            ok3 = _is_clear(m3_land, f3, m3_space_nm)
            if ok2 and ok3:
                legal_m3.append(
                    {
                        "x": _r6(cx),
                        "y": _r6(cy),
                        "layer": 3,
                        "escape_distance_um": _r6(abs(cx - port.x) + abs(cy - port.y)),
                    }
                )
            elif (cx, cy) in ((port.x, port.y), layout._escapes.get(id(port), (port.x, port.y))):
                if not ok2:
                    m3_blockers.extend(
                        find_blockers(m2, port.net, 2, lm_space_um, owner_lower, stage="via23_m2", dbu=dbu)
                    )
                if not ok3:
                    m3_blockers.extend(
                        find_blockers(m3_land, port.net, 3, m3_space_um, owner_upper, stage="via23_m3", dbu=dbu)
                    )
        result["legal_access_m3"] = legal_m3

        has_anchor_via12 = any(v["at_anchor"] for v in anchor_via12_ok)
        if not has_anchor_via12 or not legal_m3:
            result["status"] = "blocked"
            # Deduplicate blockers cleanly
            dedup = []
            seen_b = set()
            for b in blockers + m3_blockers:
                key = (b["stage"], b["layer"], b["blocking_net"], b["blocking_owner"], tuple(b["blocking_bbox_um"]))
                if key not in seen_b:
                    seen_b.add(key)
                    dedup.append(b)
            result["blockers"] = dedup[:8]
        result["summary"] = _summarize_pin_access(result)
        return result

    # Native M3 / M4 (e.g. MIM capacitor plates or external pins)
    f3 = _foreign_union(layout._fixed, port.net, 3) + _foreign_union(layout._reserved, port.net, 3)
    f4 = _foreign_union(layout._fixed, port.net, 4) + _foreign_union(layout._reserved, port.net, 4)
    blockers = []
    if id(port) in layout._cap_access and port.layer == 3:
        b = layout._cap_access[id(port)]
        esc = float(tech["mim_rules"]["bottom_plate_escape_um"])
        cands = [
            ("west", b.left * dbu - esc, port.y),
            ("east", b.right * dbu + esc, port.y),
            ("south", port.x, b.bottom * dbu - esc),
            ("north", port.x, b.top * dbu + esc),
        ]
        for side, cx, cy in cands:
            cx, cy = layout.snap(cx), layout.snap(cy)
            seg = k.Region(
                k.Box(
                    round((min(cx, port.x) - 0.15) * 1000),
                    round((min(cy, port.y) - 0.15) * 1000),
                    round((max(cx, port.x) + 0.15) * 1000),
                    round((max(cy, port.y) + 0.15) * 1000),
                )
            )
            land = k.Region(
                k.Box(
                    round((cx - land_w / 2) * 1000),
                    round((cy - land_h / 2) * 1000),
                    round((cx + land_w / 2) * 1000),
                    round((cy + land_h / 2) * 1000),
                )
            )
            ok = _is_clear(seg, f3, m3_space_nm) and _is_clear(land, f3, m3_space_nm) and _is_clear(land, f4, m3_space_nm)
            if ok:
                result["legal_access_m3"].append(
                    {"x": _r6(cx), "y": _r6(cy), "layer": 3, "direction": side, "escape_distance_um": _r6(abs(cx - port.x) + abs(cy - port.y))}
                )
            else:
                for lev, shp in ((3, seg), (3, land), (4, land)):
                    blockers.extend(
                        find_blockers(shp, port.net, lev, m3_space_um, owner_upper, stage=f"mim_escape_{side}", dbu=dbu)
                    )
        if not result["legal_access_m3"]:
            result["status"] = "blocked"
            result["blockers"] = blockers[:8]
        result["summary"] = _summarize_pin_access(result)
        return result

    # General M3/M4 terminal: test via34 landing at anchor
    land = k.Region(
        k.Box(
            round((port.x - land_w / 2) * 1000),
            round((port.y - land_h / 2) * 1000),
            round((port.x + land_w / 2) * 1000),
            round((port.y + land_h / 2) * 1000),
        )
    )
    ok3 = _is_clear(land, f3, m3_space_nm)
    ok4 = _is_clear(land, f4, m3_space_nm)
    if ok3 and ok4:
        result["legal_via34"].append({"x": _r6(port.x), "y": _r6(port.y), "layer": int(port.layer)})
        result["legal_access_m3"].append({"x": _r6(port.x), "y": _r6(port.y), "layer": int(port.layer), "escape_distance_um": 0.0})
    else:
        result["status"] = "blocked"
        if not ok3:
            blockers.extend(find_blockers(land, port.net, 3, m3_space_um, owner_upper, stage="via34_m3", dbu=dbu))
        if not ok4:
            blockers.extend(find_blockers(land, port.net, 4, m3_space_um, owner_upper, stage="via34_m4", dbu=dbu))
        result["blockers"] = blockers[:8]
    result["summary"] = _summarize_pin_access(result)
    return result


def _pin_summary(p: Any) -> dict[str, Any]:
    return {
        "device": getattr(p, "device", None),
        "terminal": getattr(p, "terminal", None),
        "net": p.net,
        "layer": int(p.layer),
        "point_um": [_r6(p.x), _r6(p.y)],
    }


def _fmt_pin(p: Any) -> str:
    dev = getattr(p, "device", None)
    term = getattr(p, "terminal", None)
    tag = f"{dev}.{term}" if dev and term else (dev or "pin")
    return f"{tag}@({_r6(p.x)},{_r6(p.y)},M{p.layer})"


def _fmt_blockers(blockers: list[dict[str, Any]], max_show: int = 3) -> str:
    if not blockers:
        return "none detected within local search window"
    parts = []
    for b in blockers[:max_show]:
        bb = b["blocking_bbox_um"]
        parts.append(
            f"{b['layer']} net={b['blocking_net']!r} ({b['blocking_owner']}) "
            f"bbox=[{bb[0]},{bb[1]},{bb[2]},{bb[3]}] "
            f"gap={b['measured_clearance_um']}um < req={b['required_clearance_um']}um "
            f"(missing {b['missing_clearance_um']}um)"
        )
    return "; ".join(parts)


def make_access_error(
    reason: str,
    *,
    net: str,
    pins: list[Any],
    blockers: list[dict[str, Any]],
    stage: str,
    layout_bbox_um: list[float],
    hint: str | None = None,
) -> RoutingError:
    pin_str = ", ".join(_fmt_pin(p) for p in pins[:6])
    blk_str = _fmt_blockers(blockers)
    if hint is None:
        if blockers:
            top = blockers[0]
            need = max(top["missing_clearance_um"], 0.05)
            hint = (
                f"Increase separation from blocking {top['layer']} geometry on net {top['blocking_net']!r} "
                f"({top['blocking_owner']}) by at least +{need} um, adjust gate_con_pos/inter_sd_l/rotation, "
                f"or inspect c.pin_access(...) before routing."
            )
        else:
            hint = "Increase spacing between neighboring devices/guards or inspect c.pin_access(...)."
    msg = f"{reason} for net {net!r} | pins=[{pin_str}] | blockers=[{blk_str}]"
    return RoutingError(
        msg,
        details={
            "stage": stage,
            "reason": reason,
            "net": net,
            "pins": [_pin_summary(p) for p in pins],
            "blockers": blockers,
            "layout_bbox_um": layout_bbox_um,
        },
        hint=hint,
    )


def make_route_error(
    reason: str,
    *,
    net: str,
    source_pin: Any,
    target_pins: list[Any],
    all_net_pins: list[Any],
    frontier_bbox_um: list[float] | None,
    blockers: list[dict[str, Any]],
    stage: str,
    layout_bbox_um: list[float],
    extra: dict[str, Any] | None = None,
) -> RoutingError:
    src_s = _fmt_pin(source_pin)
    tgt_s = ", ".join(_fmt_pin(p) for p in target_pins[:4])
    blk_str = _fmt_blockers(blockers)
    f_str = f" | trapped_frontier={frontier_bbox_um}" if frontier_bbox_um else ""
    msg = (
        f"{reason} for net {net!r} | from={src_s} -> targets=[{tgt_s}]"
        f"{f_str} | blockers=[{blk_str}]"
    )
    if blockers:
        top = blockers[0]
        need = top["missing_clearance_um"] if top["missing_clearance_um"] > 0 else 0.35
        hint = (
            f"Open a M3/M4 routing channel around {src_s} away from blocking {top['layer']} net "
            f"{top['blocking_net']!r} ({top['blocking_owner']}, bbox={top['blocking_bbox_um']}) "
            f"with at least +{need} um clearance (or increase device/row gap)."
        )
    else:
        hint = (
            f"Increase spacing around {src_s}, check frozen external_pin boundaries, "
            "or adjust placement/routing margin."
        )
    details = {
        "stage": stage,
        "reason": reason,
        "net": net,
        "source_pin": _pin_summary(source_pin),
        "target_pins": [_pin_summary(p) for p in target_pins],
        "pins": [_pin_summary(p) for p in all_net_pins],
        "frontier_bbox_um": frontier_bbox_um,
        "blockers": blockers,
        "layout_bbox_um": layout_bbox_um,
    }
    if extra:
        details.update(extra)
    return RoutingError(msg, details=details, hint=hint)
