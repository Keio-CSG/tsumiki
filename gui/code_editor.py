"""AST-based bidirectional editor for TSUMIKI API v1.0 build(c) programs."""
from __future__ import annotations

import ast
import re
from typing import Any


def _snap(val: float) -> float:
    return round(round(float(val) / 0.005) * 0.005, 4)


def _extract_str_list(node: ast.AST) -> list[str] | None:
    if isinstance(node, (ast.List, ast.Tuple)):
        out = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                out.append(elt.value)
            else:
                return None
        return out
    return None


def _is_c_call(node: ast.AST, method: str) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "c"
        and node.func.attr == method
    )


def _find_target_call(tree: ast.AST, units: list[str], method: str | None = None) -> tuple[ast.Call, str] | None:
    """Find the c.place / c.row / c.external_pin call matching units or pin net."""
    target_set = set(units)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if (method in (None, "place")) and _is_c_call(node, "place"):
            arg0 = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "device_id"), None)
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value in target_set:
                return node, "place"
        if (method in (None, "row")) and _is_c_call(node, "row"):
            arg0 = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "devices"), None)
            devs = _extract_str_list(arg0) if arg0 is not None else None
            if devs and (set(devs) == target_set or (len(units) == 1 and units[0] in devs)):
                return node, "row"
        if method == "external_pin" and _is_c_call(node, "external_pin"):
            arg0 = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "net"), None)
            if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str) and arg0.value in target_set:
                return node, "external_pin"
    return None


def _expr_offset_str(src_seg: str, delta: float) -> str:
    """Adjust an existing coordinate expression string by delta cleanly without nesting c.snap."""
    s = src_seg.strip()
    delta = _snap(delta)
    if delta == 0:
        return s

    # 1. Pure numeric literal
    try:
        val = float(ast.literal_eval(s))
        return str(_snap(val + delta))
    except Exception:
        pass

    # 2. Unwrap outer c.snap(...) if present
    inner = s
    if inner.startswith("c.snap(") and inner.endswith(")"):
        inner = inner[len("c.snap("):-1].strip()

    # 3. Fold trailing numeric +/- constant (e.g. "(expr) + 1.0" or "by0 + 0.5")
    m = re.match(r"^(.*?)\s*([+-])\s*(\d+(?:\.\d+)?)\s*$", inner)
    if m:
        base_expr = m.group(1).strip()
        existing = float(m.group(3)) * (1.0 if m.group(2) == "+" else -1.0)
        combined = _snap(existing + delta)
        if combined == 0:
            # Strip redundant outer parens if we added them
            if base_expr.startswith("(") and base_expr.endswith(")"):
                cand = base_expr[1:-1].strip()
                try:
                    ast.parse(cand, mode="eval")
                    base_expr = cand
                except SyntaxError:
                    pass
            return f"c.snap({base_expr})"
        sign = "+" if combined > 0 else "-"
        return f"c.snap({base_expr} {sign} {abs(combined)})"

    sign = "+" if delta > 0 else "-"
    # Wrap bare expressions containing lower-precedence ops if needed
    need_parens = any(op in inner for op in (" + ", " - ")) and not (inner.startswith("(") and inner.endswith(")"))
    base = f"({inner})" if need_parens else inner
    return f"c.snap({base} {sign} {abs(delta)})"


def _replace_source_ranges(code: str, edits: list[tuple[int, int, str]]) -> str:
    out = code
    for start, end, repl in sorted(edits, key=lambda e: e[0], reverse=True):
        out = out[:start] + repl + out[end:]
    return out


def _line_col_to_char_map(code: str) -> list[int]:
    starts = [0]
    for i, ch in enumerate(code):
        if ch == "\n":
            starts.append(i + 1)
    return starts


