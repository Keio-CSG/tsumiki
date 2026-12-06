"""Principled schematic-level subcircuit partitioner for Hard-16 (EXPERT_C_LONG_16).

Partitions a flat analog/mixed-signal SKY130 task into 3-6 realistic `.subckt`-style
leaf subcircuits (typically 8-24 devices each) while strictly guaranteeing:
  1. 100% device coverage, 0 duplicates, exact SPICE line preservation.
  2. 0 split `symmetric_pairs` or `matching_groups` (selector-verified against full flat netlist).
  3. Minimal inter-block signal net cut via constraint-atomic graph partitioning + FM refinement.
  4. Automatic external port computation:
       leaf_ports = (nets shared with other blocks) U (top ports touched by leaf) U (supply nets touched)
"""
from __future__ import annotations

import collections
import copy
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

POWER_NETS = {"VDD", "VSS", "GND", "VPWR", "VGND", "VCC"}


def match_device_selector(devices: list[dict[str, Any]], selector: dict[str, Any]) -> list[int]:
    """Exact device-level analogue of `v2/grader/gds.py` `selected(selector)`."""
    if "any_of" in selector:
        seen: list[int] = []
        for child in selector["any_of"]:
            for idx in match_device_selector(devices, child):
                if idx not in seen:
                    seen.append(idx)
        return seen

    out: list[int] = []
    for idx, d in enumerate(devices):
        kind = d["kind"]
        if selector.get("kind") and kind != selector["kind"]:
            continue
        if "w_um" in selector:
            dw = float(d.get("w", 0.0))
            if kind == "res":
                model = d.get("model", "")
                if model.endswith("0p69"):
                    dw = 0.69
                elif model.endswith("0p35"):
                    dw = 0.35
            if abs(dw - float(selector["w_um"])) > 5e-4:
                continue
        if "l_um" in selector:
            if abs(float(d.get("l", 0.0)) - float(selector["l_um"])) > 5e-4:
                continue
        nets = list(d["nets"])
        # For FETs, gds.py checks roots=[diff0, gate, diff1] (D, G, S)
        # For MIM, roots=[P, N]; for res, roots=[P, N, B]
        term_nets = nets[:3] if kind in ("nfet", "pfet") else nets
        if selector.get("terminals") and sorted(selector["terminals"]) != sorted(term_nets):
            continue
        if selector.get("net") and selector["net"] not in term_nets:
            continue
        if selector.get("gate"):
            if kind not in ("nfet", "pfet") or nets[1] != selector["gate"]:
                continue
        if selector.get("drain"):
            if kind not in ("nfet", "pfet") or selector["drain"] not in (nets[0], nets[2]):
                continue
        out.append(idx)
    return out


def parse_spice_lines(netlist: str) -> dict[str, str]:
    """Map device instance name (without leading X/M if needed) -> exact SPICE line."""
    merged: list[str] = []
    for raw in netlist.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("+") and merged:
            merged[-1] += " " + s[1:].strip()
        else:
            merged.append(s)

    by_inst: dict[str, str] = {}
    for line in merged:
        low = line.lower()
        if low.startswith(".subckt") or low.startswith(".ends") or low.startswith("*"):
            continue
        tok = line.split()[0]
        by_inst[tok] = line
    return by_inst


def spice_line_for_device(dev_name: str, by_inst: dict[str, str]) -> str:
    for cand in (f"X{dev_name}", f"M{dev_name}", dev_name):
        if cand in by_inst:
            return by_inst[cand]
    raise KeyError(f"SPICE line not found for device {dev_name!r} (have {len(by_inst)} lines)")


def _dev_prefix(name: str) -> str:
    """Semantic prefix for gentle tie-breaking (e.g., A11->A1, O23->O2, BG4->BG, RBG1->BG)."""
    m = re.match(r"^([A-Za-z]+)(\d*)", name)
    if not m:
        return name
    alpha, digits = m.group(1), m.group(2)
    # Strip leading R/C passive prefix when followed by a 2+ char block tag (e.g. RBG->BG, RUV->UV, RL1->L1)
    if len(alpha) >= 2 and alpha[0] in ("R", "C") and alpha[1:].isalpha():
        core = alpha[1:]
        if len(core) == 1 and len(digits) >= 1:
            return core + digits[0]
        return core
    if len(alpha) == 1 and len(digits) >= 2:
        return alpha + digits[0]
    return alpha


