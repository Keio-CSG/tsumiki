"""Textbook-grade analog schematic placement & orthogonal Manhattan router.

Includes hand-crafted Razavi/Virtuoso-style layouts for all 8 RC-PEX circuits:
- 5T Differential OTA
- 2-Stage Miller OTA
- Folded Cascode OTA
- Cascode Current Mirror
- LDO Pass Regulator
- 3-Stage Current-Starved Ring VCO
- StrongARM Dynamic Comparator
- 3-bit R-2R DAC
Falls back to topology-aware automatic placement for Custom SPICE circuits.
"""
from __future__ import annotations

import collections
import math
from typing import Any

_VDD_KEYS = ("VDD", "VPWR", "AVDD", "DVDD", "VCC")
_VSS_KEYS = ("VSS", "GND", "VGND", "AVSS", "DVSS", "VEE")


def is_vdd(net: str) -> bool:
    u = (net or "").upper()
    return any(u == k or u.startswith(k + "_") for k in _VDD_KEYS)


def is_vss(net: str) -> bool:
    u = (net or "").upper()
    return any(u == k or u.startswith(k + "_") for k in _VSS_KEYS)


def is_power_net(net: str) -> bool:
    return is_vdd(net) or is_vss(net)


# Curated Razavi / Virtuoso textbook schematics:
# devices: name -> (sx, sy, mirror_x, optional_vertical_passive)
# ports: name -> (sx, sy, side)
CURATED_SCHEMATICS: dict[str, dict[str, Any]] = {
    "pex_v23_ota_5t_diff": {
        "width": 780,
        "height": 540,
        "top_rail_y": 48,
        "bot_rail_y": 492,
        "devices": {
            "XM_ld_p": (310, 145, False, False),
            "XM_ld_n": (510, 145, True, False),
            "XM_in_p": (310, 275, False, False),
            "XM_in_n": (510, 275, True, False),
            "XM_b0":   (150, 405, False, False),
            "XM_tail": (410, 405, False, False),
        },
        "ports": {
            "VDD":   (410, 48, "top"),
            "VSS":   (410, 492, "bottom"),
            "IBIAS": (56, 360, "left"),
            "INP":   (56, 275, "left"),
            "INN":   (724, 275, "right"),
            "OUT":   (724, 200, "right"),
        },
    },
    "pex_v23_ota_2stage_miller": {
        "width": 980,
        "height": 560,
        "top_rail_y": 48,
        "bot_rail_y": 512,
        "devices": {
            "XM_ld_p": (300, 145, False, False),
            "XM_ld_n": (470, 145, True, False),
            "XM_in_n": (300, 285, False, False),
            "XM_in_p": (470, 285, True, False),
            "XM_b0":   (145, 420, False, False),
            "XM_tail": (385, 420, False, False),
            "XR_z":    (610, 220, False, False),
            "XC_m":    (730, 220, False, False),
            "XM_s2_p": (845, 145, False, False),
            "XM_s2_n": (845, 420, False, False),
        },
        "ports": {
            "VDD":   (490, 48, "top"),
            "VSS":   (490, 512, "bottom"),
            "IBIAS": (54, 380, "left"),
            "INN":   (54, 285, "left"),
            "INP":   (54, 230, "left"),
            "OUT":   (930, 285, "right"),
        },
    },
    "pex_v23_folded_cascode": {
        "width": 980,
        "height": 640,
        "top_rail_y": 46,
        "bot_rail_y": 594,
        "devices": {
            # Left input diff pair + tail
            "XM_in_p": (175, 345, False, False),
            "XM_in_n": (335, 345, True, False),
            "XM_tail": (255, 495, False, False),
            # Right folded cascode twin legs (left=MIR leg, right=OUT leg)
            "XM_ps_p": (545, 130, False, False),
            "XM_ps_n": (765, 130, True, False),
            "XM_pc_p": (545, 255, False, False),
            "XM_pc_n": (765, 255, True, False),
            "XM_nc_p": (545, 385, False, False),
            "XM_nc_n": (765, 385, True, False),
            "XM_ns_p": (545, 510, False, False),
            "XM_ns_n": (765, 510, True, False),
        },
        "ports": {
            "VDD":   (510, 46, "top"),
            "VSS":   (510, 594, "bottom"),
            "VBP":   (54, 130, "left"),
            "VCASP": (54, 255, "left"),
            "INP":   (54, 330, "left"),
            "INN":   (54, 375, "left"),
            "VCASN": (54, 430, "left"),
            "VBN":   (54, 495, "left"),
            "OUT":   (924, 320, "right"),
        },
    },
    "pex_v23_cascode_mirror": {
        "width": 840,
        "height": 540,
        "top_rail_y": 48,
        "bot_rail_y": 492,
        "devices": {
            "XM_pb_d":  (165, 145, False, False),
            "XM_pb_m":  (320, 145, True, False),
            "XM_nb_c":  (320, 395, False, False),
            "XM_c_in":  (500, 260, False, False),
            "XM_m_in":  (500, 395, False, False),
            "XM_c_out": (675, 260, True, False),
            "XM_m_out": (675, 395, True, False),
        },
        "ports": {
            "VDD":     (420, 48, "top"),
            "VSS":     (420, 492, "bottom"),
            "IBIAS_C": (56, 200, "left"),
            "IIN":     (500, 145, "top"),
            "IOUT":    (782, 200, "right"),
        },
    },
    "pex_v23_ldo_pass_reg": {
        "width": 1020,
        "height": 580,
        "top_rail_y": 48,
        "bot_rail_y": 532,
        "devices": {
            "XM_ld_1":   (275, 145, False, False),
            "XM_ld_2":   (445, 145, True, False),
            "XM_in_fb":  (275, 290, False, False),
            "XM_in_ref": (445, 290, True, False),
            "XM_b0":     (135, 435, False, False),
            "XM_tail":   (360, 435, False, False),
            "XR_z":      (585, 225, False, False),
            "XC_m":      (705, 225, False, False),
            "XM_pass":   (835, 145, False, False),
            "XR_fb1":    (851, 310, False, True),
            "XR_fb2":    (851, 440, False, True),
        },
        "ports": {
            "VDD":   (510, 48, "top"),
            "VSS":   (510, 532, "bottom"),
            "IBIAS": (54, 435, "left"),
            "VREF":  (54, 290, "left"),
            "VOUT":  (966, 225, "right"),
        },
    },
    "pex_v23_ring_vco_3stg": {
        "width": 1020,
        "height": 640,
        "top_rail_y": 46,
        "bot_rail_y": 594,
        "devices": {
            # Col 0: Bias
            "XM_bp":   (150, 150, False, False),
            "XM_bn":   (150, 495, False, False),
            # Col 1: Stage 1
            "XM_p1":   (330, 130, False, False),
            "XM_ip1":  (330, 255, False, False),
            "XM_in1":  (330, 385, False, False),
            "XM_n1":   (330, 510, False, False),
            # Col 2: Stage 2
            "XM_p2":   (515, 130, False, False),
            "XM_ip2":  (515, 255, False, False),
            "XM_in2":  (515, 385, False, False),
            "XM_n2":   (515, 510, False, False),
            # Col 3: Stage 3
            "XM_p3":   (700, 130, False, False),
            "XM_ip3":  (700, 255, False, False),
            "XM_in3":  (700, 385, False, False),
            "XM_n3":   (700, 510, False, False),
            # Col 4: Output buffer
            "XM_bp_o": (875, 255, False, False),
            "XM_bn_o": (875, 385, False, False),
        },
        "ports": {
            "VDD":   (510, 46, "top"),
            "VSS":   (510, 594, "bottom"),
            "VCTRL": (54, 495, "left"),
            "VOUT":  (966, 320, "right"),
        },
    },
    "pex_v23_dyn_comparator": {
        "width": 940,
        "height": 620,
        "top_rail_y": 46,
        "bot_rail_y": 574,
        "devices": {
            # Precharge PMOS flanking top
            "XM_pr_3": (150, 145, False, False),
            "XM_pr_1": (290, 145, False, False),
            "XM_lp_p": (415, 145, False, False),
            "XM_lp_n": (545, 145, True, False),
            "XM_pr_2": (670, 145, True, False),
            "XM_pr_4": (810, 145, True, False),
            # Cross-coupled NMOS latch
            "XM_ln_p": (415, 275, False, False),
            "XM_ln_n": (545, 275, True, False),
            # Input diff pair
            "XM_in_p": (415, 395, False, False),
            "XM_in_n": (545, 395, True, False),
            # Clocked tail switch
            "XM_tail": (480, 500, False, False),
        },
        "ports": {
            "VDD":  (480, 46, "top"),
            "VSS":  (480, 574, "bottom"),
            "CLK":  (54, 500, "left"),
            "INP":  (54, 395, "left"),
            "INN":  (886, 395, "right"),
            "OUTN": (54, 215, "left"),
            "OUTP": (886, 215, "right"),
        },
    },
    "pex_v23_r2r_dac_3b": {
        "width": 1080,
        "height": 620,
        "top_rail_y": 46,
        "bot_rail_y": 574,
        "devices": {
            # Bit 0 buffer (pre-inv + driver)
            "XM_i0p": (145, 130, False, False),
            "XM_i0n": (145, 245, False, False),
            "XM_d0p": (285, 130, False, False),
            "XM_d0n": (285, 245, False, False),
            # Bit 1 buffer
            "XM_i1p": (460, 130, False, False),
            "XM_i1n": (460, 245, False, False),
            "XM_d1p": (600, 130, False, False),
            "XM_d1n": (600, 245, False, False),
            # Bit 2 buffer
            "XM_i2p": (775, 130, False, False),
            "XM_i2n": (775, 245, False, False),
            "XM_d2p": (915, 130, False, False),
            "XM_d2n": (915, 245, False, False),
            # Textbook R-2R Ladder along bottom!
            "XR_t":   (190, 495, False, True),
            "XR_2r0": (300, 395, False, True),
            "XR_r01": (455, 455, False, False),
            "XR_2r1": (615, 395, False, True),
            "XR_r12": (770, 455, False, False),
            "XR_2r2": (930, 395, False, True),
        },
        "ports": {
            "VDD":  (540, 46, "top"),
            "VSS":  (540, 574, "bottom"),
            "B0":   (52, 185, "left"),
            "B1":   (52, 235, "left"),
            "B2":   (52, 285, "left"),
            "VOUT": (1026, 455, "right"),
        },
    },
}


