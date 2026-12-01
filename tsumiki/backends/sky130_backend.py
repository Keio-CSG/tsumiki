"""Open SKY130 PDK backend for TSUMIKI API v1.0.

Wraps the unmodified, hash-pinned, vendored SKY130 native PCell generator
(`backends/vendor/sky130_native/native.py`) and physical pin graph (`pins.py`)
without reimplementing any PDK cell masks.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

from .base import PDKBackend

_DEFAULT_TECH = Path(__file__).with_name("sky130_tech.json")
_VENDOR_DIR = Path(__file__).with_name("vendor") / "sky130_native"
_PROVENANCE_PATH = _VENDOR_DIR / "PROVENANCE.json"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _expected_vendor_meta() -> dict[str, dict[str, Any]]:
    if _PROVENANCE_PATH.is_file():
        meta = json.loads(_PROVENANCE_PATH.read_text(encoding="utf-8"))
        return {name: dict(info) for name, info in meta.get("files", {}).items()}
    return {
        "native.py": {"sha256": "a8cfaf86951285cbbc6fccb89cee4085d5b9a776b647c78a9f6364eab71aee1d", "bytes": 3708},
        "pins.py": {"sha256": "54b509c5e516d43d902250290a133ec4c5838ed2bea9989096e0eb2e6e728cfc", "bytes": 3444},
    }


def _short_val(val: Any, max_len: int = 64) -> str:
    if isinstance(val, str) and len(val) > max_len:
        return f"{val[:max_len]!r}... (len={len(val)})"
    s = repr(val)
    if len(s) > max_len:
        return f"{s[:max_len]}... (len={len(s)})"
    return s


def _verify_native_dir(native_dir: Path) -> None:
    expected = _expected_vendor_meta()
    for fname, info in expected.items():
        fp = native_dir / fname
        if not fp.is_file():
            raise RuntimeError(f"Missing pinned SKY130 runtime file: {fp}")
        raw = fp.read_bytes()
        got_sha = hashlib.sha256(raw).hexdigest()
        want_sha = str(info["sha256"])
        if got_sha != want_sha:
            raise RuntimeError(
                f"SHA-256 mismatch for SKY130 runtime file {fp}: expected {want_sha}, got {got_sha}."
            )
        if "bytes" in info and len(raw) != int(info["bytes"]):
            raise RuntimeError(
                f"Byte-size mismatch for SKY130 runtime file {fp}: expected {info['bytes']}, got {len(raw)}."
            )


def _load_verified_module(module_name: str, file_path: Path):
    resolved = file_path.resolve()
    existing = sys.modules.get(module_name)
    if existing is not None:
        existing_file = getattr(existing, "__file__", None)
        if existing_file and Path(existing_file).resolve() == resolved:
            return existing
        # Verify hash match even if loaded from another mount path (e.g., /api vs vendored copy)
        if existing_file and Path(existing_file).is_file() and _sha256_file(Path(existing_file)) == _sha256_file(resolved):
            return existing
    spec = importlib.util.spec_from_file_location(module_name, str(resolved))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load SKY130 runtime module {module_name} from {resolved}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _locate_native_api_dir() -> Path:
    """Locate hash-pinned native.py/pins.py from sandbox mount or vendored copy."""
    env_dir = os.environ.get("TSUMIKI_SKY130_NATIVE_DIR")
    if env_dir:
        p = Path(env_dir)
        if (p / "native.py").is_file() and (p / "pins.py").is_file():
            return p
    sandbox_api = Path("/api")
    if (sandbox_api / "native.py").is_file() and (sandbox_api / "pins.py").is_file():
        return sandbox_api
    if (_VENDOR_DIR / "native.py").is_file() and (_VENDOR_DIR / "pins.py").is_file():
        return _VENDOR_DIR
    raise RuntimeError(
        "Cannot locate vendored SKY130 native.py/pins.py. "
        f"Expected under {_VENDOR_DIR} or TSUMIKI_SKY130_NATIVE_DIR."
    )


class Sky130Backend(PDKBackend):
    """SKY130A backend driven by sky130_tech.json + unmodified vendored PDK PCells."""

    def __init__(self, tech_path: str | Path | None = None, native_dir: str | Path | None = None):
        self._tech_path = Path(tech_path) if tech_path else _DEFAULT_TECH
        self._tech: dict[str, Any] = json.loads(self._tech_path.read_text(encoding="utf-8"))
        self._native_dir = Path(native_dir) if native_dir else _locate_native_api_dir()
        self._native = None
        self._pins_mod = None
        self._extra_len_cache: float | None = None

    def _ensure_native(self):
        if self._native is None:
            _verify_native_dir(self._native_dir)
            if not os.environ.get("PDKPATH") and os.environ.get("PDK_ROOT"):
                pdk_name = os.environ.get("PDK", "sky130A")
                os.environ["PDKPATH"] = str(Path(os.environ["PDK_ROOT"]) / pdk_name)
            if str(self._native_dir) not in sys.path:
                sys.path.insert(0, str(self._native_dir))
            self._native = _load_verified_module("native", self._native_dir / "native.py")
            self._pins_mod = _load_verified_module("pins", self._native_dir / "pins.py")

    @property
    def name(self) -> str:
        return str(self._tech["name"])

    @property
    def tech(self) -> dict[str, Any]:
        return copy.deepcopy(self._tech)

    @property
    def tech_path(self) -> Path:
        return self._tech_path

    @property
    def native_dir(self) -> Path:
        return self._native_dir

    @property
    def dbu_um(self) -> float:
        return float(self._tech["dbu_um"])

    @property
    def grid_um(self) -> float:
        return float(self._tech["grid_um"])

    @property
    def coord_limit_um(self) -> float:
        return float(self._tech["coord_limit_um"])

    def metal_gds_layer(self, level: int) -> tuple[int, int]:
        key = f"m{int(level)}"
        pair = self._tech["layers"][key]
        return (int(pair[0]), int(pair[1]))

    def pin_label_gds_layer(self, level: int) -> tuple[int, int]:
        base = int(self._tech["layers"]["metal_base_layer"])
        dt = int(self._tech["layers"]["pin_label_datatype"])
        return (base + int(level), dt)

    def make_pcell(self, pcell_name: str, params: dict[str, Any]) -> tuple[Any, Any]:
        self._ensure_native()
        return self._native.make(pcell_name, params)

    def pcell_schema(self, pcell_name: str) -> list[dict[str, Any]]:
        self._ensure_native()
        return self._native.schema(pcell_name)

    def res_extra_len_um(self) -> float:
        if self._extra_len_cache is None:
            self._ensure_native()
            try:
                from cells.res_poly_child import EXTRA_LEN

                self._extra_len_cache = float(EXTRA_LEN)
            except Exception:
                self._extra_len_cache = float(self._tech["device_bindings"]["res"]["extra_len_um"])
        return self._extra_len_cache

    def allowed_row_options(self) -> set[str]:
        return set(self._tech["device_bindings"]["nfet"]["layout_options"])

    def allowed_device_options(self, kind: str) -> set[str]:
        binding = self._tech["device_bindings"].get(kind)
        if not binding:
            return set()
        return set(binding.get("layout_options", []))

    def validate_option_values(self, kind: str, opts: dict[str, Any]) -> None:
        """Validate PCell layout option types and value ranges from sky130_tech.json (F3)."""
        constraints = self._tech.get("option_constraints", {})
        for key, val in opts.items():
            rule = constraints.get(key)
            if rule is None:
                continue
            rtype = rule["type"]
            if rtype == "choice":
                choices = rule["choices"]
                if val is None and rule.get("allow_none"):
                    continue
                if not isinstance(val, str) or val not in choices:
                    raise ValueError(
                        f"Invalid option {key}={_short_val(val)}; expected one of {choices}."
                    )
            elif rtype == "float":
                if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                    raise ValueError(
                        f"Option {key} must be a finite number in [{rule['min']}, {rule['max']}], got {_short_val(val)}."
                    )
                if not (float(rule["min"]) <= float(val) <= float(rule["max"])):
                    raise ValueError(
                        f"Option {key}={_short_val(val)} is out of valid range [{rule['min']}, {rule['max']}] um."
                    )
            elif rtype == "int":
                if val is None and rule.get("allow_none"):
                    continue
                if isinstance(val, bool) or not isinstance(val, int):
                    raise ValueError(
                        f"Option {key} must be an integer in [{rule['min']}, {rule['max']}], got {_short_val(val)}."
                    )
                if not (int(rule["min"]) <= val <= int(rule["max"])):
                    raise ValueError(
                        f"Option {key}={_short_val(val)} is out of valid range [{rule['min']}, {rule['max']}]."
                    )
            elif rtype == "bool_or_01":
                if not (isinstance(val, bool) or (isinstance(val, int) and val in (0, 1))):
                    raise ValueError(
                        f"Option {key} must be a bool or 0/1, got {_short_val(val)}."
                    )
            elif rtype == "str":
                max_l = int(rule.get("max_len", 256))
                if not isinstance(val, str) or len(val) > max_l:
                    raise ValueError(
                        f"Option {key} must be a string of length <= {max_l}, got {_short_val(val)}."
                    )
        # Cross-check inter_sd_l minimum when contacts between fingers are enabled (default=1)
        if "inter_sd_l" in opts:
            con_bet = opts.get("con_bet_fin", 1)
            min_isd = 0.3 if con_bet else 0.21
            if float(opts["inter_sd_l"]) < min_isd - 1e-9:
                raise ValueError(
                    f"Option inter_sd_l={_short_val(opts['inter_sd_l'])} is below minimum {min_isd} um "
                    f"(con_bet_fin={con_bet})."
                )

    def _snap(self, v: float) -> float:
        g = self.grid_um
        return round(round(v / g) * g, 6)

    @staticmethod
    def auto_sd_con_col(w_um: float, nf: int) -> int:
        """Auto-scale outer S/D contact columns for wide high-current FETs (TSUMIKI API v1.0)."""
        w_total = float(w_um) * int(nf)
        if w_total >= 48.0 - 1e-9:
            return 3
        if w_total >= 20.0 - 1e-9:
            return 2
        return 1

    def map_device_to_pcell(
        self,
        spec: dict[str, Any],
        *,
        nf_override: int | None = None,
        guard: bool = True,
        options: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        kind = spec["kind"]
        opts = dict(options or {})
        binding = self._tech["device_bindings"].get(kind)
        if binding is None:
            raise ValueError(
                f"Unsupported device kind {kind!r} for backend {self.name!r}. "
                f"Supported kinds: {sorted(self._tech['device_bindings'])}."
            )
        qualified = binding.get("qualified_models", [])
        model = spec.get("model", "")
        if qualified and model not in qualified:
            raise ValueError(
                f"Unsupported {kind!r} model {model!r} for backend {self.name!r}; "
                f"qualified models: {qualified}."
            )
        self.validate_option_values(kind, opts)
        if opts.get("sd_con_col") is None:
            opts.pop("sd_con_col", None)
        pcell_name = binding["pcell"]
        if kind in ("nfet", "pfet"):
            nf = int(nf_override if nf_override is not None else spec.get("nf", 1))
            defaults = binding.get("defaults", {})
            params: dict[str, Any] = {
                "type": model,
                "w": float(spec["w"]),
                "l": float(spec["l"]),
                "nf": nf,
                "bulk": "guard ring" if guard else "None",
                "gate_con_pos": defaults.get("gate_con_pos", "alternating"),
                "interdig": defaults.get("interdig", False),
                "grw": float(defaults.get("grw", self._tech["guard_rules"]["default_grw_um"])),
            }
            if "sd_con_col" not in opts:
                auto_scc = self.auto_sd_con_col(float(spec["w"]), nf)
                if auto_scc > 1:
                    params["sd_con_col"] = auto_scc
            params.update(opts)
            if params.get("bulk") is None:
                params["bulk"] = "None"
            return pcell_name, params
        if kind == "mim":
            params = {"w": float(spec["w"]), "l": float(spec["l"])}
            mapped_type = binding.get("spice_to_pcell_type", {}).get(model)
            if not mapped_type:
                raise ValueError(
                    f"Unsupported MIM capacitor model {model!r}; qualified models: {qualified}."
                )
            # Omit default MIM1 type to match API24 exact default cache/key behavior
            if mapped_type != "sky130_fd_pr__model__cap_mim":
                params["type"] = mapped_type
            params.update(opts)
            return pcell_name, params
        if kind == "res":
            if "__res_high_po_" not in model and "__res_xhigh_po_" not in model:
                raise ValueError(
                    f"Unsupported poly resistor model {model!r}; qualified models: {qualified}."
                )
            extra = self.res_extra_len_um()
            gr_val = opts.pop("gr", 1 if guard else 0)
            gr_int = 1 if gr_val else 0
            params = {
                "type": model,
                "len": self._snap(float(spec["l"]) - extra),
                "w": float(spec["w"]),
                "gr": gr_int,
            }
            params.update(opts)
            return pcell_name, params
        raise ValueError(f"Unhandled device kind {kind!r}")

    def discover_pins(self, src_layout: Any, cell: Any, pcell_name: str) -> tuple[Any, dict[str, int]]:
        self._ensure_native()
        graph = self._pins_mod.PinGraph(src_layout, cell)
        roots = graph.fet_pins() if pcell_name in ("nfet", "pfet") else graph.all_metal_pins()
        if pcell_name == "guard_ring_gen":
            roots = {"B": next(iter(roots.values()))} if roots else {"B": graph.root(graph.by["li"][0])}
        elif pcell_name in ("mim_cap", "cap_vpp", "cap_var", "res_poly", "res_diff", "res_metal"):
            taproots = {graph.root(i) for i in graph.by["tap"]}
            bodyroots = set(roots.values()) & taproots
            ends = [r for r in roots.values() if r not in bodyroots]
            if len(ends) == 2:
                roots = {
                    "P": ends[0],
                    "N": ends[1],
                    **({"B": next(iter(bodyroots))} if len(bodyroots) == 1 else {}),
                }
            elif pcell_name in ("mim_cap", "res_poly"):
                raise ValueError(
                    f"Physical pin discovery for {pcell_name!r} expected 2 distinct signal terminals, "
                    f"found {len(ends)} (raw roots: {sorted(roots)})."
                )
        elif pcell_name in ("n_diode", "p_diode"):
            dr = {graph.root(i) for i in graph.by["diff"]}
            tapset = {graph.root(i) for i in graph.by["tap"]}
            ends = set(roots.values())
            pr = ends & (tapset if pcell_name == "n_diode" else dr)
            nr = ends & (dr if pcell_name == "n_diode" else tapset)
            if pr and nr:
                roots = {"P": next(iter(pr)), "N": next(iter(nr))}
        elif pcell_name == "pnp_bjt":
            roots = {{"Base": "B", "Collector": "C", "Emitter": "E"}.get(n, n): r for n, r in roots.items()}
        return graph, roots

    def via_pcell_params(
        self, lo: int, hi: int, size_um: float | tuple[float, float] | None = None
    ) -> dict[str, Any]:
        lm = self._tech["lower_metal"]
        if size_um is not None:
            if isinstance(size_um, (tuple, list)):
                l_val, w_val = float(size_um[0]), float(size_um[1])
            else:
                l_val = w_val = float(size_um)
        elif (lo, hi) == (1, 2):
            l_val, w_val = lm["via12_size_um"]
        elif (lo, hi) == (2, 3):
            l_val, w_val = lm["via23_size_um"]
        else:
            l_val, w_val = lm["via34_size_um"]
        return {
            "l": float(l_val),
            "w": float(w_val),
            "start_layer": "li" if lo == 0 else f"metal{lo}",
            "end_layer": f"metal{hi}",
        }

    def shared_guard_params(
        self,
        kind: str,
        width_um: float,
        height_um: float,
        grw_um: float,
    ) -> tuple[str, dict[str, Any], dict[str, Any]]:
        gr = self._tech["guard_rules"]
        if kind not in ("nfet", "pfet"):
            raise ValueError(f"shared_guard kind must be 'nfet' or 'pfet', got {kind!r}")
        params = {
            "in_w": self._snap(width_um),
            "in_l": self._snap(height_um),
            "grw": float(grw_um),
            "con_lev": gr["guard_contact_level"],
            "implant_type": gr["nfet_implant"] if kind == "nfet" else gr["pfet_implant"],
        }
        well_ext = {}
        if kind == "pfet":
            nw = self._tech["layers"]["nwell"]
            well_ext = {"layer": (int(nw[0]), int(nw[1])), "extension_um": float(gr["pfet_nwell_ext_um"])}
        return "guard_ring_gen", params, well_ext
