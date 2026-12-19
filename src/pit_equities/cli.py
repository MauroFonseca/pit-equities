"""CLI do pit-equities."""

from __future__ import annotations

import argparse
import io
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

import pandas as pd
import requests

from .providers import sec_company_tickers, sec_fsds, sec_submissions
from .providers.prices import read_prices_file
from .providers.universe import (
    coiltrade_intervals,
    fja_snapshots_intervals,
    fja_start_end_intervals,
    index_constitution_intervals,
    load_membership_json,
)
from .store import PitStore

DEFAULT_USER_AGENT = "PitEquities/0.1 mauro.sergio.fonseca@gmail.com"


def _is_url(path: str) -> bool:
    return str(path).startswith(("http://", "https://"))


def _read_bytes(path: str) -> bytes:
    if _is_url(path):
        ua = os.getenv("PIT_SEC_USER_AGENT") or DEFAULT_USER_AGENT
        r = requests.get(path, headers={"User-Agent": ua}, timeout=120)
        r.raise_for_status()
        return r.content
    return Path(path).read_bytes()


def _read_text(path: str) -> str:
    return _read_bytes(path).decode("utf-8")


def _store(args) -> PitStore:
    base = Path(args.data_dir)
    base.mkdir(parents=True, exist_ok=True)
    return PitStore(base / "pit_equities.duckdb")


def cmd_import_universe(args) -> int:
    store = _store(args)
    fmt = args.format
    if fmt == "coiltrade":
        data = load_membership_json(json.loads(_read_text(args.path)))
        df = coiltrade_intervals(data, start_date=args.start_date,
                                 snapshot_date=args.snapshot_date)
        source = args.source or "coiltrade"
    elif fmt in ("fja", "fja-start-end"):
        text = _read_text(args.path)
        tmp = Path(args.data_dir) / "_tmp_fja.csv"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        df = fja_start_end_intervals(tmp) if fmt == "fja-start-end" else fja_snapshots_intervals(tmp)
        tmp.unlink(missing_ok=True)
        source = args.source or ("fja05680" if fmt == "fja" else "fja05680_start_end")
    elif fmt == "index-constitution":
        raw = pd.read_csv(io.BytesIO(_read_bytes(args.path)))
        df = index_constitution_intervals(raw)
        source = args.source or "index_constitution"
    else:
        raise ValueError(f"formato desconhecido: {fmt}")
    n = store.import_universe(df, index_name=args.index, source=source)
    print(f"universo importado: {n} intervalos ({fmt}, índice {args.index})")
    return 0


def cmd_import_prices(args) -> int:
    store = _store(args)
    df = read_prices_file(args.path, wide=args.wide, source=args.source)
    src = args.source or (df["source"].iloc[0] if len(df) else "local")
    n = store.import_prices(df, source=src)
    print(f"preços importados: {n} linhas")
    return 0


def cmd_fetch_company_tickers(args) -> int:
    store = _store(args)
    cache = Path(args.cache_dir) if args.cache_dir else Path(args.data_dir) / "sec_tickers"
    path = sec_company_tickers.download_company_tickers(cache, user_agent=args.user_agent)
    counts = sec_company_tickers.import_company_tickers_file(store, path)
    print(f"company_tickers: {counts['securities']} tickers/CIKs importados")
    return 0


def cmd_fetch_sec_fsds(args) -> int:
    store = _store(args)
    cache = Path(args.cache_dir) if args.cache_dir else Path(args.data_dir) / "sec_fsds"
    quarters: list[str] = []
    if args.quarter:
        quarters.extend(sec_fsds.normalize_quarter(q) for q in args.quarter)
    if args.start or args.end:
        if not (args.start and args.end):
            raise ValueError("--start e --end devem ser usados juntos")
        quarters.extend(sec_fsds.quarter_range(args.start, args.end))
    quarters = list(dict.fromkeys(quarters))
    if not quarters:
        raise ValueError("informe --quarter ou --start/--end")
    pending = []
    for quarter in quarters:
        if args.skip_loaded and store.has_ingest("sec_fsds", quarter):
            print(f"FSDS {quarter}: já importado; pulando")
            continue
        pending.append(quarter)
    if not pending:
        return 0
    workers = max(1, min(int(args.workers), 6))
    # pré-baixa em paralelo (respeitando o fair access; poucos workers), importa em ordem
    paths: dict[str, Path] = {}
    if workers > 1 and len(pending) > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {q: pool.submit(sec_fsds.download_fsds, q, cache, args.user_agent) for q in pending}
            for q in pending:
                paths[q] = futs[q].result()
    else:
        for q in pending:
            paths[q] = sec_fsds.download_fsds(q, cache, user_agent=args.user_agent)
    for quarter in pending:
        path = paths[quarter]
        counts = sec_fsds.import_fsds_zip_fast(store, path, quarter)
        print(f"FSDS {quarter}: {counts['filings']} filings, {counts['fundamentals']} fatos numéricos")
        if args.delete_zip:
            path.unlink(missing_ok=True)
    return 0


def cmd_fetch_sec_submissions(args) -> int:
    store = _store(args)
    cache = Path(args.cache_dir) if args.cache_dir else Path(args.data_dir) / "sec_submissions"
    for cik in args.cik:
        path = sec_submissions.download_submissions(cik, cache, user_agent=args.user_agent)
        payload = json.loads(path.read_text(encoding="utf-8"))
        counts = sec_submissions.import_submissions_payload(store, payload)
        print(f"submissions CIK {str(cik).zfill(10)}: {counts}")
    return 0


