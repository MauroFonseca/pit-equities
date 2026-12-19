"""pit-equities — dados point-in-time para ações dos EUA.

API pública principal:
    from pit_equities import PitStore
    store = PitStore("data")
    store.universe_as_of("SP500", "2024-06-28")
    store.prices_as_of(["AAPL"], start="2023-01-01", as_of="2024-06-28")
    store.fundamentals_as_of("2024-06-28", cik="0000320193")
"""

from __future__ import annotations

from .store import PitStore

__version__ = "0.1.0"

__all__ = ["__version__", "PitStore"]
