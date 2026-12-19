"""Parsers de históricos de constituintes de índice -> intervalos [valid_from, valid_to)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import pandas as pd


def _split_symbols(value: Any) -> List[str]:
    if value is None:
        return []
    text = str(value).strip()
    if not text:
        return []
    return [s.strip().upper() for s in re.split(r"[,\s;]+", text) if s.strip()]


def coiltrade_intervals(data: Dict[str, Any], start_date: Optional[str] = None,
                        snapshot_date: Optional[str] = None) -> pd.DataFrame:
    """Constrói intervalos a partir do `membership.json` do coiltrade.

    Schema esperado: {"current": [...], "changes": [{"date","added","removed"}]}
    com mudanças em ordem decrescente. A composição `current` vale na data do
    snapshot; eventos com data <= D já estão refletidos em D (fechamento).
    """
    current = {str(s).strip().upper() for s in data.get("current") or [] if str(s).strip()}
    changes = sorted(
        [c for c in (data.get("changes") or []) if c.get("date")],
        key=lambda c: str(c["date"]),
    )
    if not changes and start_date is None:
        raise ValueError("membership sem changes: informe start_date explicitamente")
    earliest = str(changes[0]["date"]) if changes else start_date
    start = start_date or earliest

    # Rewind: estado imediatamente antes do primeiro evento.
    active = set(current)
    for ev in reversed(changes):
        for sym in _split_symbols(ev.get("added")):
            active.discard(sym)
        for sym in _split_symbols(ev.get("removed")):
            active.add(sym)

    starts: Dict[str, str] = {s: start for s in active}
    intervals: List[Dict[str, Any]] = []

    for ev in changes:
        d = str(ev["date"])
        if snapshot_date and d > str(snapshot_date):
            continue
        for sym in _split_symbols(ev.get("removed")):
            if sym in starts:
                intervals.append({"symbol": sym, "valid_from": starts.pop(sym), "valid_to": d})
        for sym in _split_symbols(ev.get("added")):
            if sym in starts:
                continue  # já ativo; ignora evento redundante
            starts[sym] = d

    for sym, st in sorted(starts.items()):
        intervals.append({"symbol": sym, "valid_from": st, "valid_to": None})
    df = pd.DataFrame(intervals)
    return df.sort_values(["symbol", "valid_from"]).reset_index(drop=True)


def _clean_fja_symbol(token: str) -> str:
    """Remove sufixo -YYYYMM usado por arquivos históricos do fja05680."""
    t = token.strip().upper()
    m = re.match(r"^(.*)-\d{6}$", t)
    return m.group(1) if m else t


def fja_snapshots_intervals(csv_path: Union[str, Path],
                            ticker_parser=_clean_fja_symbol) -> pd.DataFrame:
    """Converte CSV `date,tickers` (snapshots esparsos) em intervalos."""
    df = pd.read_csv(csv_path, dtype=str)
    cols = {c.lower(): c for c in df.columns}
    date_col = cols.get("date")
    tick_col = cols.get("tickers") or cols.get("ticker")
    if not date_col or not tick_col:
        raise ValueError("CSV fja deve ter colunas date,tickers")
    df[date_col] = pd.to_datetime(df[date_col], errors="coerce").dt.date
    df = df.dropna(subset=[date_col]).sort_values(date_col)

    intervals: List[Dict[str, Any]] = []
    prev: set[str] = set()
    starts: Dict[str, Any] = {}
    for _, row in df.iterrows():
        d = row[date_col]
        cur = {ticker_parser(tok) for tok in _split_symbols(row[tick_col]) if ticker_parser(tok)}
        for sym in prev - cur:
            if sym in starts:
                intervals.append({"symbol": sym, "valid_from": starts.pop(sym), "valid_to": d})
        for sym in cur - prev:
            starts[sym] = d
        prev = cur
    for sym, st in sorted(starts.items()):
        intervals.append({"symbol": sym, "valid_from": st, "valid_to": None})
    out = pd.DataFrame(intervals)
    return out.sort_values(["symbol", "valid_from"]).reset_index(drop=True) if not out.empty else out


def index_constitution_intervals(df: pd.DataFrame) -> pd.DataFrame:
    """Normaliza o schema `history/{index}.csv` do index-constitution."""
    required = {"symbol", "opt_in"}
    if not required <= set(df.columns):
        raise ValueError(f"index-constitution requer colunas {required}; recebeu {list(df.columns)}")
    out = pd.DataFrame({
        "symbol": df["symbol"].astype(str).str.upper().str.strip(),
        "entity_id": df["entity_id"].astype(str) if "entity_id" in df.columns else df["symbol"].astype(str).str.upper(),
        "valid_from": pd.to_datetime(df["opt_in"], errors="coerce").dt.date,
        "valid_to": pd.to_datetime(df.get("opt_out"), errors="coerce").dt.date if "opt_out" in df.columns else None,
    })
    return out[out["valid_from"].notna()].sort_values(["symbol", "valid_from"]).reset_index(drop=True)


def load_membership_json(path_or_data: Union[str, Path, Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(path_or_data, dict):
        return path_or_data
    return json.loads(Path(path_or_data).read_text(encoding="utf-8"))


def fja_start_end_intervals(csv_path: Union[str, Path]) -> pd.DataFrame:
    """Converte `sp500_ticker_start_end.csv` (ticker,start_date,end_date) em intervalos.

    `end_date` no arquivo é inclusivo (último dia como membro); no store o
    intervalo é `[valid_from, valid_to)`, então valid_to = end_date + 1 dia.
    """
    df = pd.read_csv(csv_path, dtype=str)
    cols = {c.lower(): c for c in df.columns}
    tcol = cols.get("ticker") or cols.get("symbol")
    scol = cols.get("start_date") or cols.get("start")
    ecol = cols.get("end_date") or cols.get("end")
    if not (tcol and scol):
        raise ValueError("CSV start/end requer ticker/start_date/end_date")
    start = pd.to_datetime(df[scol], errors="coerce")
    end = pd.to_datetime(df[ecol], errors="coerce") if ecol else pd.Series(pd.NaT, index=df.index)
    valid_to = end + pd.Timedelta(days=1)
    out = pd.DataFrame({
        "symbol": df[tcol].astype(str).str.upper().str.strip(),
        "valid_from": start.dt.date,
        "valid_to": valid_to.dt.date,
    })
    return out[out["valid_from"].notna()].sort_values(["symbol", "valid_from"]).reset_index(drop=True)
