"""TSUMIKI detailed LVS/structure feedback (grader_feedback_v2, AGENTS.md section 40).

Input : the netlist extracted by the grader from the written GDS (extracted.spice,
        optionally TOP.ext for device locations / net aliases) and the task's own
        reference netlist.  Nothing reported by the model program is read (M1).
Output: a deterministic dict (``analyze``) and a bounded text rendering
        (``render_text``) that tell the model which terminals / devices / nets
        differ.

The module is read-only with respect to the grader: it never changes grading
decisions.  It reuses the same device parser semantics as v2/grader/verify.py
(per-finger expansion, S/D and passive-terminal symmetry) so that "no mismatch
here" coincides with "structural() isomorphism passes".
"""
import collections, hashlib, itertools, json, math, os, random, re, subprocess, sys, time
from pathlib import Path
import numpy as np
from scipy.optimize import linear_sum_assignment

VERSION = 'lvs_feedback.1'
SCHEMA = 'tsumiki.lvs_feedback.v1'
MAX_DEVICES_PER_CLASS = 600     # Hungarian size cap (time bound)
UM_PER_EXT_UNIT = 0.005         # sky130A magic .ext internal unit (checked against GDS in tests)


# ----------------------------------------------------------------------------
# Parsing (same semantics as v2/grader/verify.py::spice_devices, plus names)
# ----------------------------------------------------------------------------
def parse_spice(text, subckt=None):
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('+') and lines:
            lines[-1] += ' ' + line[1:]
        else:
            lines.append(line)
    out = []
    ports = []
    name = None
    enabled = subckt is None
    for line in lines:
        p = line.split()
        if not p:
            continue
        if p[0].lower() == '.subckt':
            enabled = subckt is None or p[1].lower() == subckt.lower()
            if enabled:
                ports = p[2:]
                name = p[1]
            continue
        if p[0].lower() == '.ends':
            enabled = False
            continue
        if not enabled or p[0][0].upper() not in ['X', 'M']:
            continue
        mid = next((i for i, q in enumerate(p) if q.startswith('sky130_fd_pr__')), None)
        if mid is None:
            continue
        props = {q.split('=', 1)[0].lower(): q.split('=', 1)[1] for q in p[mid + 1:] if '=' in q}

        def num(key, default):
            v = props.get(key, str(default))
            mult = 1.
            if v.endswith('u'):
                v = v[:-1]
                mult = 1e-6
            return float(v) * mult

        model = p[mid]
        nodes = p[1:mid]
        nf_value = num('nf', 1)
        m_value = num('m', 1)
        if any(not math.isfinite(v) or v < 1 or not float(v).is_integer() for v in [nf_value, m_value]):
            raise ValueError('Positive integer nf/m required')
        nf, m = int(nf_value), int(m_value)
        expanded = nf * m if 'fet' in model else m
        if expanded > 4096 or len(out) + expanded > 4096:
            raise ValueError('Unmerged device budget exceeded')
        if 'fet' in model:
            w = num('w', 0)
            l = num('l', 0)
            for i in range(nf * m):
                out.append({'model': model, 'nets': list(nodes), 'w': w / nf, 'l': l, 'inst': p[0],
                            'finger': i, 'nf': nf, 'm': m})
        elif 'cap_mim' in model:
            for i in range(m):
                out.append({'model': model, 'nets': list(nodes), 'w': num('w', 0), 'l': num('l', 0),
                            'inst': p[0], 'finger': i, 'nf': 1, 'm': m})
        elif model in ['sky130_fd_pr__res_high_po_0p35', 'sky130_fd_pr__res_high_po_0p69']:
            width = .69 if model.endswith('0p69') else .35
            for i in range(m):
                out.append({'model': model, 'nets': list(nodes), 'w': width, 'l': num('l', 0),
                            'inst': p[0], 'finger': i, 'nf': 1, 'm': m})
        else:
            out.append({'model': model, 'nets': list(nodes), 'unsupported': True, 'w': num('w', 0),
                        'l': num('l', 0), 'inst': p[0], 'finger': 0, 'nf': 1, 'm': 1})
    return out, ports, name


def terminal_layout(model, n):
    """(terminal names, interchangeable groups) -- mirrors verify.graph() roles."""
    if 'fet' in model and n == 4:
        return ['D', 'G', 'S', 'B'], [(0, 2), (1,), (3,)]
    if '__res_' in model and n == 3:
        return ['A', 'B', 'body'], [(0, 1), (2,)]
    if 'cap_mim' in model:
        return ['P%d' % (i + 1) for i in range(n)], [tuple(range(n))]
    return ['t%d' % i for i in range(n)], [tuple(range(n))]


def parse_ext(text):
    """Device locations (um, lower-left of the device marker) keyed by the multiset of
    quoted net names, and net aliases (``equiv`` lines)."""
    devs = collections.defaultdict(list)
    equiv = []
    ok_tech = bool(re.search(r'^tech sky130A', text, re.M))
    for line in text.splitlines():
        if line.startswith('device '):
            t = line.split()
            if len(t) < 7:
                continue
            nets = re.findall(r'"([^"]*)"', line)
            try:
                x1, y1 = int(t[3]), int(t[4])
            except ValueError:
                continue
            devs[(t[2], tuple(sorted(nets)))].append((round(x1 * UM_PER_EXT_UNIT, 3),
                                                       round(y1 * UM_PER_EXT_UNIT, 3)))
        elif line.startswith('equiv '):
            nets = re.findall(r'"([^"]*)"', line)
            if len(nets) == 2:
                equiv.append(nets)
    return {'devices': devs, 'equiv': equiv, 'tech_ok': ok_tech}