def _node_span(node: ast.AST, line_starts: list[int], code: str) -> tuple[int, int]:
    def to_char(lineno: int, col_byte: int) -> int:
        line_start_char = line_starts[lineno - 1]
        line_end = code.find("\n", line_start_char)
        if line_end == -1:
            line_end = len(code)
        line_str = code[line_start_char:line_end]
        prefix = line_str.encode("utf-8")[:col_byte].decode("utf-8", errors="ignore")
        return line_start_char + len(prefix)

    return to_char(node.lineno, node.col_offset), to_char(node.end_lineno, node.end_col_offset)


def _update_call_kwargs(
    code: str,
    call: ast.Call,
    positional_map: dict[int, str],
    updates: dict[str, str],
) -> str:
    line_starts = _line_col_to_char_map(code)
    edits: list[tuple[int, int, str]] = []
    handled: set[str] = set()

    for idx, kw_name in positional_map.items():
        if kw_name in updates and idx < len(call.args):
            s, e = _node_span(call.args[idx], line_starts, code)
            edits.append((s, e, updates[kw_name]))
            handled.add(kw_name)

    for kw in call.keywords:
        if kw.arg in updates:
            s, e = _node_span(kw.value, line_starts, code)
            edits.append((s, e, updates[kw.arg]))
            handled.add(kw.arg)

    missing = [(k, v) for k, v in updates.items() if k not in handled]
    if missing:
        _, call_end = _node_span(call, line_starts, code)
        close_idx = code.rfind(")", 0, call_end)
        if close_idx != -1:
            has_any_arg = bool(call.args or call.keywords)
            prefix = ", " if has_any_arg else ""
            before_close = code[:close_idx].rstrip()
            if before_close.endswith(","):
                prefix = " "
            ins = prefix + ", ".join(f"{k}={v}" for k, v in missing)
            edits.append((close_idx, close_idx, ins))

    return _replace_source_ranges(code, edits)


def move_placed_item(code: str, units: list[str], dx: float, dy: float, *, kind: str = "device") -> dict[str, Any]:
    """Shift a placed device/row/pin in build(c) by (dx, dy) um."""
    dx_s = _snap(dx)
    dy_s = _snap(dy)
    if dx_s == 0 and dy_s == 0:
        return {"ok": True, "code": code, "changed": False}

    tree = ast.parse(code)
    method = "external_pin" if kind == "pin" else None
    found = _find_target_call(tree, units, method=method)
    if found is None:
        return {
            "ok": False,
            "error": f"Direct c.place/c.row/c.external_pin call not found for {units} (possibly inside a loop).",
        }
    call, call_kind = found
    line_starts = _line_col_to_char_map(code)

    def _get_arg_expr(pos_idx: int, kw_name: str) -> str | None:
        if pos_idx < len(call.args):
            s, e = _node_span(call.args[pos_idx], line_starts, code)
            return code[s:e]
        for kw in call.keywords:
            if kw.arg == kw_name:
                s, e = _node_span(kw.value, line_starts, code)
                return code[s:e]
        return None

    x_expr = _get_arg_expr(1, "x") or "0"
    y_expr = _get_arg_expr(2, "y") or "0"
    updates: dict[str, str] = {}
    if dx_s != 0:
        updates["x"] = _expr_offset_str(x_expr, dx_s)
    if dy_s != 0:
        updates["y"] = _expr_offset_str(y_expr, dy_s)

    new_code = _update_call_kwargs(code, call, {1: "x", 2: "y"}, updates)
    return {"ok": True, "code": new_code, "changed": True, "call_kind": call_kind}


