"""TSUMIKI API v1.0 Example: 5T Differential SKY130 1.8V OTA.

Task: `pex_ota_5t_diff` from `benchmarks/rc_pex_20.json`
"""


def build(c):
    # NMOS domain: bias mirror + interdigitated differential input pair
    r_bias = c.row(["XM_b0", "XM_tail"], 0.0, 0.0, guard=False, anchor="ll")
    x_in, y_in = c.align_block([r_bias], side="top", gap=1.2)
    r_in = c.row(["XM_in_p", "XM_in_n"], x_in, y_in, guard=False, anchor="ll")
    g_n = c.shared_guard("nfet", "VSS", [r_bias, r_in], margin=0.6)

    # PMOS domain: interdigitated current-mirror load
    x_p, y_p = c.align_block([g_n], side="top", gap=2.6, align="min")
    r_ld = c.row(
        ["XM_ld_p", "XM_ld_n", "XM_ld_n", "XM_ld_p", "XM_ld_p", "XM_ld_n", "XM_ld_n", "XM_ld_p"],
        x_p,
        y_p,
        guard=False,
        anchor="ll",
    )
    c.shared_guard("pfet", "VDD", [r_ld], margin=0.6)

    # Symmetric input routing & macro power rails
    c.diff_pair("INP", "INN")
    c.power_ring("VDD", "VSS", width=1.2, margin=0.9, via_size=1.0)