# ----------------------------------------------------------------------------
# Matching
# ----------------------------------------------------------------------------
class Side:
    """One netlist side with integer net ids."""

    def __init__(self, devices, ports):
        self.devices = devices
        self.ports = list(ports)
        self.net_names = []
        self.net_id = {}
        for n in self.ports:
            self._id(n)
        for d in devices:
            for n in d['nets']:
                self._id(n)
        self.term = [[self.net_id[n] for n in d['nets']] for d in devices]

    def _id(self, n):
        if n not in self.net_id:
            self.net_id[n] = len(self.net_names)
            self.net_names.append(n)
        return self.net_id[n]

    def profile(self):
        """Per net: Counter of terminal roles (cheap structural signature)."""
        prof = [collections.Counter() for _ in self.net_names]
        for d, ts in zip(self.devices, self.term):
            _, groups = terminal_layout(d['model'], len(ts))
            for gi, g in enumerate(groups):
                for ti in g:
                    prof[ts[ti]][(d['model'], gi)] += 1
        return prof


def _group_cost(M, eterms, rterms, groups):
    """Cost matrix (nE x nR) of terminal mismatches under net-pair cost M."""
    nE, nR = len(eterms), len(rterms)
    total = np.zeros((nE, nR))
    et = np.array(eterms).reshape(nE, -1)
    rt = np.array(rterms).reshape(nR, -1)
    for g in groups:
        if len(g) == 1:
            total += M[et[:, g[0]][:, None], rt[:, g[0]][None, :]]
        elif len(g) == 2:
            a, b = g
            c1 = M[et[:, a][:, None], rt[:, a][None, :]] + M[et[:, b][:, None], rt[:, b][None, :]]
            c2 = M[et[:, a][:, None], rt[:, b][None, :]] + M[et[:, b][:, None], rt[:, a][None, :]]
            total += np.minimum(c1, c2)
        else:
            best = None
            for perm in itertools.permutations(g):
                c = sum(M[et[:, a][:, None], rt[:, b][None, :]] for a, b in zip(g, perm))
                best = c if best is None else np.minimum(best, c)
            total += best
    return total


def _best_assignment(netmap_cost, e_nets, r_nets, groups):
    """Terminal pairing (list of (e_idx, r_idx)) minimizing mismatch for one device pair."""
    best, best_pairs = None, None
    for choice in itertools.product(*[list(itertools.permutations(g)) if len(g) <= 4 else [tuple(g)]
                                      for g in groups]):
        pairs = []
        c = 0.
        for g, perm in zip(groups, choice):
            for a, b in zip(g, perm):          # reference terminal a <- extracted terminal b
                pairs.append((a, b))
                c += netmap_cost[e_nets[b], r_nets[a]]
        if best is None or c < best - 1e-12:
            best, best_pairs = c, pairs
    return best, best_pairs


def wl_priors(E, R, depth=4):
    """Weisfeiler-Lehman style neighbourhood colours (ports anchored by name) on both sides.
    Returns net prior (nE x nR) and device-prior dict per (ie, jr) in [0,1] (0 = identical neighbourhoods)."""
    def vid(x):     # content hash: independent of encounter order
        return hashlib.sha1(repr(x).encode()).hexdigest()[:16]

    sides = []
    for S in (E, R):
        ncol = [vid(('port', n)) if n in R.ports else vid('internal') for n in S.net_names]
        dcol = [vid((d['model'], round(d['w'], 4), round(d['l'], 4))) for d in S.devices]
        hist_n, hist_d = [ncol[:]], [dcol[:]]
        incid = collections.defaultdict(list)
        for i, (d, ts) in enumerate(zip(S.devices, S.term)):
            _, groups = terminal_layout(d['model'], len(ts))
            for gi, g in enumerate(groups):
                for t in g:
                    incid[ts[t]].append((i, gi))
        for _ in range(depth):
            nd = []
            for i, (d, ts) in enumerate(zip(S.devices, S.term)):
                _, groups = terminal_layout(d['model'], len(ts))
                nd.append(vid((dcol[i],) + tuple(tuple(sorted(ncol[ts[t]] for t in g)) for g in groups)))
            nn = [vid((ncol[n], tuple(sorted((nd[i], gi) for i, gi in incid[n])))) for n in range(len(S.net_names))]
            ncol, dcol = nn, nd
            hist_n.append(ncol[:])
            hist_d.append(dcol[:])
        sides.append((hist_n, hist_d))
    (en, ed), (rn, rd) = sides
    nE, nR = len(E.net_names), len(R.net_names)
    P = np.zeros((nE, nR))
    for h in range(len(en)):
        a = np.array(en[h])[:, None]
        b = np.array(rn[h])[None, :]
        P += (a != b)
    P = 0.4 * P / len(en)
    Dp = np.zeros((len(E.devices), len(R.devices)))
    for h in range(len(ed)):
        Dp += (np.array(ed[h])[:, None] != np.array(rd[h])[None, :])
    Dp = Dp / len(ed)
    return P, Dp, ed[-1]


def _fmt(x):
    return ('%.4f' % x).rstrip('0').rstrip('.')


