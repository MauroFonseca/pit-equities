"""Mapa ticker -> CIK do arquivo público da SEC (company_tickers.json)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import requests

URL = "https://www.sec.gov/files/company_tickers.json"
DEFAULT_USER_AGENT = "PitEquities/0.1 mauro.sergio.fonseca@gmail.com"


def download_company_tickers(cache_dir: str | Path, user_agent: Optional[str] = None,
                             timeout: float = 60.0) -> Path:
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / "company_tickers.json"
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    ua = user_agent or os.getenv("PIT_SEC_USER_AGENT") or DEFAULT_USER_AGENT
    resp = requests.get(URL, headers={"User-Agent": ua}, timeout=timeout)
    resp.raise_for_status()
    dest.write_text(json.dumps(resp.json()), encoding="utf-8")
    return dest


def parse_company_tickers(payload: Dict[str, Any], source: str = "sec_company_tickers",
                          ingested_at: Optional[pd.Timestamp] = None) -> Dict[str, pd.DataFrame]:
    now = ingested_at or pd.Timestamp.now(tz="UTC").tz_convert(None)
    rows = []
    for item in (payload or {}).values():
        if not isinstance(item, dict):
            continue
        ticker = str(item.get("ticker") or "").strip().upper()
        cik_raw = item.get("cik_str")
        if not ticker or cik_raw is None:
            continue
        cik = str(cik_raw).strip().zfill(10)
        rows.append({
            "entity_id": f"CIK{cik}",
            "cik": cik,
            "figi": None,
            "symbol": ticker,
            "name": item.get("title"),
            "exchange": None,
            "share_class": None,
            "source": source,
            "updated_at": now,
        })
    securities = pd.DataFrame(rows)
    aliases = pd.DataFrame([
        {
            "symbol": r["symbol"], "entity_id": r["entity_id"],
            "valid_from": None, "valid_to": None,
            "source": source, "retrieved_at": now,
        }
        for r in rows
    ])
    return {"securities": securities, "aliases": aliases}


def import_company_tickers_file(store, path: str | Path) -> Dict[str, int]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    parsed = parse_company_tickers(payload)
    source = "sec_company_tickers"
    n_s = store.import_securities(parsed["securities"], replace_source=source)
    n_a = store.import_aliases(parsed["aliases"], replace_source=source)
    store.log_ingest("sec_company_tickers", "company_tickers", URL, n_s + n_a, "")
    return {"securities": n_s, "aliases": n_a}
