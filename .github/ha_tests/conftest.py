"""Compatibility helpers for the Home Assistant matrix tests.

The shared test plugin still patches the legacy habluetooth recovery seam.
Current habluetooth releases removed that symbol, so provide a no-op seam
before the contract tests import their patch targets.
"""

from importlib import import_module


try:
    _habluetooth_util = import_module("habluetooth.util")
except ImportError:
    _habluetooth_util = None

if _habluetooth_util is not None and not hasattr(_habluetooth_util, "recover_adapter"):

    async def _recover_adapter_compat(*_args: object, **_kwargs: object) -> None:
        return None

    _habluetooth_util.recover_adapter = _recover_adapter_compat