def cmd_quality(args) -> int:
    store = _store(args)
    print(json.dumps(store.quality_report(), indent=2, default=str))
    return 0


def cmd_coverage(args) -> int:
    store = _store(args)
    report = store.coverage_report(args.index, start=args.start, end=args.end, freq=args.freq)
    print(report.to_string(index=False) if not report.empty else "sem dados de universo/preços")
    return 0


def cmd_query(args) -> int:
    store = _store(args)
    if args.kind == "universe":
        print(store.universe_as_of(args.index, args.as_of).to_string(index=False))
    elif args.kind == "prices":
        df = store.prices_as_of(args.tickers, start=args.start, end=args.end,
                                as_of=args.as_of, adjusted=not args.raw)
        print(df.to_string(index=False))
    elif args.kind == "fundamentals":
        df = store.fundamentals_as_of(args.as_of, cik=args.cik,
                                      tags=args.tags, forms=args.forms,
                                      latest=not args.all_vintages)
        print(df.to_string(index=False))
    elif args.kind == "filings":
        df = store.filings_as_of(args.as_of, cik=args.cik, forms=args.forms, since=args.since)
        print(df.to_string(index=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pit-equities", description=__doc__)
    parser.add_argument("--data-dir", default=os.getenv("PIT_DATA_DIR", "data"))
    sub = parser.add_subparsers(dest="command", required=True)

    u = sub.add_parser("import-universe", help="Importa histórico de constituintes (intervalos)")
    u.add_argument("--format", choices=["coiltrade", "fja", "fja-start-end", "index-constitution"], required=True)
    u.add_argument("--path", required=True, help="CSV/JSON local ou URL")
    u.add_argument("--index", default="SP500")
    u.add_argument("--source", default=None)
    u.add_argument("--snapshot-date", default=None)
    u.add_argument("--start-date", default=None)
    u.set_defaults(func=cmd_import_universe)

    p = sub.add_parser("import-prices", help="Importa CSV/Parquet de preços locais")
    p.add_argument("--path", required=True)
    p.add_argument("--wide", action="store_true", help="CSV com datas no índice e tickers nas colunas")
    p.add_argument("--source", default=None)
    p.set_defaults(func=cmd_import_prices)

    tc = sub.add_parser("fetch-sec-company-tickers", help="Baixa e importa company_tickers.json (ticker -> CIK)")
    tc.add_argument("--cache-dir", default=None)
    tc.add_argument("--user-agent", default=None)
    tc.set_defaults(func=cmd_fetch_company_tickers)

    fs = sub.add_parser("fetch-sec-fsds", help="Baixa e importa ZIPs trimestrais da SEC FSDS")
    fs.add_argument("--quarter", nargs="*", help="ex.: 2024q1 2024q2")
    fs.add_argument("--start", default=None, help="início do intervalo YYYYqN (inclusive)")
    fs.add_argument("--end", default=None, help="fim do intervalo YYYYqN (inclusive)")
    fs.add_argument("--skip-loaded", action="store_true", help="pula trimestres já importados")
    fs.add_argument("--delete-zip", action="store_true", help="remove o ZIP após importar")
    fs.add_argument("--cache-dir", default=None)
    fs.add_argument("--user-agent", default=None)
    fs.add_argument("--workers", type=int, default=4, help="downloads paralelos (máx. 6)")
    fs.add_argument("--chunksize", type=int, default=200_000, help="(legado; ignorado no import rápido)")
    fs.set_defaults(func=cmd_fetch_sec_fsds)

    ss = sub.add_parser("fetch-sec-submissions", help="Baixa e importa submissions da SEC por CIK")
    ss.add_argument("--cik", nargs="+", required=True)
    ss.add_argument("--cache-dir", default=None)
    ss.add_argument("--user-agent", default=None)
    ss.set_defaults(func=cmd_fetch_sec_submissions)

    q = sub.add_parser("query", help="Consulta point-in-time")
    q.add_argument("--kind", choices=["universe", "prices", "fundamentals", "filings"], required=True)
    q.add_argument("--as-of", default=None)
    q.add_argument("--index", default="SP500")
    q.add_argument("--tickers", nargs="*")
    q.add_argument("--cik", nargs="*")
    q.add_argument("--tags", nargs="*")
    q.add_argument("--forms", nargs="*")
    q.add_argument("--start", default=None)
    q.add_argument("--end", default=None)
    q.add_argument("--since", default=None)
    q.add_argument("--raw", action="store_true", help="preços brutos em vez de ajustados")
    q.add_argument("--all-vintages", action="store_true")
    q.set_defaults(func=cmd_query)

    sub.add_parser("quality", help="Relatório básico de integridade").set_defaults(func=cmd_quality)
    c = sub.add_parser("coverage", help="Cobertura de preços por data de amostra")
    c.add_argument("--index", default="SP500")
    c.add_argument("--start", default=None)
    c.add_argument("--end", default=None)
    c.add_argument("--freq", default="ME")
    c.set_defaults(func=cmd_coverage)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001
        print(f"ERRO: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
