"""TSUMIKI API v1.0 Example: Two-Stage Miller-Compensated SKY130 1.8V OTA.

Task: `pex_ota_2stage_miller` from `benchmarks/rc_pex_20.json`
Features demonstrated:
- Interdigitated shared-diffusion differential input pair (`XM_in_p`, `XM_in_n`)
- Shared-diffusion current-mirror load (`XM_ld_p`, `XM_ld_n`) and bias mirror (`XM_b0`, `XM_tail`)
- Shared N+/P+ guard rings (`c.shared_guard`) separating NMOS and PMOS well domains
- Block-relative floorplanning (`c.align_block`) for active stages + nulling resistor + MIM Miller cap
- Wide power rails & multi-cut vias (`c.power_ring`), matched differential routing (`c.diff_pair`),
  and sensitive-node shielding (`c.shield_net`)
"""


def build(c):
    # Stage 1 NMOS: bias mirror (bottom row) + common-centroid differential pair (top row)
    r_bias = c.row(["XM_b0", "XM_tail"], 0.0, 0.0, guard=False, anchor="ll")
    x_in, y_in = c.align_block([r_bias], side="top", gap=1.2)
    r_in = c.row(["XM_in_p", "XM_in_n"], x_in, y_in, guard=False, anchor="ll")
    x_s2n, y_s2n = c.align_block([r_bias, r_in], side="right", gap=1.2, align="min")
    d_s2n = c.place("XM_s2_n", x_s2n, y_s2n, guard=False, anchor="ll")
    g_n = c.shared_guard("nfet", "VSS", [r_bias, r_in, d_s2n], margin=0.6)

    # Stage 1 & 2 PMOS above NMOS domain with clean N-well separation
    x_p, y_p = c.align_block([g_n], side="top", gap=2.6, align="min")
    r_ld = c.row(
        ["XM_ld_p", "XM_ld_n", "XM_ld_n", "XM_ld_p", "XM_ld_p", "XM_ld_n", "XM_ld_n", "XM_ld_p"],
        x_p,
        y_p,
        guard=False,
        anchor="ll",
    )
    x_s2p, y_s2p = c.align_block([r_ld], side="right", gap=1.2, align="min")
    d_s2p = c.place("XM_s2_p", x_s2p, y_s2p, guard=False, anchor="ll")
    g_p = c.shared_guard("pfet", "VDD", [r_ld, d_s2p], margin=0.6)

    # Compensation network: nulling poly resistor + MIM Miller capacitor to the right
    x_rz, y_rz = c.align_block([g_n, g_p], side="right", gap=1.8, align="min")
    d_rz = c.place("XR_z", x_rz, y_rz, guard=True, anchor="ll")
    x_cm, y_cm = c.align_block([d_rz], side="right", gap=1.8, align="min")
    c.place("XC_m", x_cm, y_cm, guard=False, anchor="ll")

    # Analog-aware routing & macro power delivery
    c.diff_pair("INP", "INN")
    c.shield_net("N1", shield="VSS")
    c.power_ring("VDD", "VSS", width=1.2, margin=0.9, via_size=1.0)
