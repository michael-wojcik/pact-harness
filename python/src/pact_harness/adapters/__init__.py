"""Platform adapters: the only platform-specific code in the harness."""

from __future__ import annotations

from .base import AdapterContext, LegacyFrame, PlatformAdapter
from .registry import (
    ADAPTER_ALIASES,
    NotImplementedAdapterError,
    available_adapters,
    detect_adapter,
    get_adapter,
    normalize_adapter_id,
)

__all__ = [
    "ADAPTER_ALIASES",
    "AdapterContext",
    "LegacyFrame",
    "NotImplementedAdapterError",
    "PlatformAdapter",
    "available_adapters",
    "detect_adapter",
    "get_adapter",
    "normalize_adapter_id",
]