def _assign_pin_coords(node: dict[str, Any]) -> None:
    sx, sy = node["sx"], node["sy"]
    mx = -1 if node.get("mirror_x") else 1
    vertical = bool(node.get("vertical_passive", False))
    if node["kind"] in ("nfet", "pfet"):
        top_pin = "S" if node["kind"] == "pfet" else "D"
        bot_pin = "D" if node["kind"] == "pfet" else "S"
        node["pin_coords"] = {
            top_pin: [sx + 16 * mx, sy - 36],
            bot_pin: [sx + 16 * mx, sy + 36],
            "G": [sx - 36 * mx, sy],
            "B": [sx + 34 * mx, sy],
        }
    elif node["kind"] == "mim":
        if vertical:
            node["pin_coords"] = {"P": [sx, sy - 34], "N": [sx, sy + 34]}
        else:
            node["pin_coords"] = {"P": [sx - 34, sy], "N": [sx + 34, sy]}
    else:
        if vertical:
            node["pin_coords"] = {"P": [sx, sy - 34], "N": [sx, sy + 34], "B": [sx + 24, sy]}
        else:
            node["pin_coords"] = {"P": [sx - 34, sy], "N": [sx + 34, sy], "B": [sx, sy + 26]}


def build_analog_schematic(task: dict[str, Any]) -> dict[str, Any]:
    """Build a textbook-quality schematic (curated for the 8 RC-PEX circuits, auto for custom SPICE)."""
    devices = list(task.get("devices", []))
    ports = list(task.get("ports", []))
    port_set = set(ports)
    task_id = task.get("id", "task")

    nets_map: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
    dev_nodes: list[dict[str, Any]] = []

    for idx, d in enumerate(devices):
        kind = d.get("kind", "nfet")
        name = d["name"]
        m = int(d.get("m", 1))
        nf = int(d.get("nf", 1))
        w = float(d.get("w", 1.0))
        l = float(d.get("l", 0.15))
        nets = list(d.get("nets", []))

        term_names = ["D", "G", "S", "B"] if kind in ("nfet", "pfet") else (["P", "N"] if kind == "mim" else ["P", "N", "B"])
        term_map = {t: nets[i] for i, t in enumerate(term_names) if i < len(nets)}
        for t, net in term_map.items():
            nets_map[net].append({"device": name, "terminal": t})

        unit_ids = [name] if m == 1 else [f"{name}[{k}]" for k in range(m)]
        dev_nodes.append({
            "id": name,
            "unit_ids": unit_ids,
            "kind": kind,
            "model": d.get("model", ""),
            "w": w,
            "l": l,
            "nf": nf,
            "m": m,
            "w_finger": round(w / max(1, nf), 4) if kind in ("nfet", "pfet") else w,
            "terminals": term_map,
            "is_diode": kind in ("nfet", "pfet") and term_map.get("D") == term_map.get("G"),
            "mirror_x": False,
            "vertical_passive": False,
            "idx": idx,
        })

    by_id = {d["id"]: d for d in dev_nodes}
    curated = CURATED_SCHEMATICS.get(task_id)

    port_nodes: list[dict[str, Any]] = []
    if curated and all(d["id"] in curated["devices"] for d in dev_nodes):
        canvas_w = curated["width"]
        canvas_h = curated["height"]
        top_rail_y = curated["top_rail_y"]
        bot_rail_y = curated["bot_rail_y"]
        for d in dev_nodes:
            sx, sy, mx, vp = curated["devices"][d["id"]]
            d["sx"] = float(sx)
            d["sy"] = float(sy)
            d["mirror_x"] = bool(mx)
            d["vertical_passive"] = bool(vp)
            _assign_pin_coords(d)
        for p in ports:
            if p in curated["ports"]:
                px, py, side = curated["ports"][p]
            else:
                px, py, side = (54, canvas_h / 2, "left")
            port_nodes.append({
                "name": p,
                "sx": float(px),
                "sy": float(py),
                "side": side,
                "is_power": is_power_net(p),
                "rail": "vdd" if is_vdd(p) else ("vss" if is_vss(p) else None),
            })
        row_ys = sorted({d["sy"] for d in dev_nodes})
        channel_ys = [top_rail_y + 34] + [round(0.5 * (row_ys[i] + row_ys[i + 1]), 1) for i in range(len(row_ys) - 1)] + [bot_rail_y - 34]
    else:
        # Automatic topology-aware fallback for Custom SPICE circuits
        tiers: dict[int, list[dict[str, Any]]] = {0: [], 1: [], 2: [], 3: []}
        source_groups: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
        for d in dev_nodes:
            if d["kind"] in ("nfet", "pfet"):
                s_net = d["terminals"].get("S", "")
                if s_net and not is_power_net(s_net):
                    source_groups[(d["kind"], s_net)].append(d)
        diff_ids, tail_nets = set(), set()
        for (_, s_net), grp in source_groups.items():
            if len(grp) == 2 and grp[0]["terminals"].get("G") != grp[1]["terminals"].get("G"):
                diff_ids.update([grp[0]["id"], grp[1]["id"]])
                tail_nets.add(s_net)
                grp[1]["mirror_x"] = True
        for d in dev_nodes:
            k, t = d["kind"], d["terminals"]
            if k == "pfet":
                tiers[0 if (is_vdd(t.get("S", "")) or is_vdd(t.get("D", ""))) else 1].append(d)
            elif k in ("mim", "res"):
                tiers[1].append(d)
            elif d["id"] in diff_ids:
                tiers[2].append(d)
            elif t.get("D", "") in tail_nets or (tail_nets and is_vss(t.get("S", ""))):
                tiers[3].append(d)
            else:
                tiers[2].append(d)

        active_rows: list[list[dict[str, Any]]] = []
        for ti in (0, 1, 2, 3):
            grp = tiers[ti]
            if not grp:
                continue
            rows_n = math.ceil(len(grp) / 5)
            per = math.ceil(len(grp) / rows_n)
            for i in range(0, len(grp), per):
                active_rows.append(grp[i : i + per])

        col_gap, row_gap = 160, 128
        max_cols = max((len(r) for r in active_rows), default=1)
        canvas_w = max(720, 240 + max_cols * col_gap)
        top_rail_y, first_row_y = 48, 126
        canvas_h = max(520, first_row_y + max(0, len(active_rows) - 1) * row_gap + 120)
        bot_rail_y = canvas_h - 46
        for r_idx, grp in enumerate(active_rows):
            y = first_row_y + r_idx * row_gap
            start_x = canvas_w / 2.0 - ((len(grp) - 1) * col_gap) / 2.0
            for i, node in enumerate(grp):
                node["sx"] = round(start_x + i * col_gap, 1)
                node["sy"] = float(y)
                _assign_pin_coords(node)

        top_p = [p for p in ports if is_vdd(p)]
        bot_p = [p for p in ports if is_vss(p)]
        sig_p = [p for p in ports if not is_power_net(p)]
        left_p = [p for p in sig_p if any(k in p.upper() for k in ("IN", "CLK", "BIAS", "REF", "B0", "B1", "B2", "VCTRL"))]
        right_p = [p for p in sig_p if p not in left_p]
        for i, p in enumerate(top_p):
            port_nodes.append({"name": p, "sx": round(canvas_w * (i + 1) / (len(top_p) + 1), 1), "sy": float(top_rail_y), "side": "top", "is_power": True, "rail": "vdd"})
        for i, p in enumerate(bot_p):
            port_nodes.append({"name": p, "sx": round(canvas_w * (i + 1) / (len(bot_p) + 1), 1), "sy": float(bot_rail_y), "side": "bottom", "is_power": True, "rail": "vss"})
        for i, p in enumerate(left_p):
            port_nodes.append({"name": p, "sx": 54.0, "sy": round(120 + (i + 0.5) * ((bot_rail_y - 160) / max(1, len(left_p))), 1), "side": "left", "is_power": False, "rail": None})
        for i, p in enumerate(right_p):
            port_nodes.append({"name": p, "sx": float(canvas_w - 54), "sy": round(120 + (i + 0.5) * ((bot_rail_y - 160) / max(1, len(right_p))), 1), "side": "right", "is_power": False, "rail": None})
        channel_ys = [first_row_y - 54] + [first_row_y + r * row_gap + 64 for r in range(len(active_rows))]

    port_coord_map = {p["name"]: [p["sx"], p["sy"]] for p in port_nodes}

    # Build clean orthogonal Manhattan segments
    nets_list: list[dict[str, Any]] = []
    sig_net_idx = 0
    for net_name, conns in sorted(nets_map.items()):
        pts: list[dict[str, Any]] = []
        if net_name in port_coord_map:
            pts.append({"kind": "port", "label": net_name, "x": port_coord_map[net_name][0], "y": port_coord_map[net_name][1]})
        for c in conns:
            dn = by_id[c["device"]]
            px, py = dn["pin_coords"][c["terminal"]]
            pts.append({"kind": "pin", "device": c["device"], "terminal": c["terminal"], "x": px, "y": py})

        segments: list[list[float]] = []
        junctions: list[list[float]] = []

        if is_vdd(net_name):
            rail_y = top_rail_y
            non_bulk = [p for p in pts if p.get("terminal") != "B"]
            if len(non_bulk) >= 2:
                xs = [p["x"] for p in non_bulk]
                segments.append([min(xs), rail_y, max(xs), rail_y])
                for p in non_bulk:
                    if abs(p["y"] - rail_y) > 1:
                        segments.append([p["x"], p["y"], p["x"], rail_y])
                        junctions.append([p["x"], rail_y])
        elif is_vss(net_name):
            rail_y = bot_rail_y
            non_bulk = [p for p in pts if p.get("terminal") != "B"]
            if len(non_bulk) >= 2:
                xs = [p["x"] for p in non_bulk]
                segments.append([min(xs), rail_y, max(xs), rail_y])
                for p in non_bulk:
                    if abs(p["y"] - rail_y) > 1:
                        segments.append([p["x"], p["y"], p["x"], rail_y])
                        junctions.append([p["x"], rail_y])
        elif len(pts) == 2 and abs(pts[0]["x"] - pts[1]["x"]) < 8:
            # Direct crisp vertical D-S stack connection!
            mid_x = round(0.5 * (pts[0]["x"] + pts[1]["x"]), 1)
            segments.append([pts[0]["x"], pts[0]["y"], mid_x, pts[0]["y"]])
            segments.append([mid_x, pts[0]["y"], mid_x, pts[1]["y"]])
            segments.append([mid_x, pts[1]["y"], pts[1]["x"], pts[1]["y"]])
        elif len(pts) == 2 and abs(pts[0]["y"] - pts[1]["y"]) < 8:
            # Direct crisp horizontal connection!
            mid_y = round(0.5 * (pts[0]["y"] + pts[1]["y"]), 1)
            segments.append([pts[0]["x"], pts[0]["y"], pts[0]["x"], mid_y])
            segments.append([pts[0]["x"], mid_y, pts[1]["x"], mid_y])
            segments.append([pts[1]["x"], mid_y, pts[1]["x"], pts[1]["y"]])
        elif len(pts) >= 2:
            avg_y = sum(p["y"] for p in pts) / len(pts)
            base_ch = min(channel_ys, key=lambda cy: abs(cy - avg_y))
            track_off = ((sig_net_idx % 5) - 2) * 6
            trunk_y = round(base_ch + track_off, 1)
            sig_net_idx += 1

            xs = [p["x"] for p in pts]
            min_x, max_x = min(xs), max(xs)
            if abs(max_x - min_x) > 1:
                segments.append([min_x, trunk_y, max_x, trunk_y])
            for p in pts:
                if abs(p["y"] - trunk_y) > 1:
                    segments.append([p["x"], p["y"], p["x"], trunk_y])
                if len(pts) >= 3 and min_x < p["x"] < max_x:
                    junctions.append([p["x"], trunk_y])

        nets_list.append({
            "name": net_name,
            "is_port": net_name in port_set,
            "is_power": is_power_net(net_name),
            "is_vdd": is_vdd(net_name),
            "is_vss": is_vss(net_name),
            "connections": conns,
            "points": pts,
            "segments": segments,
            "junctions": junctions,
        })

    return {
        "task_id": task_id,
        "subckt": task.get("subckt", "TOP"),
        "curated": bool(curated),
        "width": canvas_w,
        "height": canvas_h,
        "top_rail_y": top_rail_y,
        "bot_rail_y": bot_rail_y,
        "ports": port_nodes,
        "devices": dev_nodes,
        "nets": nets_list,
        "constraints": task.get("constraints", {}),
    }