def partition_task(
    task: dict[str, Any],
    *,
    min_devs: int = 8,
    max_devs: int = 22,
    target_devs: int = 17,
) -> dict[str, Any]:
    """Partition a flat task into balanced, constraint-preserving leaf subcircuits."""
    devices = task["devices"]
    n_devs = len(devices)
    top_ports = list(task["ports"])
    top_port_set = set(top_ports)
    constraints = task.get("constraints", {})

    # Step 1: Build atomic constraint super-nodes using DSU
    parent = list(range(n_devs))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    sym_matches: list[list[int]] = []
    for pair in constraints.get("symmetric_pairs", []):
        ia = match_device_selector(devices, pair["a"])
        ib = match_device_selector(devices, pair["b"])
        grp = sorted(set(ia + ib))
        if not grp:
            raise ValueError(f"{task['id']}: symmetric_pair matched 0 devices: {pair}")
        sym_matches.append(grp)
        for x in grp[1:]:
            union(grp[0], x)

    match_matches: list[list[int]] = []
    for mg in constraints.get("matching_groups", []):
        grp_set: set[int] = set()
        for sel in mg["members"]:
            grp_set.update(match_device_selector(devices, sel))
        grp = sorted(grp_set)
        if not grp:
            raise ValueError(f"{task['id']}: matching_group matched 0 devices: {mg}")
        match_matches.append(grp)
        for x in grp[1:]:
            union(grp[0], x)

    # Group devices into atomic units
    unit_map: dict[int, list[int]] = collections.defaultdict(list)
    for i in range(n_devs):
        unit_map[find(i)].append(i)
    units: list[list[int]] = [sorted(v) for _, v in sorted(unit_map.items())]
    n_units = len(units)
    unit_size = [len(u) for u in units]

    # Signal nets per unit (excluding power nets)
    unit_nets: list[set[str]] = []
    net_to_units: dict[str, set[int]] = collections.defaultdict(set)
    for uid, u in enumerate(units):
        snets: set[str] = set()
        for di in u:
            d = devices[di]
            # Exclude bulk terminal for FET/res (always VDD/VSS)
            tnets = d["nets"][:3] if d["kind"] in ("nfet", "pfet") else d["nets"][:2]
            for net in tnets:
                if net.upper() not in POWER_NETS:
                    snets.add(net)
        unit_nets.append(snets)
        for net in snets:
            net_to_units[net].add(uid)

    # Build weighted adjacency between units
    adj: list[dict[int, float]] = [collections.defaultdict(float) for _ in range(n_units)]
    for net, uids in net_to_units.items():
        deg = len(uids)
        if deg < 2:
            continue
        # Hyperedge clique weight: strongly favor keeping low-degree internal nets uncut
        if deg <= 3:
            w = 4.0 / (deg - 1)
        elif deg <= 6:
            w = 1.5 / (deg - 1)
        else:
            w = 0.25 / (deg - 1)
        ulist = sorted(uids)
        for i in range(len(ulist)):
            for j in range(i + 1, len(ulist)):
                u1, u2 = ulist[i], ulist[j]
                adj[u1][u2] += w
                adj[u2][u1] += w

    # Gentle semantic-prefix affinity for devices in the same functional block
    unit_prefixes = [collections.Counter(_dev_prefix(devices[di]["name"]) for di in u).most_common(1)[0][0] for u in units]
    pref_groups: dict[str, list[int]] = collections.defaultdict(list)
    for uid, p in enumerate(unit_prefixes):
        pref_groups[p].append(uid)
    for p, uids in pref_groups.items():
        if 2 <= len(uids) <= 24:
            bonus = 0.15 / max(1, len(uids) - 1)
            for i in range(len(uids)):
                for j in range(i + 1, len(uids)):
                    u1, u2 = uids[i], uids[j]
                    if u2 in adj[u1]:  # only reinforce connected units
                        adj[u1][u2] += bonus
                        adj[u2][u1] += bonus

    # Target number of blocks K
    k_blocks = max(3, min(7, int(round(n_devs / target_devs))))
    while k_blocks * max_devs < n_devs:
        k_blocks += 1

    # Step 2: Agglomerative seed clustering on strong local nets (deg <= 5), then balanced k-way split/merge
    # Start from connected components using nets with deg <= 4
    def local_components(unit_indices: list[int], max_deg: int) -> list[list[int]]:
        uset = set(unit_indices)
        vis: set[int] = set()
        comps: list[list[int]] = []
        for u in unit_indices:
            if u in vis:
                continue
            q = collections.deque([u])
            vis.add(u)
            comp = []
            while q:
                cur = q.popleft()
                comp.append(cur)
                for net in unit_nets[cur]:
                    nbrs = [v for v in net_to_units[net] if v in uset]
                    if len(nbrs) <= max_deg:
                        for v in nbrs:
                            if v not in vis:
                                vis.add(v)
                                q.append(v)
            comps.append(comp)
        return comps

    def bipartition(unit_indices: list[int], max_part_size: int) -> tuple[list[int], list[int]]:
        """Weighted greedy region-growing + Kernighan-Lin 2-way refinement minimizing cut nets."""
        total_sz = sum(unit_size[u] for u in unit_indices)
        target_a = total_sz // 2
        # Pick farthest pair by BFS distance in unit_indices
        uset = set(unit_indices)

        def bfs_farthest(start: int) -> int:
            dist = {start: 0}
            q = collections.deque([start])
            far = start
            while q:
                cur = q.popleft()
                far = cur
                for nb in sorted(adj[cur], key=lambda x: -adj[cur][x]):
                    if nb in uset and nb not in dist:
                        dist[nb] = dist[cur] + 1
                        q.append(nb)
            # If disconnected, pick any unvisited
            for u in unit_indices:
                if u not in dist:
                    return u
            return far

        seed_a = bfs_farthest(unit_indices[0])
        seed_b = bfs_farthest(seed_a)
        if seed_b == seed_a:
            seed_b = unit_indices[-1]

        part_a: set[int] = {seed_a}
        part_b: set[int] = {seed_b}
        sz_a = unit_size[seed_a]
        sz_b = unit_size[seed_b]
        rem = [u for u in unit_indices if u not in part_a and u not in part_b]

        while rem:
            # Grow whichever side is smaller, choosing unit with strongest pull to that side
            grow_a = sz_a <= sz_b
            target_set = part_a if grow_a else part_b
            other_set = part_b if grow_a else part_a
            best_u = max(
                rem,
                key=lambda u: (
                    sum(adj[u].get(v, 0.0) for v in target_set) - 0.5 * sum(adj[u].get(v, 0.0) for v in other_set),
                    -unit_size[u],
                ),
            )
            rem.remove(best_u)
            if grow_a:
                part_a.add(best_u)
                sz_a += unit_size[best_u]
            else:
                part_b.add(best_u)
                sz_b += unit_size[best_u]

        # Local FM refinement on exact cut net count
        def cut_cost(pa: set[int], pb: set[int]) -> tuple[int, float]:
            nets_a = set().union(*(unit_nets[u] for u in pa)) if pa else set()
            nets_b = set().union(*(unit_nets[u] for u in pb)) if pb else set()
            cut_n = len(nets_a & nets_b)
            w_cut = sum(adj[u].get(v, 0.0) for u in pa for v in pb)
            return (cut_n, round(w_cut, 4))

        lo_sz = max(min_devs, total_sz - max_part_size)
        hi_sz = min(max_part_size, total_sz - min_devs)
        if lo_sz > hi_sz:
            lo_sz, hi_sz = max(1, total_sz // 3), total_sz - max(1, total_sz // 3)

        for _ in range(25):
            improved = False
            base = cut_cost(part_a, part_b)
            for u in list(unit_indices):
                if u in part_a:
                    if sz_a - unit_size[u] < lo_sz or sz_b + unit_size[u] > hi_sz:
                        continue
                    part_a.remove(u)
                    part_b.add(u)
                    c = cut_cost(part_a, part_b)
                    if c < base:
                        base = c
                        sz_a -= unit_size[u]
                        sz_b += unit_size[u]
                        improved = True
                    else:
                        part_b.remove(u)
                        part_a.add(u)
                else:
                    if sz_b - unit_size[u] < lo_sz or sz_a + unit_size[u] > hi_sz:
                        continue
                    part_b.remove(u)
                    part_a.add(u)
                    c = cut_cost(part_a, part_b)
                    if c < base:
                        base = c
                        sz_b -= unit_size[u]
                        sz_a += unit_size[u]
                        improved = True
                    else:
                        part_a.remove(u)
                        part_b.add(u)
            if not improved:
                break

        return sorted(part_a), sorted(part_b)

    # Start from local components (deg <= 4); split oversized, merge undersized
    blocks: list[list[int]] = local_components(list(range(n_units)), max_deg=4)

    # Split any block > max_devs
    changed = True
    while changed:
        changed = False
        new_blocks: list[list[int]] = []
        for blk in blocks:
            bsz = sum(unit_size[u] for u in blk)
            if bsz > max_devs and len(blk) >= 2:
                # First try splitting by tighter local components (deg <= 2)
                sub = local_components(blk, max_deg=2)
                if len(sub) > 1 and max(sum(unit_size[u] for u in s) for s in sub) < bsz:
                    new_blocks.extend(sub)
                else:
                    a, b = bipartition(blk, max_devs)
                    new_blocks.extend([a, b])
                changed = True
            else:
                new_blocks.append(blk)
        blocks = new_blocks

    # Merge smallest blocks into best connected neighbor until no block < min_devs (or <= k_blocks)
    def block_size(blk: list[int]) -> int:
        return sum(unit_size[u] for u in blk)

    def block_nets(blk: list[int]) -> set[str]:
        return set().union(*(unit_nets[u] for u in blk)) if blk else set()

    while len(blocks) > 1:
        blocks.sort(key=block_size)
        smallest = blocks[0]
        ssz = block_size(smallest)
        # Merge if too small OR if we have more blocks than target k_blocks and a clean merge exists
        need_merge = ssz < min_devs or len(blocks) > k_blocks
        if not need_merge:
            break
        # Find best partner j > 0 that fits within max_devs (or soft cap max_devs+2 if ssz < min_devs)
        cap = max_devs if len(blocks) > k_blocks and ssz >= min_devs else max_devs + 2
        snets = block_nets(smallest)
        best_j = None
        best_score = (-1, -1.0, -9999)
        for j in range(1, len(blocks)):
            jsz = block_size(blocks[j])
            if ssz + jsz > cap:
                continue
            jnets = block_nets(blocks[j])
            shared_nets = len(snets & jnets)
            edge_w = sum(adj[u].get(v, 0.0) for u in smallest for v in blocks[j])
            score = (shared_nets, round(edge_w, 4), -(ssz + jsz))
            if score > best_score:
                best_score = score
                best_j = j
        if best_j is None:
            # If we can't merge smallest without exceeding cap, check if ANY pair can merge when len > k_blocks
            if ssz >= min_devs:
                break
            # Force merge smallest into smallest partner
            best_j = 1
        blocks[best_j] = sorted(blocks[best_j] + smallest)
        blocks.pop(0)

    # Step 3: Multi-way FM refinement minimizing total inter-block signal nets and inter-block pins
    unit_to_blk = {}
    for bi, blk in enumerate(blocks):
        for u in blk:
            unit_to_blk[u] = bi

    def total_cut_objective(blks: list[list[int]]) -> tuple[int, int]:
        net_blks: dict[str, int] = collections.Counter()
        for blk in blks:
            for net in block_nets(blk):
                net_blks[net] += 1
        cut_nets = sum(1 for c in net_blks.values() if c >= 2)
        extra_pins = sum(c - 1 for c in net_blks.values() if c >= 2)
        return (cut_nets, extra_pins)

    for _ in range(20):
        improved = False
        cur_obj = total_cut_objective(blocks)
        for u in range(n_units):
            src = unit_to_blk[u]
            src_sz = block_size(blocks[src])
            if src_sz - unit_size[u] < min_devs:
                continue
            # Only consider destination blocks that share at least one net with u
            cand_dsts = {unit_to_blk[v] for net in unit_nets[u] for v in net_to_units[net]} - {src}
            best_dst = None
            best_obj = cur_obj
            for dst in sorted(cand_dsts):
                if block_size(blocks[dst]) + unit_size[u] > max_devs:
                    continue
                blocks[src].remove(u)
                blocks[dst].append(u)
                obj = total_cut_objective(blocks)
                if obj < best_obj:
                    best_obj = obj
                    best_dst = dst
                blocks[dst].remove(u)
                blocks[src].append(u)
            if best_dst is not None:
                blocks[src].remove(u)
                blocks[best_dst].append(u)
                blocks[best_dst].sort()
                unit_to_blk[u] = best_dst
                cur_obj = best_obj
                improved = True
        if not improved:
            break

    # Deterministic ordering of blocks by minimum original device index
    blocks = [sorted(blk) for blk in blocks]
    blocks.sort(key=lambda blk: min(units[u][0] for u in blk))

    # Step 4: Build leaf subcircuit task specs + exact SPICE netlists
    by_inst = parse_spice_lines(task["netlist"])
    blk_dev_indices: list[list[int]] = []
    dev_to_blk: dict[int, int] = {}
    for bi, blk in enumerate(blocks):
        dis = sorted(di for u in blk for di in units[u])
        blk_dev_indices.append(dis)
        for di in dis:
            dev_to_blk[di] = bi

    # Sanity check 1: 100% device coverage, 0 duplicates
    assert len(dev_to_blk) == n_devs and set(dev_to_blk.keys()) == set(range(n_devs)), "Device coverage mismatch!"

    # Compute net -> set of blocks touching it
    net_blocks: dict[str, set[int]] = collections.defaultdict(set)
    blk_all_nets: list[set[str]] = []
    for bi, dis in enumerate(blk_dev_indices):
        bset: set[str] = set()
        for di in dis:
            for net in devices[di]["nets"]:
                bset.add(net)
                net_blocks[net].add(bi)
        blk_all_nets.append(bset)

    inter_block_nets = sorted(net for net, bs in net_blocks.items() if len(bs) >= 2)
    inter_block_signal_nets = [n for n in inter_block_nets if n.upper() not in POWER_NETS]

    # Compute exact canonical A_eff_um2 per leaf (for tight leaf area bounds so full chip clears rho >= 0.10)
    from verifier.density import canonical_effective_area

    subcircuits: list[dict[str, Any]] = []
    total_spice_lines = 0
    for bi, dis in enumerate(blk_dev_indices):
        leaf_devs = [copy.deepcopy(devices[di]) for di in dis]
        # Leaf external ports: (top ports touched) U (inter-block nets touched) U (power nets touched)
        touched = blk_all_nets[bi]
        p_sig = sorted(
            n for n in touched
            if n.upper() not in POWER_NETS and (n in top_port_set or len(net_blocks[n]) >= 2)
        )
        p_pwr = [n for n in ("VDD", "VSS", "GND", "VPWR", "VGND", "VCC") if n in touched]
        for n in sorted(touched):
            if n.upper() in POWER_NETS and n not in p_pwr:
                p_pwr.append(n)
        leaf_ports = p_sig + p_pwr

        # Build exact SPICE subckt
        spice_lines = [spice_line_for_device(d["name"], by_inst) for d in leaf_devs]
        total_spice_lines += len(spice_lines)
        leaf_netlist = "\n".join([f".subckt TOP {' '.join(leaf_ports)}"] + spice_lines + [".ends TOP"]) + "\n"

        # Filter constraints belonging to this leaf and verify 0 splits
        leaf_sym = []
        for idx, pair in enumerate(constraints.get("symmetric_pairs", [])):
            owners = {dev_to_blk[di] for di in sym_matches[idx]}
            assert len(owners) == 1, f"{task['id']}: symmetric_pair {idx} split across blocks {owners}!"
            if bi in owners:
                # Verify selector on leaf_devs matches exact same device names!
                orig_names = sorted(devices[di]["name"] for di in sym_matches[idx])
                la = match_device_selector(leaf_devs, pair["a"])
                lb = match_device_selector(leaf_devs, pair["b"])
                leaf_names = sorted(leaf_devs[k]["name"] for k in set(la + lb))
                assert orig_names == leaf_names, f"{task['id']}: sym selector drift {orig_names} != {leaf_names}"
                leaf_sym.append(copy.deepcopy(pair))

        leaf_mg = []
        for idx, mg in enumerate(constraints.get("matching_groups", [])):
            owners = {dev_to_blk[di] for di in match_matches[idx]}
            assert len(owners) == 1, f"{task['id']}: matching_group {idx} split across blocks {owners}!"
            if bi in owners:
                orig_names = sorted(devices[di]["name"] for di in match_matches[idx])
                lset: set[int] = set()
                for sel in mg["members"]:
                    lset.update(match_device_selector(leaf_devs, sel))
                leaf_names = sorted(leaf_devs[k]["name"] for k in lset)
                assert orig_names == leaf_names, f"{task['id']}: mg selector drift {orig_names} != {leaf_names}"
                leaf_mg.append(copy.deepcopy(mg))

        leaf_cons = {
            "guard_rings": bool(constraints.get("guard_rings", True)),
            "symmetric_pairs": leaf_sym,
            "matching_groups": leaf_mg,
            "dummies": [],
            "net_classes": {},
            "differential_nets": [],
            "coupling_pairs": [],
            "max_aspect_ratio": float(constraints.get("max_aspect_ratio", 4.0)),
        }

        leaf_id = f"{task['id']}__sub{bi:02d}"
        leaf_task = {
            "id": leaf_id,
            "tier": "T3",
            "family": f"{task['family']}__sub{bi:02d}",
            "variant": bi,
            "seed": task.get("seed", 0),
            "generator_version": "v012_hier_subckt.1",
            "subckt": "TOP",
            "ports": leaf_ports,
            "devices": leaf_devs,
            "netlist": leaf_netlist,
            "constraints": leaf_cons,
            "area_bound_um2": 10000.0,  # placeholder until A_eff computed
            "area_ratio_limit": 1.5,
            "description": f"Leaf subcircuit {bi} of {task['id']} ({len(leaf_devs)} devices, {len(leaf_ports)} ports).",
        }
        aeff_leaf = float(canonical_effective_area(leaf_task)["A_eff_um2"])
        # Target compact leaf packing so assembled full chip clears rho >= 0.10:
        # bound = 9.0 * A_eff_leaf (enforces rho_leaf >= 0.111)
        leaf_task["area_bound_um2"] = round(max(aeff_leaf * 9.0, 250.0), 1)

        subcircuits.append(
            {
                "block_index": bi,
                "block_name": f"SUB{bi:02d}",
                "n_devices": len(leaf_devs),
                "n_ports": len(leaf_ports),
                "A_eff_um2": round(aeff_leaf, 2),
                "area_bound_um2": leaf_task["area_bound_um2"],
                "signal_ports": p_sig,
                "power_ports": p_pwr,
                "task": leaf_task,
            }
        )

    assert total_spice_lines == len(by_inst), f"SPICE line count mismatch: {total_spice_lines} != {len(by_inst)}"

    # Verify top-level ports coverage
    covered_top_ports = set()
    for sc in subcircuits:
        covered_top_ports.update(set(sc["task"]["ports"]) & top_port_set)
    assert covered_top_ports == top_port_set, f"Missing top ports: {top_port_set - covered_top_ports}"

    # Build inter-block net connection table: net -> list of block_indices
    top_net_map: dict[str, list[int]] = {}
    for net in sorted(set(inter_block_nets) | top_port_set):
        blks = sorted(net_blocks.get(net, set()))
        if blks:
            top_net_map[net] = blks

    return {
        "task_id": task["id"],
        "n_devices": n_devs,
        "n_subcircuits": len(subcircuits),
        "n_inter_block_signal_nets": len(inter_block_signal_nets),
        "inter_block_signal_nets": inter_block_signal_nets,
        "top_ports": top_ports,
        "top_net_map": top_net_map,
        "subcircuits": subcircuits,
    }


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Partition multi-block SKY130 subsystem tasks into leaf subcircuits.")
    ap.add_argument("--tasks-json", default="benchmarks/hard_16.json")
    ap.add_argument("--out-json", default="partitions_out.json")
    args = ap.parse_args()
    in_path = Path(args.tasks_json)
    out_path = Path(args.out_json)
    data = json.loads(in_path.read_text(encoding="utf-8"))
    results = []
    print(f"{'TASK_ID':34s} {'N':>4s} {'K':>2s} {'LEAF_SIZES':24s} {'CUT_SIG':>7s} {'MAX_PORTS':>9s} {'SUM_AEFF':>8s}")
    print("-" * 96)
    for item in data["tasks"]:
        tk = item["task"]
        part = partition_task(tk)
        results.append(part)
        sizes = [sc["n_devices"] for sc in part["subcircuits"]]
        max_p = max(sc["n_ports"] for sc in part["subcircuits"])
        sum_aeff = sum(sc["A_eff_um2"] for sc in part["subcircuits"])
        print(
            f"{tk['id']:34s} {part['n_devices']:4d} {part['n_subcircuits']:2d} "
            f"{str(sizes):24s} {part['n_inter_block_signal_nets']:7d} {max_p:9d} {sum_aeff:8.1f}"
        )
    out_path.write_text(json.dumps({"partitions": results}, indent=2) + "\n", encoding="utf-8")
    print(f"\nALL 16/16 PARTITIONS VERIFIED CLEANLY -> {out_path}")


if __name__ == "__main__":
    main()
