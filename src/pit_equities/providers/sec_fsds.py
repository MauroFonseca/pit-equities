"""Loader dos SEC Financial Statement Data Sets (as filed, trimestrais).

Fonte oficial: https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets
Cada trimestre é um ZIP com sub.txt (submissões), num.txt (fatos numéricos),
tag.txt e pre.txt. Este módulo baixa/lê o ZIP e importa no PitStore mantendo
`adsh`, `filed`, `accepted` e `prevrpt` — a base para consultas point-in-time.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Dict, Iterator, Optional, Tuple

import pandas as pd
import requests

from ..schema import SCHEMA_SQL  # noqa: F401 (referência documental)

BASE_URL = "https://www.sec.gov/files/dera/data/financial-statement-data-sets"
DEFAULT_USER_AGENT = "PitEquities/0.1 mauro.sergio.fonseca@gmail.com"

SUB_COLS = [
    "adsh", "cik", "name", "sic", "form", "period", "fy", "fp",
    "filed", "accepted", "prevrpt", "detail", "instance",
]
NUM_COLS = [
    "adsh", "tag", "version", "ddate", "qtrs", "uom", "segments",
    "coreg", "value", "footnote",
]


def normalize_quarter(quarter: str) -> str:
    q = str(quarter).strip().lower()
    if len(q) != 6 or not q[:4].isdigit() or q[4] != "q" or q[5] not in "1234":
        raise ValueError("quarter esperado no formato YYYYqN (q1-q4), ex.: 2024q1")
    if int(q[:4]) < 2009:
        raise ValueError("FSDS começa em 2009q1")
    return q


def fsds_url(quarter: str) -> str:
    q = normalize_quarter(quarter)
    return f"{BASE_URL}/{q}.zip"


def download_fsds(quarter: str, cache_dir: str | Path,
                  user_agent: Optional[str] = None, timeout: float = 120.0) -> Path:
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / f"{quarter.lower()}.zip"
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    ua = user_agent or os.getenv("PIT_SEC_USER_AGENT") or DEFAULT_USER_AGENT
    resp = requests.get(fsds_url(quarter), headers={"User-Agent": ua}, timeout=timeout, stream=True)
    resp.raise_for_status()
    tmp = dest.with_suffix(".zip.tmp")
    with open(tmp, "wb") as f:
        for chunk in resp.iter_content(chunk_size=1 << 16):
            if chunk:
                f.write(chunk)
    tmp.replace(dest)
    return dest


def _member(zf: zipfile.ZipFile, name: str) -> str:
    for n in zf.namelist():
        if Path(n).name.lower() == name.lower():
            return n
    raise FileNotFoundError(f"{name} não encontrado no ZIP")


def _read_member(zf: zipfile.ZipFile, name: str, usecols: list[str], chunksize: Optional[int] = None):
    member = _member(zf, name)
    with zf.open(member) as fh:
        header = pd.read_csv(fh, sep="\t", nrows=0, encoding="latin1")
    cols = [c for c in usecols if c in header.columns]
    kw = dict(sep="\t", dtype=str, keep_default_na=False, na_values=[""],
              usecols=cols, chunksize=chunksize, encoding="latin1")
    # zipfile handle precisa ser reaberto para cada chamada
    if chunksize is not None:
        def gen():
            with zf.open(member) as fh:
                for chunk in pd.read_csv(fh, **kw):
                    yield chunk
        return gen()
    with zf.open(member) as fh:
        return pd.read_csv(fh, **kw)


def _yes_no(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.upper().isin({"1", "TRUE", "Y", "YES"})


def parse_fsds_filings(sub: pd.DataFrame, source: str,
                       ingested_at: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    df = sub.copy()
    now = ingested_at or pd.Timestamp.now(tz="UTC").tz_convert(None)
    out = pd.DataFrame({
        "source": source,
        "adsh": df.get("adsh"),
        "cik": df.get("cik").astype(str).str.replace(r"\.0$", "", regex=True).str.zfill(10),
        "name": df.get("name"),
        "sic": df.get("sic"),
        "form": df.get("form"),
        "filed_date": pd.to_datetime(df.get("filed"), format="%Y%m%d", errors="coerce"),
        "accepted_at": pd.to_datetime(df.get("accepted"), errors="coerce"),
        "period": pd.to_datetime(df.get("period"), format="%Y%m%d", errors="coerce"),
        "fy": pd.to_numeric(df.get("fy"), errors="coerce").astype("Int64"),
        "fp": df.get("fp"),
        "prevrpt": _yes_no(df.get("prevrpt", pd.Series(dtype=str))),
        "detail": _yes_no(df.get("detail", pd.Series(dtype=str))),
        "instance": df.get("instance"),
        "primary_document": None,
        "items": None,
        "description": None,
        "url": None,
        "ingested_at": now,
    })
    inst = out["instance"].fillna("")
    # URL só quando há instance document
    out["url"] = [
        f"https://www.sec.gov/Archives/edgar/data/{int(c)}/{str(a).replace('-', '')}/{i}"
        if i and str(c).isdigit() else None
        for c, a, i in zip(out["cik"], out["adsh"], inst)
    ]
    return out


def parse_fsds_fundamentals(num: pd.DataFrame, source: str,
                            ingested_at: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    df = num.copy()
    now = ingested_at or pd.Timestamp.now(tz="UTC").tz_convert(None)
    return pd.DataFrame({
        "source": source,
        "adsh": df.get("adsh"),
        "tag": df.get("tag"),
        "version": df.get("version"),
        "ddate": pd.to_datetime(df.get("ddate"), format="%Y%m%d", errors="coerce"),
        "qtrs": pd.to_numeric(df.get("qtrs"), errors="coerce").astype("Int64"),
        "uom": df.get("uom"),
        "segments": df.get("segments"),
        "coreg": df.get("coreg"),
        "value": pd.to_numeric(df.get("value"), errors="coerce"),
        "footnote": df.get("footnote"),
        "ingested_at": now,
    })


def import_fsds_zip(store, zip_path: str | Path, quarter: str,
                    chunksize: int = 200_000, log: bool = True) -> Dict[str, int]:
    """Importa um ZIP trimestral FSDS para o PitStore."""
    path = Path(zip_path)
    source = f"sec_fsds:{quarter.lower()}"
    checksum = _sha256_file(path)
    n_filings = n_fund = 0
    with zipfile.ZipFile(path) as zf:
        sub = _read_member(zf, "sub.txt", SUB_COLS)
        filings = parse_fsds_filings(sub, source)
        n_filings = store.import_filings(filings, source=source, replace=True)
        store.delete_fundamentals_source(source)
        for chunk in _read_member(zf, "num.txt", NUM_COLS, chunksize=chunksize):
            fund = parse_fsds_fundamentals(chunk, source)
            n_fund += store.import_fundamentals(fund, source=source, replace=False)
    if log:
        store.log_ingest("sec_fsds", quarter.lower(), fsds_url(quarter),
                         n_filings + n_fund, checksum)
    return {"filings": n_filings, "fundamentals": n_fund}


def quarter_range(start: str, end: str) -> list[str]:
    """Lista trimestres YYYYqN inclusivos entre start e end."""
    def idx(q: str) -> int:
        q = normalize_quarter(q)
        return int(q[:4]) * 4 + int(q[5]) - 1
    a, b = idx(start), idx(end)
    if a > b:
        raise ValueError("start deve ser <= end")
    return [f"{i // 4:04d}q{i % 4 + 1}" for i in range(a, b + 1)]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_member(zf: zipfile.ZipFile, name: str, dest_dir: Path) -> Path:
    member = _member(zf, name)
    dest = dest_dir / name.lower()
    with zf.open(member) as src, open(dest, "wb") as dst:
        shutil.copyfileobj(src, dst, length=1 << 20)
    return dest


def import_fsds_zip_fast(store, zip_path: str | Path, quarter: str,
                         log: bool = True) -> Dict[str, int]:
    """Importa o ZIP FSDS via DuckDB read_csv direto (caminho de produção).

    Mais rápido que o parser pandas para bases completas; em qualquer falha cai
    automaticamente para `import_fsds_zip` (mantido para compatibilidade/testes).
    """
    path = Path(zip_path)
    source = f"sec_fsds:{quarter.lower()}"
    checksum = _sha256_file(path)
    q = quarter.lower()
    tmp = Path(tempfile.mkdtemp(prefix="pit_fsds_"))
    con = None
    try:
        with zipfile.ZipFile(path) as zf:
            sub_path = _extract_member(zf, "sub.txt", tmp)
            num_path = _extract_member(zf, "num.txt", tmp)
        now = pd.Timestamp.now(tz="UTC").tz_convert(None).to_pydatetime()
        con = store._connect()
        con.execute("BEGIN TRANSACTION")
        con.execute("DELETE FROM fundamentals WHERE source = ?", [source])
        con.execute("DELETE FROM filings WHERE source = ?", [source])
        sp = str(sub_path).replace("'", "''")
        np = str(num_path).replace("'", "''")
        con.execute(f"""
            INSERT INTO filings (
                source, adsh, cik, name, sic, form, filed_date, accepted_at,
                period, fy, fp, prevrpt, detail, instance, primary_document,
                items, description, url, ingested_at
            )
            SELECT
                ? AS source,
                adsh,
                lpad(trim(cik), 10, '0') AS cik,
                name, sic, form,
                TRY_STRPTIME(trim(filed), '%Y%m%d')::DATE AS filed_date,
                COALESCE(
                    TRY_STRPTIME(trim(accepted), '%Y-%m-%d %H:%M:%S.%f'),
                    TRY_STRPTIME(trim(accepted), '%Y-%m-%d %H:%M:%S')
                )::TIMESTAMP AS accepted_at,
                TRY_STRPTIME(trim(period), '%Y%m%d')::DATE AS period,
                TRY_CAST(NULLIF(trim(fy), '') AS INTEGER) AS fy,
                fp,
                CASE WHEN trim(prevrpt) IN ('1', 'TRUE', 'true') THEN true ELSE false END AS prevrpt,
                CASE WHEN trim(detail) IN ('1', 'TRUE', 'true') THEN true ELSE false END AS detail,
                instance, NULL AS primary_document, NULL AS items, NULL AS description,
                CASE WHEN instance IS NOT NULL AND trim(instance) <> ''
                     THEN 'https://www.sec.gov/Archives/edgar/data/'
                          || CAST(TRY_CAST(cik AS BIGINT) AS VARCHAR) || '/'
                          || replace(adsh, '-', '') || '/' || instance
                     ELSE NULL END AS url,
                ? AS ingested_at
            FROM read_csv('{sp}', delim='\t', header=true, quote='"', escape='"',
                          all_varchar=true)
            WHERE adsh IS NOT NULL AND trim(adsh) <> ''
        """, [source, now])
        con.execute(f"""
            INSERT INTO fundamentals (
                source, adsh, tag, version, ddate, qtrs, uom, segments, coreg,
                value, footnote, ingested_at
            )
            SELECT
                ? AS source,
                adsh, tag, version,
                TRY_STRPTIME(trim(ddate), '%Y%m%d')::DATE AS ddate,
                TRY_CAST(NULLIF(trim(qtrs), '') AS INTEGER) AS qtrs,
                uom, segments, coreg,
                TRY_CAST(NULLIF(trim(value), '') AS DOUBLE) AS value,
                footnote,
                ? AS ingested_at
            FROM read_csv('{np}', delim='\t', header=true, quote='"', escape='"',
                          all_varchar=true)
            WHERE adsh IS NOT NULL AND trim(adsh) <> ''
        """, [source, now])
        n_filings = int(con.execute(
            "SELECT COUNT(*) FROM filings WHERE source = ?", [source]).fetchone()[0])
        n_fund = int(con.execute(
            "SELECT COUNT(*) FROM fundamentals WHERE source = ?", [source]).fetchone()[0])
        con.execute("COMMIT")
        if log:
            store.log_ingest("sec_fsds", q, fsds_url(q), n_filings + n_fund, checksum)
        return {"filings": n_filings, "fundamentals": n_fund}
    except Exception as exc:
        if con is not None:
            try:
                con.execute("ROLLBACK")
            except Exception:
                pass
        print(f"aviso: import FSDS rápido falhou para {quarter} ({type(exc).__name__}: {exc}); usando parser pandas", flush=True)
        return import_fsds_zip(store, path, quarter, log=log)
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)
