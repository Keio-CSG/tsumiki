"""PDK-agnostic backend interface for TSUMIKI layout API v2 (§16)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class PDKBackend(ABC):
    """Abstract interface separating process-specific PDK data/PCells from core API logic."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Process identifier (e.g. 'sky130A')."""

    @property
    @abstractmethod
    def tech(self) -> dict[str, Any]:
        """Immutable tech description dictionary loaded from backend tech JSON."""

    @property
    @abstractmethod
    def dbu_um(self) -> float:
        """Database unit in micrometres."""

    @property
    @abstractmethod
    def grid_um(self) -> float:
        """Manufacturing grid in micrometres."""

    @property
    @abstractmethod
    def coord_limit_um(self) -> float:
        """Maximum allowed absolute coordinate in micrometres."""

    @abstractmethod
    def metal_gds_layer(self, level: int) -> tuple[int, int]:
        """Return (layer, datatype) for metal drawing level (1..5)."""

    @abstractmethod
    def pin_label_gds_layer(self, level: int) -> tuple[int, int]:
        """Return (layer, datatype) for top-level pin label on metal/local level."""

    @abstractmethod
    def make_pcell(self, pcell_name: str, params: dict[str, Any]) -> tuple[Any, Any]:
        """Instantiate an unmodified PDK PCell, returning (klayout.Layout, top_cell)."""

    @abstractmethod
    def pcell_schema(self, pcell_name: str) -> list[dict[str, Any]]:
        """Return native parameter descriptors for a PDK PCell."""

    @abstractmethod
    def map_device_to_pcell(
        self,
        spec: dict[str, Any],
        *,
        nf_override: int | None = None,
        guard: bool = True,
        options: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Map a logical task device spec + layout options to (pcell_name, native_params)."""

    @abstractmethod
    def discover_pins(self, src_layout: Any, cell: Any, pcell_name: str) -> tuple[Any, dict[str, int]]:
        """Run physical pin discovery on an instantiated PCell; returns (PinGraph, root_map)."""

    @abstractmethod
    def allowed_row_options(self) -> set[str]:
        """Return layout-only options allowed on FET rows (never electrical overrides)."""

    @abstractmethod
    def allowed_device_options(self, kind: str) -> set[str]:
        """Return layout-only options allowed on a given logical device kind."""

    @abstractmethod
    def via_pcell_params(self, lo: int, hi: int) -> dict[str, Any]:
        """Return native PCell parameters for a via stack between layers lo and hi."""

    @abstractmethod
    def shared_guard_params(
        self,
        kind: str,
        width_um: float,
        height_um: float,
        grw_um: float,
    ) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """Return (pcell_name, native_params, well_extension_spec) for a shared guard ring."""