def is_isomorphic(E, R):
    """Same graph model as v2/grader/verify.py::structural (ports as pins, S/D symmetric)."""
    import networkx as nx

    def graph(S):
        g = nx.Graph()
        ports = set(R.ports)
        for dno, d in enumerate(S.devices):
            dn = ('device', dno)
            g.add_node(dn, color=('device', d['model'], round(d.get('w', 0), 4), round(d.get('l', 0), 4)))
            mos = 'fet' in d['model']
            res = '__res_' in d['model']
            for ti, net in enumerate(d['nets']):
                nn = ('net', net)
                if nn not in g:
                    g.add_node(nn, color=('pin', net) if net in ports else ('net',))
                role = ('DS' if ti in [0, 2] else 'G' if ti == 1 else 'B') if mos else ('B' if res and ti == 2 else 'P')
                tn = ('terminal', dno, ti)
                g.add_node(tn, color=('terminal', role))
                g.add_edge(dn, tn)
                g.add_edge(tn, nn)
        return g
    gm = nx.algorithms.isomorphism.GraphMatcher(graph(E), graph(R), node_match=lambda x, y: x['color'] == y['color'])
    return gm.is_isomorphic()


def match_netlists(E, R, restarts=6, loc=None, max_seconds=12.0):
    """Return the best device matching and net mapping.  Deterministic."""
    # canonical order of extracted devices (independent of magic's X numbering)
    nE, nR = len(E.net_names), len(R.net_names)
    anchors = {E.net_id[p]: R.net_id[p] for p in R.ports if p in E.net_id}
    anchored_r = set(anchors.values())
    # neighbourhood prior for nets whose mapping is still unknown
    P, Dprior, ecanon = wl_priors(E, R)
    # canonical order of extracted devices: independent of magic's numbering and of anonymous net names
    order = sorted(range(len(E.devices)),
                   key=lambda i: (E.devices[i]['model'], E.devices[i]['w'], E.devices[i]['l'],
                                  [E.net_names[t] if E.net_names[t] in R.ports else '*' for t in E.term[i]], ecanon[i],
                                  (loc or {}).get(i, (1e9, 1e9))))
    # classes by model
    classes = sorted({d['model'] for d in E.devices} | {d['model'] for d in R.devices})
    results = None
    t_start = time.monotonic()

    def derive_maps(match, pairing):
        votes = collections.defaultdict(collections.Counter)
        for ie, jr in match.items():
            for a, b in pairing[ie]:
                votes[E.term[ie][b]][R.term[jr][a]] += 1
        rv = collections.defaultdict(collections.Counter)
        for e, cnt in votes.items():
            for r, c in cnt.items():
                rv[r][e] += c
        rmax = {r: max(c.values()) for r, c in rv.items()}
        newpsi = dict(anchors)
        for e, cnt in votes.items():
            if e in anchors:
                continue
            # ties: prefer an un-anchored reference net for which this extracted net is a main candidate
            newpsi[e] = sorted(cnt.items(), key=lambda kv: (-kv[1], 1 if kv[0] in anchored_r else 0, 0 if kv[1] >= rmax[kv[0]] else 1, R.net_names[kv[0]]))[0][0]
        newmain = {}
        for r, cnt in rv.items():
            newmain[r] = sorted(cnt.items(), key=lambda kv: (-kv[1], 0 if newpsi.get(kv[0]) == r else 1, E.net_names[kv[0]]))[0][0]
        for e, r in anchors.items():
            newmain[r] = e
        return newpsi, newmain

    def mismatch_count(match, pairing, psi, main_of):
        n = 0
        for ie, jr in match.items():
            for a, b in pairing[ie]:
                e, r = E.term[ie][b], R.term[jr][a]
                if not (psi.get(e) == r and main_of.get(r) == e):
                    n += 1
        return n

    def refine_pairings(match, pairing, passes=3):
        """Greedy local search over the alternative terminal pairings of each matched device
        (S/D swap ...), re-deriving the net maps each time; accepts strict improvements only."""
        pairing = {k: list(v) for k, v in pairing.items()}
        psi, main_of = derive_maps(match, pairing)
        best = mismatch_count(match, pairing, psi, main_of)
        for _ in range(passes):
            improved = False
            for ie in sorted(match):
                if best == 0 or time.monotonic() - t_start > max_seconds:
                    return pairing, psi, main_of
                jr = match[ie]
                d = E.devices[ie]
                _, groups = terminal_layout(d['model'], len(E.term[ie]))
                if all(len(g) == 1 for g in groups) or len(E.term[ie]) > 6:
                    continue
                cur = pairing[ie]
                for choice in itertools.product(*[list(itertools.permutations(g)) for g in groups]):
                    cand = [(a, b) for g, perm in zip(groups, choice) for a, b in zip(g, perm)]
                    if sorted(cand) == sorted(cur):
                        continue
                    pairing[ie] = cand
                    p2, m2 = derive_maps(match, pairing)
                    c = mismatch_count(match, pairing, p2, m2)
                    if c < best:
                        best, psi, main_of, cur, improved = c, p2, m2, cand, True
                    else:
                        pairing[ie] = cur
                pairing[ie] = cur
            if not improved:
                break
        return pairing, psi, main_of
    for seed in range(restarts):
        if seed > 0 and time.monotonic() - t_start > max_seconds / 2:
            break
        rng = random.Random(seed)
        psi = dict(anchors)         # extracted net id -> reference net id
        main_of = {}                # reference net id -> main extracted net id
        prev = None
        match = {}
        for it in range(14):
            M = P.copy()
            for e in range(nE):
                if e in psi:
                    M[e, :] = 1.
                    M[e, psi[e]] = 0. if main_of.get(psi[e]) in (None, e) else 0.5
            match = {}
            for cls in classes:
                ei = [i for i in order if E.devices[i]['model'] == cls]
                ri = [j for j in range(len(R.devices)) if R.devices[j]['model'] == cls]
                if not ei or not ri:
                    continue
                if len(ei) > MAX_DEVICES_PER_CLASS or len(ri) > MAX_DEVICES_PER_CLASS:
                    raise OverflowError('device class too large for detailed matching')
                n = max(len(E.term[ei[0]]), len(R.term[ri[0]]))
                if len(E.term[ei[0]]) != len(R.term[ri[0]]):
                    continue
                _, groups = terminal_layout(cls, len(E.term[ei[0]]))
                C = _group_cost(M, [E.term[i] for i in ei], [R.term[j] for j in ri], groups)
                ew = np.array([E.devices[i]['w'] for i in ei])
                el = np.array([E.devices[i]['l'] for i in ei])
                rw = np.array([R.devices[j]['w'] for j in ri])
                rl = np.array([R.devices[j]['l'] for j in ri])
                C = C + 0.6 * (np.abs(ew[:, None] - rw[None, :]) > 1e-4) + 0.6 * (np.abs(el[:, None] - rl[None, :]) > 1e-4)
                if it == 0:
                    C = C + 0.3 * Dprior[np.ix_(ei, ri)]
                    if seed > 0:
                        C = C + np.array([[rng.random() * 0.3 for _ in ri] for _ in ei])
                a, b = linear_sum_assignment(C)
                for x, y in zip(a, b):
                    match[ei[x]] = ri[y]
            # vote
            pairing = {}
            for ie, jr in match.items():
                d = E.devices[ie]
                _, groups = terminal_layout(d['model'], len(E.term[ie]))
                _, pairing[ie] = _best_assignment(M, E.term[ie], R.term[jr], groups)
            newpsi, newmain = derive_maps(match, pairing)
            if (newpsi == prev or newpsi == psi) and newmain == main_of:
                psi, main_of = newpsi, newmain
                break
            prev, psi, main_of = psi, newpsi, newmain
        # local refinement of terminal pairings (S/D orientation etc.), then score
        pairing, psi, main_of = refine_pairings(match, pairing)
        score = mismatch_count(match, pairing, psi, main_of)
        for ie, jr in match.items():
            d = E.devices[ie]
            score += (0.6 if abs(d['w'] - R.devices[jr]['w']) > 1e-4 else 0) + (0.6 if abs(d['l'] - R.devices[jr]['l']) > 1e-4 else 0)
        score += 3 * (abs(len(E.devices) - len(R.devices)))
        if results is None or score < results[0] - 1e-12:
            results = (score, dict(match), dict(psi), dict(main_of), {k: list(v) for k, v in pairing.items()})
    return results[1], results[2], results[3], results[4]


