"""Backward-compatibility converter from API24 programs to API v2 typed programs."""
from .api24_to_v2 import ConversionResult, convert_api24_to_v2

__all__ = ["ConversionResult", "convert_api24_to_v2"]
