"""Typed, actionable exception hierarchy for TSUMIKI layout API v2.

All validation errors subclass ValueError and all routing/access errors subclass
RuntimeError so existing harnesses/callers remain compatible while gaining
structured machine-readable error details and actionable fix hints.
"""
from __future__ import annotations

import copy
from typing import Any

MAX_ERROR_MESSAGE_CHARS = 1200
MAX_ERROR_HINT_CHARS = 400
MAX_FULL_ERROR_CHARS = 1650


def short_repr(val: Any, max_len: int = 80) -> str:
    """Bounded repr() so oversized user arguments never drown out causal error lines."""
    if isinstance(val, str) and len(val) > max_len:
        return f"{val[:max_len]!r}... (len={len(val)})"
    s = repr(val)
    if len(s) > max_len:
        return f"{s[:max_len]}... (len={len(s)})"
    return s


def _cap_text(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    suffix = f"... [truncated, total {len(text)} chars]"
    keep = max(32, max_len - len(suffix))
    return text[:keep] + suffix


class LayoutV2Error(Exception):
    """Base mixin for structured API v2 errors."""

    error_code: str = "layout_v2_error"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None, hint: str | None = None):
        self.base_message = _cap_text(str(message), MAX_ERROR_MESSAGE_CHARS)
        # R2: deep-copy details so callers can never mutate internal API/binding state
        self.details = copy.deepcopy(dict(details or {}))
        self.hint = _cap_text(str(hint), MAX_ERROR_HINT_CHARS) if hint else None
        full = f"[{self.error_code}] {self.base_message}"
        if self.hint:
            full += f" Hint: {self.hint}"
        super().__init__(_cap_text(full, MAX_FULL_ERROR_CHARS))


class UnknownDeviceError(LayoutV2Error, ValueError):
    error_code = "unknown_device"


class DuplicateDeviceError(LayoutV2Error, ValueError):
    error_code = "duplicate_device"


class MissingDeviceError(LayoutV2Error, ValueError):
    error_code = "missing_device"


class UnknownTerminalError(LayoutV2Error, ValueError):
    error_code = "unknown_terminal"


class UnknownNetError(LayoutV2Error, ValueError):
    error_code = "unknown_net"


class WrongConnectionError(LayoutV2Error, ValueError):
    error_code = "wrong_connection"


class IncompatibleRowError(LayoutV2Error, ValueError):
    error_code = "incompatible_row"


class FingerCountError(LayoutV2Error, ValueError):
    error_code = "invalid_finger_count"


class ImpossibleSharingError(LayoutV2Error, ValueError):
    error_code = "impossible_diffusion_sharing"


class OffGridError(LayoutV2Error, ValueError):
    error_code = "off_grid_coordinate"


class TaskSpecOverrideError(LayoutV2Error, ValueError):
    error_code = "task_spec_override"


class DeviceOverlapError(LayoutV2Error, ValueError):
    error_code = "device_overlap"


class LegacyAPIError(LayoutV2Error, ValueError):
    error_code = "legacy_api24_syntax"


class InvalidOptionError(LayoutV2Error, ValueError):
    error_code = "invalid_option"


class RoutingError(LayoutV2Error, RuntimeError):
    error_code = "routing_or_access_failed"