# ----------------------------------------------------------------------------
# Analysis
# ----------------------------------------------------------------------------
def _fingers_str(idx):
    return '[f%s]' % ','.join(str(i) for i in idx)


def _tname(inst, fingers, nf_total, term):
    if nf_total <= 1:
        return '%s.%s' % (inst, term)
    return '%s%s.%s' % (inst, _fingers_str(fingers), term)


def analyze(extracted_text, reference_text, ports, subckt_ref='TOP', ext_text=None, structure=None):
    """Compute the detail dict.  ``structure`` is the grader's own structure dict (optional)."""
    res = {'schema': SCHEMA, 'version': VERSION}
    try:
        ed, eports, ename = parse_spice(extracted_text, None)
        rd, rports, _ = parse_spice(reference_text, subckt_ref)
    except Exception as exc:  # parser budget etc.
        res.update(status='unavailable', reason='parse_error: %s' % exc)
        return res
    unsupported = sorted({d['model'] for d in ed + rd if d.get('unsupported')})
    if unsupported:
        res.update(status='unsupported', reason='device_parser_not_qualified', models=unsupported)
        return res
    ports = list(ports)
    ext = parse_ext(ext_text) if ext_text else None
    E, R = Side(ed, ports + [p for p in eports if p not in ports]), Side(rd, ports)
    # re-register actual nets (Side already added devices' nets)
    res['counts'] = {'expected_devices': len(rd), 'extracted_devices': len(ed)}
    cd = collections.Counter((d['model'], round(d['w'], 4), round(d['l'], 4)) for d in ed)
    cr = collections.Counter((d['model'], round(d['w'], 4), round(d['l'], 4)) for d in rd)
    res['class_diff'] = [{'model': m.replace('sky130_fd_pr__', ''), 'w': w, 'l': l, 'expected': cr.get(k, 0),
                          'extracted': cd.get(k, 0)}
                         for k in sorted(set(cd) | set(cr)) for (m, w, l) in [k] if cd.get(k, 0) != cr.get(k, 0)]
    # locations
    loc = {}
    if ext and ext['tech_ok']:
        by_key = collections.defaultdict(list)
        for i, d in enumerate(ed):
            by_key[(d['model'], tuple(sorted(d['nets'])))].append(i)
        for key, idxs in by_key.items():
            locs = ext['devices'].get(key, [])
            if len(idxs) == 1 and len(locs) == 1:
                loc[idxs[0]] = locs[0]

    if not res['class_diff'] and is_isomorphic(E, R):
        res.update({'status': 'match', 'missing_devices': [], 'extra_devices': [], 'wl_mismatch': [],
                    'terminal_mismatches': [], 'shorts': [], 'opens': [], 'rewired': [], 'port_notes': [],
                    'matched_pairs': len(ed)})
        if structure and not structure.get('pass'):
            res['note'] = 'netlist-level comparison finds no difference; grader reason: %s' % structure.get('reason')
        return res
    try:
        match, psi, main_of, pairing = match_netlists(E, R, loc=loc)
    except OverflowError as exc:
        res.update(status='mismatch' if res['class_diff'] else 'unavailable', reason=str(exc),
                   note='device class too large for terminal-level detail')
        return res

    anon = {}

    def actual_name(e):
        n = E.net_names[e]
        if n in ports:
            return n
        if e not in anon:
            anon[e] = 'anon%d' % (len(anon) + 1)
        return anon[e]

    # weak pairs (wrong W/L and mostly wrong terminals) are reported as missing + extra
    anchors = {E.net_id[p]: R.net_id[p] for p in R.ports if p in E.net_id}
    M = np.ones((len(E.net_names), len(R.net_names)))
    for e, r in psi.items():
        M[e, r] = 0. if main_of.get(r) in (None, e) else 0.5
    pair_info = {}
    for ie, jr in match.items():
        d = E.devices[ie]
        pairs = pairing[ie]
        c = sum(M[E.term[ie][b], R.term[jr][a]] for a, b in pairs)
        wl_bad = abs(d['w'] - R.devices[jr]['w']) > 1e-4 or abs(d['l'] - R.devices[jr]['l']) > 1e-4
        pair_info[(ie, jr)] = (c, pairs, wl_bad)
    weak = {k for k, (c, _, wl) in pair_info.items() if wl and c * 2 > len(E.term[k[0]]) + 0.01 and c >= 3 - 1e-9}
    for k in weak:
        del match[k[0]]
    matched_r = set(match.values())
    matched_e = set(match.keys())

    # main extracted net of each reference net (votes over matched terminals)
    votes_r = collections.defaultdict(collections.Counter)
    term_rows = []     # (jr, ie, r_term_idx, e_net, r_net)
    for ie, jr in match.items():
        _, pairs, _ = pair_info[(ie, jr)]
        for a, b in pairs:
            term_rows.append((jr, ie, a, E.term[ie][b], R.term[jr][a]))
            votes_r[R.term[jr][a]][E.term[ie][b]] += 1
    term_rows.sort(key=lambda t: (t[0], t[2]))
    for _jr, _ie, _a, _e, _r in term_rows:
        actual_name(_e)
    main = {}
    for r, cnt in votes_r.items():
        pe = [E.net_id[R.net_names[r]]] if (R.net_names[r] in ports and R.net_names[r] in E.net_id) else []
        main[r] = pe[0] if pe else sorted(cnt.items(), key=lambda kv: (-kv[1], 0 if psi.get(kv[0]) == r else 1, E.net_names[kv[0]]))[0][0]

    mism = []
    for jr, ie, a, e, r in sorted(term_rows, key=lambda t: (t[0], t[2])):
        ok = (psi.get(e) == r) and (main.get(r) == e)
        if not ok:
            mism.append((jr, ie, a, e, r))

    # components of the bipartite (extracted net, reference net) graph over matched terminals
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    pairs_ER = [(e, r) for jr, ie, a, e, r in term_rows]
    for p in ports:       # a port label ties its extracted net to the task net of the same name
        if p in E.net_id and p in R.net_id:
            pairs_ER.append((E.net_id[p], R.net_id[p]))
    for e, r in pairs_ER:
        parent[find(('E', e))] = find(('R', r))
    comps = collections.defaultdict(lambda: ([], []))
    for e, r in pairs_ER:
        c = find(('E', e))
        if e not in comps[c][0]:
            comps[c][0].append(e)
        if r not in comps[c][1]:
            comps[c][1].append(r)
    shorts, opens, rewired = [], [], []
    rterm_by_net = collections.defaultdict(list)    # reference net -> [(jr, a, e)]
    for jr, ie, a, e, r in term_rows:
        rterm_by_net[r].append((jr, a, e))

    def rlabel(jr, a):
        d = R.devices[jr]
        names, _ = terminal_layout(d['model'], len(R.term[jr]))
        return _tname(d['inst'], [d['finger']], d['nf'] * d['m'] if 'fet' in d['model'] else d['m'], names[a])

    def rlabels_net(r, only_e=None):
        labs = sorted(rlabel(jr, a) for jr, a, e in rterm_by_net[r] if only_e is None or e == only_e)
        return labs

    for c, (es, rs) in sorted(comps.items(), key=lambda kv: min(R.net_names[r] for r in kv[1][1])):
        es = sorted(es, key=lambda e: actual_name(e))
        rs = sorted(rs, key=lambda r: R.net_names[r])
        if len(es) == 1 and len(rs) == 1:
            continue
        if len(es) == 1 and len(rs) > 1:
            shorts.append({'actual_net': actual_name(es[0]), 'nets': [R.net_names[r] for r in rs]})
        elif len(es) > 1 and len(rs) == 1:
            r = rs[0]
            groups = []
            for e in sorted(es, key=lambda e: (-sum(1 for t in rterm_by_net[r] if t[2] == e), actual_name(e))):
                groups.append({'actual_net': actual_name(e), 'terminals': rlabels_net(r, e)})
            opens.append({'net': R.net_names[r], 'groups': groups})
        else:
            rewired.append({'actual_nets': [actual_name(e) for e in es], 'expected_nets': [R.net_names[r] for r in rs]})

    # missing / extra devices
    missing, extra, wlbad = [], [], []
    miss_by_inst = collections.OrderedDict()
    for jr, d in enumerate(R.devices):
        if jr in matched_r:
            continue
        names, _ = terminal_layout(d['model'], len(d['nets']))
        miss_by_inst.setdefault(d['inst'], []).append(jr)
    for inst, jrs in miss_by_inst.items():
        d = R.devices[jrs[0]]
        names, _ = terminal_layout(d['model'], len(d['nets']))
        missing.append({'instance': inst, 'model': d['model'].replace('sky130_fd_pr__', ''),
                        'w_per_finger': round(d['w'], 4), 'l': round(d['l'], 4), 'nf': d['nf'], 'm': d['m'],
                        'missing_fingers': [R.devices[j]['finger'] for j in jrs], 'total_fingers': d['nf'] * d['m'] if 'fet' in d['model'] else d['m'],
                        'expected_nets': dict(zip(names, d['nets']))})
    for ie, d in enumerate(E.devices):
        if ie in matched_e:
            continue
        names, _ = terminal_layout(d['model'], len(d['nets']))
        item = {'id': d['inst'], 'model': d['model'].replace('sky130_fd_pr__', ''), 'w': round(d['w'], 4), 'l': round(d['l'], 4),
                'nets': {n: actual_name(E.term[ie][i]) for i, n in enumerate(names)}}
        if ie in loc:
            item['near_um'] = list(loc[ie])
        extra.append(item)
    for ie, jr in sorted(match.items(), key=lambda kv: kv[1]):
        d, rdv = E.devices[ie], R.devices[jr]
        if abs(d['w'] - rdv['w']) > 1e-4 or abs(d['l'] - rdv['l']) > 1e-4:
            item = {'instance': rdv['inst'], 'finger': rdv['finger'], 'model': rdv['model'].replace('sky130_fd_pr__', ''),
                    'expected': {'w': round(rdv['w'], 4), 'l': round(rdv['l'], 4)},
                    'extracted': {'w': round(d['w'], 4), 'l': round(d['l'], 4)}, 'extracted_id': d['inst']}
            if ie in loc:
                item['near_um'] = list(loc[ie])
            wlbad.append(item)

    # terminal mismatch rows, merged across fingers of the same instance
    carries = collections.defaultdict(set)
    nterm = collections.Counter()
    for jr, ie, a, e, r in term_rows:
        carries[e].add(R.net_names[r])
        nterm[e] += 1
    for ie2, d2 in enumerate(E.devices):
        if ie2 not in matched_e:
            for e in E.term[ie2]:
                nterm[e] += 1
    agg = collections.OrderedDict()
    for jr, ie, a, e, r in mism:
        d = R.devices[jr]
        names, _ = terminal_layout(d['model'], len(R.term[jr]))
        key = (d['inst'], names[a], R.net_names[r], actual_name(e))
        row = agg.setdefault(key, {'instance': d['inst'], 'fingers': [], 'terminal': names[a], 'expected_net': R.net_names[r],
                                   'actual_net': actual_name(e), 'actual_net_carries': sorted(carries[e]), 'actual_net_terminals': nterm[e],
                                   'extracted_id': E.devices[ie]['inst'], 'nf_total': d['nf'] * d['m'] if 'fet' in d['model'] else d['m']})
        row['fingers'].append(d['finger'])
        if ie in loc and 'near_um' not in row:
            row['near_um'] = list(loc[ie])
    tmis = list(agg.values())

    # port notes
    notes = []
    eports_set = set(eports)
    used_e = {E.net_names[t] for ts in E.term for t in ts}
    aliases = ext['equiv'] if ext else []
    for p in ports:
        if p not in eports_set:
            notes.append({'port': p, 'issue': 'port label missing in extracted interface'})
        elif p not in used_e:
            al = [b if a == p else a for a, b in aliases if p in (a, b)]
            if al:
                notes.append({'port': p, 'issue': 'no device terminal named %s: shorted to %s' % (p, ', '.join(sorted(al)))})
            else:
                notes.append({'port': p, 'issue': 'no extracted device terminal touches this port (floating or merged elsewhere)'})
    merged_missing = set()
    for a, b in aliases:
        if a in ports and b in ports:
            merged_missing.add(b if b not in eports_set else a)
            if not any(set(s.get('nets', [])) >= {a, b} for s in shorts):
                shorts.append({'actual_net': a, 'nets': sorted([a, b])})
    notes = [n for n in notes if not (n['port'] in merged_missing and n['issue'].startswith('port label missing'))]
    for n in notes:
        if n['issue'].startswith('port label missing'):
            n['issue'] = 'label not present as a separate port in the extracted interface (its net was merged into another net)'

    shorts.sort(key=lambda x: x['nets'])
    has_diff = bool(res['class_diff'] or missing or extra or wlbad or tmis or shorts or opens or rewired or notes)
    res.update({'status': 'mismatch' if has_diff else 'match',
                'missing_devices': missing, 'extra_devices': extra, 'wl_mismatch': wlbad,
                'terminal_mismatches': tmis, 'shorts': shorts, 'opens': opens, 'rewired': rewired,
                'port_notes': notes})
    res['matched_pairs'] = len(match)
    if structure and not structure.get('pass') and not has_diff:
        res['note'] = 'netlist-level comparison finds no difference; grader reason: %s' % structure.get('reason')
    return res


