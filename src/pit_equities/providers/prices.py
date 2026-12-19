"""Normalização de arquivos de preços (longo ou largo) para importação local."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Union

import pandas as pd

_ALIASES = {
    "date": "date", "data": "date",
    "ticker": "ticker", "symbol": "ticker", "ticker_symbol": "ticker",
    "open": "open", "high": "high", "low": "low", "close": "close",
    "adj_close": "adj_close", "adjclose": "adj_close", "adj close": "adj_close",
    "volume": "volume", "vol": "volume",
    "dividends": "dividends", "div": "dividends",
    "stock_splits": "stock_splits", "splits": "stock_splits",
}


def read_prices_file(path: Union[str, Path], wide: bool = False,
                     source: Optional[str] = None) -> pd.DataFrame:
    """Lê CSV/Parquet de preços.

    - formato longo: colunas date/ticker/close (+open/high/low/adj_close/volume...);
    - formato largo (`wide=True`): CSV com índice de datas e colunas por ticker.
    """
    p = Path(path)
    if p.suffix.lower() == ".parquet":
        df = pd.read_parquet(p)
    elif p.suffix.lower() in (".pkl", ".pickle"):
        df = pd.read_pickle(p)
    else:
        df = pd.read_csv(p, parse_dates=True, index_col=0) if wide else pd.read_csv(p)
    src = source or p.stem
    if wide:
        if not isinstance(df.index, pd.DatetimeIndex):
            df.index = pd.to_datetime(df.index, errors="coerce")
        df = df.dropna(how="all").stack().rename("close").reset_index()
        df.columns = ["date", "ticker", "close"]
        if "adj_close" not in df.columns:
            df["adj_close"] = df["close"]
    else:
        rename = {}
        for col in df.columns:
            key = str(col).strip().lower()
            if key in _ALIASES:
                rename[col] = _ALIASES[key]
        df = df.rename(columns=rename)
        if "ticker" not in df or "date" not in df or "close" not in df:
            raise ValueError("preços longos precisam de colunas date, ticker e close")
        if "adj_close" not in df:
            df["adj_close"] = df["close"]
    df = df.copy()
    df["ticker"] = df["ticker"].astype(str).str.upper().str.strip()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df[df["date"].notna()]
    df["source"] = source or src
    return df.reset_index(drop=True)