def transform_placed_item(code: str, units: list[str], op: str) -> dict[str, Any]:
    """Apply rotation / mirror / flip / guard toggle on a c.place / c.row call."""
    tree = ast.parse(code)
    found = _find_target_call(tree, units)
    if found is None:
        return {
            "ok": False,
            "error": f"Direct c.place/c.row call not found for {units}.",
        }
    call, _ = found
    line_starts = _line_col_to_char_map(code)

    def _read_kw(name: str, default: Any) -> Any:
        for kw in call.keywords:
            if kw.arg == name:
                s, e = _node_span(kw.value, line_starts, code)
                try:
                    return ast.literal_eval(code[s:e])
                except Exception:
                    return default
        return default

    updates: dict[str, str] = {}
    if op == "rotate_cw":
        cur = int(_read_kw("rotation", 0))
        updates["rotation"] = str((cur - 90) % 360)
    elif op == "rotate_ccw":
        cur = int(_read_kw("rotation", 0))
        updates["rotation"] = str((cur + 90) % 360)
    elif op == "toggle_mirror":
        cur = bool(_read_kw("mirror", False))
        updates["mirror"] = "False" if cur else "True"
    elif op == "toggle_flip":
        cur = bool(_read_kw("flip", False))
        updates["flip"] = "False" if cur else "True"
    elif op == "toggle_guard":
        cur = bool(_read_kw("guard", True))
        updates["guard"] = "False" if cur else "True"
    else:
        return {"ok": False, "error": f"Unknown transform op: {op}"}

    new_code = _update_call_kwargs(code, call, {1: "x", 2: "y"}, updates)
    return {"ok": True, "code": new_code, "changed": True}


def set_item_props(code: str, units: list[str], props: dict[str, Any]) -> dict[str, Any]:
    """Directly set x/y/rotation/mirror/flip/guard on a c.place or c.row call."""
    tree = ast.parse(code)
    found = _find_target_call(tree, units)
    if found is None:
        return {"ok": False, "error": f"Direct c.place/c.row call not found for {units}."}
    call, _ = found
    updates: dict[str, str] = {}
    if "x" in props and props["x"] is not None:
        updates["x"] = str(_snap(float(props["x"])))
    if "y" in props and props["y"] is not None:
        updates["y"] = str(_snap(float(props["y"])))
    if "rotation" in props and props["rotation"] is not None:
        updates["rotation"] = str(int(props["rotation"]) % 360)
    if "mirror" in props and props["mirror"] is not None:
        updates["mirror"] = "True" if bool(props["mirror"]) else "False"
    if "flip" in props and props["flip"] is not None:
        updates["flip"] = "True" if bool(props["flip"]) else "False"
    if "guard" in props and props["guard"] is not None:
        updates["guard"] = "True" if bool(props["guard"]) else "False"
    if not updates:
        return {"ok": True, "code": code, "changed": False}
    new_code = _update_call_kwargs(code, call, {1: "x", 2: "y"}, updates)
    return {"ok": True, "code": new_code, "changed": True}


def add_layout_directive(code: str, kind: str, params: dict[str, Any]) -> dict[str, Any]:
    """Append a high-level TSUMIKI API v1.0 directive (power_ring / diff_pair / shield_net) inside build(c)."""
    if "def build(" not in code:
        return {"ok": False, "error": "No `def build(c):` found in code."}
    if kind == "power_ring":
        vdd = params.get("vdd", "VDD")
        vss = params.get("vss", "VSS")
        width = _snap(float(params.get("width", 1.2)))
        stmt = f"    c.power_ring(vdd={vdd!r}, vss={vss!r}, width={width}, margin=0.9, via_size=1.0)"
    elif kind == "diff_pair":
        a = params.get("net_p", "")
        b = params.get("net_n", "")
        if not a or not b or a == b:
            return {"ok": False, "error": "Select two distinct net names for diff_pair."}
        stmt = f"    c.diff_pair({a!r}, {b!r})"
    elif kind == "shield_net":
        net = params.get("net", "")
        shield = params.get("shield", "VSS")
        if not net:
            return {"ok": False, "error": "Select a net name for shield_net."}
        stmt = f"    c.shield_net({net!r}, shield={shield!r})"
    else:
        return {"ok": False, "error": f"Unknown directive kind: {kind!r}"}
    new_code = code.rstrip() + "\n" + stmt + "\n"
    return {"ok": True, "code": new_code, "changed": True}