# ----------------------------------------------------------------------------
# Text rendering (bounded, stable)
# ----------------------------------------------------------------------------
def _fmt_terminal(row):
    return '%s -> %s' % (row['expected_net'], row['actual_net'])


def render_text(detail, max_chars=1800, max_items=8, structure=None, physical_fingers=None):
    st = detail.get('status')
    L = ['LVS/structure detail (netlist extracted from your GDS vs task netlist):']
    if st == 'unsupported':
        L.append('  device model not supported by the structure checker: ' + ', '.join(detail.get('models', [])))
        return _clip(L, max_chars)
    if st == 'unavailable':
        L.append('  detail unavailable (%s)' % detail.get('reason'))
        return _clip(L, max_chars)
    c = detail['counts']
    L.append('  devices (per finger): expected %d, extracted %d' % (c['expected_devices'], c['extracted_devices']))
    if st == 'match':
        L.append('  no per-terminal difference found.')
        if detail.get('note'):
            L.append('  ' + detail['note'])
        if structure and structure.get('reason') in ('GDS_channel_count', 'GDS_finger_WL', 'nf_m_physical_grouping'):
            L.append('  physical check failed: %s%s' % (structure['reason'], (' (gate fingers found in GDS: %s)' % physical_fingers) if physical_fingers is not None else ''))
        return _clip(L, max_chars)

    def section(title, items):
        if not items:
            return
        L.append(title)
        for it in items[:max_items]:
            L.append('  ' + it)
        if len(items) > max_items:
            L.append('  ... (+%d more)' % (len(items) - max_items))

    if detail.get('note'):
        L.append('  ' + detail['note'])
    section('SHORTS (distinct task nets joined in the layout):',
            ['%s are one net (%s)' % (' + '.join(s['nets']), s['actual_net']) for s in detail.get('shorts', [])])
    ops = []
    for o in detail.get('opens', []):
        ops.append('net %s is split in %d pieces: %s' % (
            o['net'], len(o['groups']), ' | '.join(('{' + ','.join(g['terminals'][:6]) + (',..' if len(g['terminals']) > 6 else '') + '}') if g['terminals'] else '{port label only}' for g in o['groups'][:4])))
    section('OPENS (one task net broken into pieces):', ops)
    if not detail.get('terminal_mismatches'):
        section('REWIRED (shorts and opens mixed):',
                ['extracted nets %s vs task nets %s' % ('/'.join(r['actual_nets']), '/'.join(r['expected_nets'])) for r in detail.get('rewired', [])])
    tm = []
    for r in detail.get('terminal_mismatches', []):
        name = _tname(r['instance'], sorted(set(r['fingers'])), r['nf_total'] if len(set(r['fingers'])) < r['nf_total'] else 1, r['terminal'])
        if r['nf_total'] > 1 and len(set(r['fingers'])) == r['nf_total']:
            name = '%s[all].%s' % (r['instance'], r['terminal'])
        s = '%s expected %s, got %s' % (name, r['expected_net'], r['actual_net'])
        if r['actual_net'].startswith('anon'):
            if r.get('actual_net_terminals') == 1:
                s += ' (floating stub, touches only this terminal)'
            elif r['actual_net_carries'] == [r['expected_net']]:
                s += ' (separate piece of %s)' % r['expected_net']
            elif r['actual_net_carries']:
                s += ' (that net carries %s)' % ','.join(r['actual_net_carries'])
        if 'near_um' in r:
            s += ' @(%s,%s)um' % tuple(_fmt(v) for v in r['near_um'])
        tm.append(s)
    section('TERMINAL MISMATCHES (device.terminal, expected net vs extracted net):', tm)
    section('MISSING devices (in task netlist, absent in layout):',
            ['%s %s w=%s l=%s%s: %s, nets %s' % (
                m['instance'], m['model'], _fmt(m['w_per_finger']), _fmt(m['l']),
                ' (nf=%d,m=%d)' % (m['nf'], m['m']) if 'fet' in m['model'] else '',
                'absent' if len(m['missing_fingers']) == m['total_fingers'] else '%d of %d fingers absent' % (len(m['missing_fingers']), m['total_fingers']),
                ','.join('%s=%s' % kv for kv in m['expected_nets'].items()))
             for m in detail.get('missing_devices', [])])
    section('EXTRA devices (in layout, not in task netlist):',
            ['%s w=%s l=%s nets %s%s' % (e['model'], _fmt(e['w']), _fmt(e['l']), ','.join('%s=%s' % kv for kv in e['nets'].items()),
                                        (' @(%s,%s)um' % tuple(_fmt(v) for v in e['near_um'])) if 'near_um' in e else '')
             for e in detail.get('extra_devices', [])])
    section('W/L MISMATCH (matched by connectivity; w is per finger = W/nf):',
            ['%s%s expected w=%s l=%s, layout has w=%s l=%s%s' % (
                w['instance'], '[f%d]' % w['finger'], _fmt(w['expected']['w']), _fmt(w['expected']['l']),
                _fmt(w['extracted']['w']), _fmt(w['extracted']['l']),
                (' @(%s,%s)um' % tuple(_fmt(v) for v in w['near_um'])) if 'near_um' in w else '')
             for w in detail.get('wl_mismatch', [])])
    section('PORTS:', ['%s: %s' % (n['port'], n['issue']) for n in detail.get('port_notes', [])])
    if detail.get('class_diff') and not (detail.get('missing_devices') or detail.get('extra_devices') or detail.get('wl_mismatch')):
        section('DEVICE CLASS COUNTS (model w l: expected vs extracted):',
                ['%s w=%s l=%s: %d vs %d' % (x['model'], _fmt(x['w']), _fmt(x['l']), x['expected'], x['extracted']) for x in detail['class_diff']])
    body = '\n'.join(L)
    legend = []
    if 'anon' in body:
        legend.append('anonN = unlabeled net of your layout')
    if '[f' in body:
        legend.append('[fK] = finger K')
    if 'w=' in body:
        legend.append('w = per-finger width')
    if legend:
        L.insert(1, '  (' + '; '.join(legend) + ')')
    return _clip(L, max_chars)


