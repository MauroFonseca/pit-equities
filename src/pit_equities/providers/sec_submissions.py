"""Parser/loader do endpoint submissions da SEC (identidade + filings recentes)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd
import requests

DEFAULT_USER_AGENT = "PitEquities/0.1 mauro.sergio.fonseca@gmail.com"


def submissions_url(cik: str) -> str:
    digits = str(cik).strip().replace("CIK", "").zfill(10)
    return f"https://data.sec.gov/submissions/CIK{digits}.json"


def download_submissions(cik: str, cache_dir: str | Path,
                         user_agent: Optional[str] = None, timeout: float = 30.0) -> Path:
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / f"CIK{str(cik).strip().zfill(10)}.json"
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    ua = user_agent or os.getenv("PIT_SEC_USER_AGENT") or DEFAULT_USER_AGENT
    resp = requests.get(submissions_url(cik), headers={"User-Agent": ua}, timeout=timeout)
    resp.raise_for_status()
    dest.write_text(json.dumps(resp.json()), encoding="utf-8")
    return dest


def parse_submissions(payload: Dict[str, Any], source: Optional[str] = None,
                      ingested_at: Optional[pd.Timestamp] = None) -> Dict[str, pd.DataFrame]:
    """Converte JSON de submissions em DataFrames de filings, securities e aliases."""
    cik_raw = payload.get("cik")
    cik = str(cik_raw if cik_raw is not None else "").strip().zfill(10)
    source = source or f"sec_submissions:{cik}"
    now = ingested_at or pd.Timestamp.now(tz="UTC").tz_convert(None)
    recent = ((payload.get("filings") or {}).get("recent") or {})
    forms = list(recent.get("form") or [])
    n = len(forms)
    def arr(key):
        vals = list(recent.get(key) or [])
        return vals + [None] * (n - len(vals))
    acc = arr("accessionNumber"); fd = arr("filingDate"); rd = arr("reportDate")
    accdt = arr("acceptanceDateTime"); doc = arr("primaryDocument")
    items = arr("items"); desc = arr("primaryDocDescription")
    filings = pd.DataFrame({
        "source": source,
        "adsh": acc,
        "cik": cik,
        "name": payload.get("name"),
        "sic": None,
        "form": forms,
        "filed_date": pd.to_datetime(fd, errors="coerce"),
        "accepted_at": (pd.to_datetime(pd.Series(accdt), errors="coerce", utc=True).dt.tz_convert(None)
                        if any(accdt) else None),
        "period": pd.to_datetime(rd, errors="coerce"),
        "fy": None,
        "fp": None,
        "prevrpt": False,
        "detail": None,
        "instance": None,
        "primary_document": doc,
        "items": items,
        "description": desc,
        "url": [
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{str(a).replace('-', '')}/{d}"
            if a and d and cik.isdigit() else None
            for a, d in zip(acc, doc)
        ],
        "ingested_at": now,
    })
    tickers = list(payload.get("tickers") or [])
    exchanges = list(payload.get("exchanges") or [])
    if len(exchanges) < len(tickers):
        exchanges += [None] * (len(tickers) - len(exchanges))
    securities = pd.DataFrame([
        {
            "entity_id": f"CIK{cik}",
            "cik": cik,
            "figi": None,
            "symbol": str(t).upper(),
            "name": payload.get("name"),
            "exchange": exch,
            "share_class": None,
            "source": source,
            "updated_at": now,
        }
        for t, exch in zip(tickers, exchanges) if t
    ])
    aliases = pd.DataFrame([
        {
            "symbol": str(t).upper(),
            "entity_id": f"CIK{cik}",
            "valid_from": None,
            "valid_to": None,
            "source": source,
            "retrieved_at": now,
        }
        for t in tickers if t
    ])
    return {"filings": filings, "securities": securities, "aliases": aliases}


def import_submissions_payload(store, payload: Dict[str, Any]) -> Dict[str, int]:
    cik = str(payload.get("cik") or "").strip().zfill(10)
    source = f"sec_submissions:{cik}"
    parsed = parse_submissions(payload, source=source)
    n_f = store.import_filings(parsed["filings"], source=source, replace=True)
    n_s = store.import_securities(parsed["securities"], replace_source=source) if not parsed["securities"].empty else 0
    n_a = store.import_aliases(parsed["aliases"], replace_source=source) if not parsed["aliases"].empty else 0
    store.log_ingest("sec_submissions", cik, submissions_url(cik), n_f + n_s + n_a, "")
    return {"filings": n_f, "securities": n_s, "aliases": n_a}