def _clip(lines, max_chars):
    text = '\n'.join(lines)
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars - 16]
    cut = cut[:cut.rfind('\n')] if '\n' in cut else cut
    return cut + '\n  ... (truncated)'


# ----------------------------------------------------------------------------
# Convenience entry points for evaluators / repair-data collectors
# ----------------------------------------------------------------------------
def analyze_verify_dir(verify_dir, task=None, reference_text=None, ports=None, subckt_ref=None, structure=None):
    """Use the files the grader leaves in <ACTUAL>/verify (extracted.spice, reference.spice, TOP.ext)."""
    vd = Path(verify_dir)
    ex = vd / 'extracted.spice'
    if not ex.is_file():
        return {'schema': SCHEMA, 'version': VERSION, 'status': 'unavailable', 'reason': 'no extracted.spice'}
    ref = reference_text
    if ref is None:
        ref = task['netlist'] if task else (vd / 'reference.spice').read_text()
    if ports is None:
        ports = task['ports'] if task else parse_spice(ref, None)[1]
    sub = subckt_ref or (task.get('subckt') if task else None) or 'TOP'
    ext_files = sorted(vd.glob('*.ext'))
    ext_text = ext_files[0].read_text() if ext_files else None
    return analyze(ex.read_text(), ref, ports, sub, ext_text, structure)


def failing_structure(round_result):
    s = (round_result or {}).get('structure') or {}
    return bool(s) and not s.get('pass', True)


def augment_feedback(feedback, verify_dir, task=None, max_chars=1800, even_if_drc_fail=False):
    """Return a NEW feedback dict = old feedback + 'LVS_detail' (text) when the structure/LVS stage
    failed.  Keys of the old feedback are untouched, so downstream code keeps working."""
    out = json.loads(json.dumps(feedback))
    rr = out.get('round_result', {})
    drc_ok = rr.get('DRC_count') == 0
    if not (failing_structure(rr) and rr.get('exec') and (drc_ok or even_if_drc_fail)):
        return out
    det = analyze_verify_dir(verify_dir, task=task, structure=rr.get('structure'))
    out['round_result']['LVS_detail'] = render_text(det, max_chars=max_chars, structure=rr.get('structure'))
    out['round_result']['LVS_detail_version'] = VERSION
    return out


# ----------------------------------------------------------------------------
# Extraction helper (tests / collectors that only have a GDS).  Same magic options
# as the grader's extraction step.
# ----------------------------------------------------------------------------
def extract_gds(gds, work, top=None, timeout=60):
    import klayout.db as k
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    ly = k.Layout()
    ly.read(str(gds))
    tops = ly.top_cells()
    assert len(tops) == 1
    t = tops[0]
    t.flatten(-1)
    flat = work / 'grading_flattened.gds'
    o = k.SaveLayoutOptions()
    o.select_cell(t.cell_index())
    ly.write(str(flat), o)
    name = t.name
    from verifier.pdk_config import get_pdk_config
    _cfg = get_pdk_config()
    (work / 'magic.tcl').write_text(f'''gds readonly true
gds flatten false
gds read {flat}
load {name}
select top cell
extract do local
extract all
ext2spice lvs
ext2spice merge none
ext2spice hierarchy off
ext2spice subcircuit top on
ext2spice format ngspice
ext2spice -o extracted.spice
quit -noprompt
''')
    p = subprocess.run([_cfg.magic_bin, '-dnull', '-noconsole', '-rcfile', str(_cfg.magic_rc), 'magic.tcl'],
                       cwd=work, capture_output=True, timeout=timeout)
    if p.returncode != 0 or not (work / 'extracted.spice').is_file():
        raise RuntimeError('magic extraction failed: ' + (p.stdout + p.stderr).decode()[-400:])
    return work


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description='Detailed LVS/structure feedback from a grader verify directory')
    ap.add_argument('verify_dir')
    ap.add_argument('--task', help='task JSON (netlist, ports, subckt); default: reference.spice in the verify dir')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--max-chars', type=int, default=1800)
    ap.add_argument('--round-dir', action='store_true', help='verify_dir is a saved round directory (FEEDBACK.json + ACTUAL/verify); write the augmented feedback to --out')
    ap.add_argument('--out', help='output path for --round-dir (never inside the input directory)')
    a = ap.parse_args(argv)
    task = json.loads(Path(a.task).read_text()) if a.task else None
    if a.round_dir:
        rd = Path(a.verify_dir).resolve()
        if not a.out or str(Path(a.out).resolve()).startswith(str(rd)):
            raise SystemExit('--out is required and must be outside the round directory (frozen inputs are never modified)')
        fb = json.loads((rd / 'FEEDBACK.json').read_text())
        new = augment_feedback(fb, rd / 'ACTUAL' / 'verify', task=task, max_chars=a.max_chars)
        Path(a.out).write_text(json.dumps(new, indent=2, ensure_ascii=False) + '\n')
        print(new['round_result'].get('LVS_detail', '(no LVS/structure failure in this round)'))
        return
    det = analyze_verify_dir(a.verify_dir, task=task)
    print(json.dumps(det, indent=1) if a.json else render_text(det, max_chars=a.max_chars))


if __name__ == '__main__':
    main()
