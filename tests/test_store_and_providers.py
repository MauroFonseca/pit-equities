"""Testes do núcleo point-in-time: universo, preços, fundamentos as-filed e anti-lookahead."""
from __future__ import annotations

import json
import zipfile
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pit_equities import PitStore
from pit_equities.cli import main
from pit_equities.providers import sec_fsds, sec_submissions
from pit_equities.providers.prices import read_prices_file
from pit_equities.providers.universe import (
    coiltrade_intervals,
    fja_snapshots_intervals,
    index_constitution_intervals,
)


def test_coiltrade_intervals_and_as_of(tmp_path):
    data = {
        "current": ["C"],
        "changes": [
            {"date": "2022-01-03", "added": "C", "removed": "B"},
            {"date": "2021-01-04", "added": "B", "removed": "A"},
        ],
    }
    intervals = coiltrade_intervals(data, start_date="2020-01-02", snapshot_date="2022-01-03")
    # A fechou em 2021-01-04; B ficou de 2021-01-04 a 2022-01-03; C aberto desde 2022-01-03
    a = intervals[intervals.symbol == "A"].iloc[0]
    assert str(a.valid_from) == "2020-01-02"
    assert str(a.valid_to) == "2021-01-04"
    store = PitStore(tmp_path / "pit.duckdb")
    store.import_universe(intervals, index_name="SP500", source="coiltrade")
    assert store.universe_as_of("SP500", "2021-01-03")["symbol"].tolist() == ["A"]
    assert store.universe_as_of("SP500", "2021-01-04")["symbol"].tolist() == ["B"]
    assert store.universe_as_of("SP500", "2022-01-03")["symbol"].tolist() == ["C"]
    assert store.universe_as_of("SP500", "1999-12-31").empty


def test_fja_snapshots_intervals(tmp_path):
    csv = tmp_path / "fja.csv"
    csv.write_text(
        "date,tickers\n"
        "2020-01-02,\"A,B-202101\"\n"
        "2021-01-04,\"B,C\"\n",
        encoding="utf-8",
    )
    df = fja_snapshots_intervals(csv)
    # sufixo -202101 é removido (símbolo B no primeiro snapshot)
    assert set(df["symbol"]) == {"A", "B", "C"}
    a = df[df.symbol == "A"].iloc[0]
    assert str(a["valid_from"]) == "2020-01-02"
    assert str(a["valid_to"]) == "2021-01-04"
    c = df[df.symbol == "C"].iloc[0]
    assert str(c["valid_from"]) == "2021-01-04"
    assert pd.isna(c["valid_to"])


def test_index_constitution_intervals():
    raw = pd.DataFrame({
        "entity_id": ["e1", "e2"],
        "symbol": ["AAPL", "OLD"],
        "opt_in": ["2020-01-02", "2019-01-02"],
        "opt_out": ["", "2021-01-04"],
    })
    out = index_constitution_intervals(raw)
    assert len(out) == 2
    assert out.loc[out.symbol == "AAPL", "valid_to"].isna().all()
    assert str(out.loc[out.symbol == "OLD", "valid_to"].iloc[0]) == "2021-01-04"


def test_prices_as_of_never_returns_future_dates_and_handles_adjusted(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    df = pd.DataFrame({
        "ticker": ["aapl", "AAPL", "AAPL"],
        "date": ["2024-01-02", "2024-01-03", "2024-01-04"],
        "close": [100.0, 110.0, 120.0],
        "adj_close": [50.0, 55.0, 60.0],
        "volume": [1000, 1100, 1200],
    })
    store.import_prices(df, source="test")
    out = store.prices_as_of(["AAPL"], as_of="2024-01-03")
    assert out["date"].dt.strftime("%Y-%m-%d").tolist() == ["2024-01-02", "2024-01-03"]
    assert out["close"].tolist() == [50.0, 55.0]  # ajustado por padrão
    assert out["raw_close"].tolist() == [100.0, 110.0]
    raw = store.prices_as_of(["AAPL"], as_of="2024-01-03", adjusted=False)
    assert raw["close"].tolist() == [100.0, 110.0]
    wide = store.prices_wide(["AAPL"], as_of="2024-01-02")
    assert wide.shape == (1, 1)


def _make_fsds_zip(tmp_path: Path) -> Path:
    sub = (
        "adsh\tcik\tname\tsic\tform\tperiod\tfy\tfp\tfiled\taccepted\tprevrpt\tdetail\tinstance\n"
        "0000320193-23-000106\t320193\tAPPLE INC\t3571\t10-K\t20230930\t2023\tFY\t20231103\t2023-11-03 06:01:00\t0\t1\taapl-20230930.xml\n"
        "0000320193-24-000005\t320193\tAPPLE INC\t3571\t10-K/A\t20230930\t2023\tFY\t20240105\t2024-01-05 09:00:00.0\t0\t1\taapl-20230930-a.xml\n"
        "0000320193-24-000010\t320193\tAPPLE INC\t3571\t10-Q\t20231230\t2024\tQ1\t20240202\t2024-02-02 17:00:00\t0\t1\taapl-20231230.xml\n"
    )
    num = (
        "adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\tfootnote\n"
        "0000320193-23-000106\tAssets\tus-gaap/2023\t20230930\t0\tUSD\t\t\t352583000000\t\n"
        "0000320193-23-000106\tRevenues\tus-gaap/2023\t20230930\t4\tUSD\t\t\t383285000000\t\n"
        "0000320193-24-000005\tAssets\tus-gaap/2023\t20230930\t0\tUSD\t\t\t352600000000\t\n"
        "0000320193-24-000010\tAssets\tus-gaap/2024\t20231230\t0\tUSD\t\t\t353500000000\t\n"
    )
    z = tmp_path / "2024q1.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("sub.txt", sub)
        zf.writestr("num.txt", num)
    return z


def test_fsds_import_is_as_filed_and_anti_lookahead(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    zpath = _make_fsds_zip(tmp_path)
    counts = sec_fsds.import_fsds_zip(store, zpath, "2024q1")
    assert counts == {"filings": 3, "fundamentals": 4}

    # Antes do 10-K/A (05/01/2024): Assets do período 2023-09-30 = 352,583 bi (original)
    before = store.fundamentals_as_of("2023-12-31", cik="320193", tags=["Assets"])
    row = before[before["ddate"].astype(str).str.startswith("2023-09-30")].iloc[0]
    assert row["value"] == pytest.approx(352583000000.0)
    assert row["form"] == "10-K"

    # Depois da emenda: o valor conhecido para aquele período é o da 10-K/A
    after = store.fundamentals_as_of("2024-01-10", cik="320193", tags=["Assets"])
    row = after[after["ddate"].astype(str).str.startswith("2023-09-30")].iloc[0]
    assert row["value"] == pytest.approx(352600000000.0)
    assert row["form"] == "10-K/A"

    # O 10-Q aceito em 02/02/2024 nunca aparece em consulta as_of 31/01/2024
    before_q = store.fundamentals_as_of("2024-01-31", cik="320193", tags=["Assets"])
    assert (before_q["ddate"].astype(str) == "2023-12-30").sum() == 0
    after_q = store.fundamentals_as_of("2024-02-02", cik="320193", tags=["Assets"])
    assert (after_q["ddate"].astype(str) == "2023-12-30").sum() == 1

    # all_vintages mostra ambas as versões de Assets em 2023-09-30
    allv = store.fundamentals_as_of("2024-01-10", cik=["320193"], tags=["Assets"], latest=False)
    assert (allv["ddate"].astype(str) == "2023-09-30").sum() == 2

    # filings as-of
    f_before = store.filings_as_of("2023-12-31", cik="320193")
    assert set(f_before["form"]) == {"10-K"}
    f_after = store.filings_as_of("2024-02-03", cik="320193", forms=["10-Q"])
    assert list(f_after["form"]) == ["10-Q"]
    assert f_after.iloc[0]["url"].startswith("https://www.sec.gov/Archives/edgar/data/320193/")


def test_submissions_parser_and_import(tmp_path):
    payload = {
        "cik": "320193",
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "exchanges": ["Nasdaq"],
        "formerNames": [{"formerName": "Apple Computer, Inc.", "from": "1993-01-01", "to": "2007-01-09"}],
        "filings": {"recent": {
            "accessionNumber": ["0000320193-24-000123"],
            "form": ["8-K"],
            "filingDate": ["2024-02-01"],
            "reportDate": ["2024-01-31"],
            "acceptanceDateTime": ["2024-02-01T16:30:00.000Z"],
            "primaryDocument": ["aapl-8k.htm"],
            "items": ["2.02"],
            "primaryDocDescription": ["RESULTS"],
        }},
    }
    parsed = sec_submissions.parse_submissions(payload)
    assert len(parsed["filings"]) == 1
    assert parsed["filings"].iloc[0]["cik"] == "0000320193"
    assert parsed["filings"].iloc[0]["form"] == "8-K"
    assert parsed["securities"].iloc[0]["symbol"] == "AAPL"
    store = PitStore(tmp_path / "pit.duckdb")
    assert sec_submissions.import_submissions_payload(store, payload)["filings"] == 1
    assert store.resolve_ticker("aapl", "2024-01-01") == "CIK0000320193"
    assert len(store.filings_as_of("2024-02-01", cik="320193")) == 1


def test_coverage_and_quality_reports(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    store.import_universe(pd.DataFrame({
        "symbol": ["AAPL"], "valid_from": ["2024-01-01"], "valid_to": [None],
    }), index_name="SP500", source="t")
    store.import_prices(pd.DataFrame({
        "ticker": ["AAPL"], "date": ["2024-01-31"], "close": [100.0],
    }), source="t")
    cov = store.coverage_report("SP500", start="2024-01-01", end="2024-01-31", freq="ME")
    assert len(cov) == 1
    assert cov.iloc[0]["universe_size"] == 1
    assert cov.iloc[0]["priced_symbols"] == 1
    assert cov.iloc[0]["price_coverage"] == 1.0
    q = store.quality_report()
    assert q["duplicate_price_rows"] == 0
    assert q["invalid_price_rows"] == 0


def test_read_prices_file_long_and_wide(tmp_path):
    long_csv = tmp_path / "long.csv"
    long_csv.write_text("date,ticker,close,adj_close\n2024-01-02,AAPL,100,90\n", encoding="utf-8")
    df = read_prices_file(long_csv)
    assert df.iloc[0]["ticker"] == "AAPL"
    assert df.iloc[0]["source"] == "long"
    wide_csv = tmp_path / "wide.csv"
    wide_csv.write_text("date,AAPL,MSFT\n2024-01-02,100,200\n2024-01-03,101,201\n", encoding="utf-8")
    wdf = read_prices_file(wide_csv, wide=True, source="wide_src")
    assert set(wdf["ticker"]) == {"AAPL", "MSFT"}
    assert len(wdf) == 4
    assert (wdf["source"] == "wide_src").all()


def test_cli_quality_runs(tmp_path, capsys):
    rc = main(["--data-dir", str(tmp_path), "quality"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert "price_rows" in data


def test_fja_start_end_intervals_converts_inclusive_end(tmp_path):
    csv = tmp_path / "start_end.csv"
    csv.write_text(
        "ticker,start_date,end_date\n"
        "AAPL,2000-01-03,\n"
        "OLD,2010-01-04,2015-06-30\n",
        encoding="utf-8",
    )
    from pit_equities.providers.universe import fja_start_end_intervals
    df = fja_start_end_intervals(csv)
    old = df[df.symbol == "OLD"].iloc[0]
    assert str(old["valid_from"]) == "2010-01-04"
    assert str(old["valid_to"]) == "2015-07-01"  # end inclusivo -> exclusivo +1 dia
    aapl = df[df.symbol == "AAPL"].iloc[0]
    assert pd.isna(aapl["valid_to"])


def test_company_tickers_links_symbol_to_cik_and_fundamentals(tmp_path):
    from pit_equities.providers import sec_company_tickers
    payload = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": 789019, "ticker": "MSFT", "title": "Microsoft Corp"},
    }
    parsed = sec_company_tickers.parse_company_tickers(payload)
    assert len(parsed["securities"]) == 2
    store = PitStore(tmp_path / "pit.duckdb")
    zpath = _make_fsds_zip(tmp_path)
    sec_fsds.import_fsds_zip(store, zpath, "2024q1")
    # importa mapa atual ticker->CIK e resolve símbolo -> fundamentos as-of
    from pit_equities.providers.sec_company_tickers import import_company_tickers_file
    ct = tmp_path / "company_tickers.json"
    ct.write_text(json.dumps(payload), encoding="utf-8")
    import_company_tickers_file(store, ct)
    map_df = store.resolve_symbols(["aapl"], as_of="2024-01-10")
    assert map_df.iloc[0]["cik"] == "0000320193"
    df = store.fundamentals_for_symbols_as_of("2024-01-10", ["AAPL"], tags=["Assets"])
    assert not df.empty
    assert df.iloc[0]["symbol"] == "AAPL"
    assert df.iloc[0]["value"] == pytest.approx(352600000000.0)


def test_resolve_symbols_prefers_exact_entity_on_ticker_reuse(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    now = pd.Timestamp("2024-01-01")
    store.import_securities(pd.DataFrame([
        {"entity_id": "CIK0000000001", "cik": "0000000001", "symbol": "XYZ",
         "name": "Old Co", "source": "t", "updated_at": now - pd.Timedelta(days=10)},
        {"entity_id": "CIK0000000002", "cik": "0000000002", "symbol": "XYZ",
         "name": "New Co", "source": "t", "updated_at": now},
    ]))
    store.import_aliases(pd.DataFrame([
        {"symbol": "XYZ", "entity_id": "CIK0000000001", "valid_from": "2020-01-01",
         "valid_to": "2023-12-31", "source": "t"},
        {"symbol": "XYZ", "entity_id": "CIK0000000002", "valid_from": "2024-01-01",
         "valid_to": None, "source": "t"},
    ]))
    old = store.resolve_symbols(["XYZ"], as_of="2021-01-01")
    assert old.iloc[0]["cik"] == "0000000001"
    new = store.resolve_symbols(["XYZ"], as_of="2024-06-01")
    assert new.iloc[0]["cik"] == "0000000002"
    # string única não itera caracteres
    assert store.resolve_symbols("XYZ", as_of="2024-06-01").iloc[0]["cik"] == "0000000002"


def test_cik_accepts_int_and_single_symbol_str(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    zpath = _make_fsds_zip(tmp_path)
    sec_fsds.import_fsds_zip(store, zpath, "2024q1")
    assert len(store.fundamentals_as_of("2023-12-31", cik=320193, tags=["Assets"])) == 1
    assert len(store.filings_as_of("2023-12-31", cik=320193)) == 1
    ct = tmp_path / "ct.json"
    ct.write_text(json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}}))
    from pit_equities.providers.sec_company_tickers import import_company_tickers_file
    import_company_tickers_file(store, ct)
    df = store.fundamentals_for_symbols_as_of("2023-12-31", "AAPL", tags=["Assets"])
    assert not df.empty and df.iloc[0]["symbol"] == "AAPL"


def test_invalid_as_of_raises_and_empty_import_is_noop(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    store.import_prices(pd.DataFrame({
        "ticker": ["A"], "date": ["2024-01-02"], "close": [1.0],
    }), source="s")
    with pytest.raises(ValueError):
        store.prices_as_of(["A"], as_of="data-invalida")
    with pytest.raises(ValueError):
        store.universe_as_of("SP500", "not-a-date")
    # importar DataFrame vazio não apaga o source existente
    assert store.import_prices(pd.DataFrame(), source="s") == 0
    assert store.quality_report()["price_rows"] == 1


def test_security_as_of_ignores_ingestion_timestamp(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    store.import_securities(pd.DataFrame([
        {"entity_id": "CIK1", "cik": "0000000001", "symbol": "AAA", "name": "AAA Co",
         "source": "t", "updated_at": "2026-01-01"},
    ]))
    df = store.security_as_of("AAA", as_of="2020-01-01")
    assert len(df) == 1 and df.iloc[0]["name"] == "AAA Co"


def test_date_validation_covers_resolve_ticker_changes_and_coverage(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    with pytest.raises(ValueError):
        store.resolve_ticker("AAPL", as_of="not-a-date")
    with pytest.raises(ValueError):
        store.universe_changes("SP500", start="not-a-date")
    with pytest.raises(ValueError):
        store.coverage_report("SP500", end="not-a-date")
    with pytest.raises(ValueError):
        store.prices_as_of(["AAPL"], start="not-a-date")
    with pytest.raises(ValueError):
        store.fundamentals_as_of("not-a-date")
    with pytest.raises(ValueError):
        store.filings_as_of("not-a-date")


def test_resolve_symbols_fallback_rules_and_null_alias_order(tmp_path):
    store = PitStore(tmp_path / "pit.duckdb")
    t1 = pd.Timestamp("2026-01-01")
    t2 = pd.Timestamp("2026-02-01")
    # entidade sem linha em securities -> fallback por símbolo
    store.import_aliases(pd.DataFrame([
        {"symbol": "ORPH", "entity_id": "CIK0000000999", "source": "t", "retrieved_at": t1},
    ]))
    store.import_securities(pd.DataFrame([
        {"entity_id": "CIK0000000001", "cik": "0000000001", "symbol": "ORPH",
         "name": "Other Co", "source": "t", "updated_at": t2},
    ]))
    out = store.resolve_symbols(["ORPH"], as_of="2026-02-01")
    assert out.iloc[0]["cik"] == "0000000001"
    # entidade presente em securities mas com cik nulo NÃO cai no fallback de outra empresa
    store.import_securities(pd.DataFrame([
        {"entity_id": "CIK0000000888", "cik": None, "symbol": "NOCIK",
         "name": "No Cik Entity", "source": "t", "updated_at": t2},
        {"entity_id": "CIK0000000777", "cik": "0000000777", "symbol": "NOCIK",
         "name": "Wrong Fallback", "source": "t", "updated_at": t2},
    ]))
    store.import_aliases(pd.DataFrame([
        {"symbol": "NOCIK", "entity_id": "CIK0000000888", "source": "t", "retrieved_at": t1},
    ]))
    out2 = store.resolve_symbols(["NOCIK"], as_of="2026-02-01")
    assert pd.isna(out2.iloc[0]["cik"])
    # aliases sem vigência: desempata por retrieved_at mais recente
    store.import_aliases(pd.DataFrame([
        {"symbol": "DUP", "entity_id": "CIK0000000001", "source": "old", "retrieved_at": t1},
        {"symbol": "DUP", "entity_id": "CIK0000000002", "source": "new", "retrieved_at": t2},
    ]))
    out3 = store.resolve_symbols(["DUP"], as_of="2026-02-01")
    assert out3.iloc[0]["entity_id"] == "CIK0000000002"


def test_quarter_range_and_loaded_quarters(tmp_path):
    from pit_equities.providers.sec_fsds import quarter_range
    assert quarter_range("2023q4", "2024q2") == ["2023q4", "2024q1", "2024q2"]
    with pytest.raises(ValueError):
        quarter_range("2024q2", "2024q1")
    store = PitStore(tmp_path / "pit.duckdb")
    assert store.loaded_quarters() == []
    store.log_ingest("sec_fsds", "2024q1", "url", 10, "x")
    assert store.has_ingest("sec_fsds", "2024q1")
    assert store.loaded_quarters() == ["2024q1"]


def test_quarter_normalization_rejects_invalid_and_pads_year():
    from pit_equities.providers.sec_fsds import fsds_url, normalize_quarter, quarter_range
    assert normalize_quarter("2024Q4") == "2024q4"
    for bad in ["2024q0", "2024q5", "2008q4", "24q1", "abcd"]:
        with pytest.raises(ValueError):
            normalize_quarter(bad)
        with pytest.raises(ValueError):
            fsds_url(bad)
    with pytest.raises(ValueError):
        quarter_range("0999q4", "1000q1")
    assert quarter_range("2009q4", "2010q1") == ["2009q4", "2010q1"]


def test_import_fsds_zip_fast_matches_pandas_import(tmp_path):
    z = _make_fsds_zip(tmp_path)
    store = PitStore(tmp_path / "fast.duckdb")
    counts = sec_fsds.import_fsds_zip_fast(store, z, "2024q1")
    assert counts == {"filings": 3, "fundamentals": 4}
    # consultas PIT funcionam no caminho rápido (mesmo comportamento do parser pandas)
    df = store.fundamentals_as_of("2023-12-31", cik=320193, tags=["Assets"])
    assert len(df) == 1 and df.iloc[0]["value"] == pytest.approx(352583000000.0)
    df2 = store.fundamentals_as_of("2024-01-10", cik=320193, tags=["Assets"])
    assert df2.iloc[0]["value"] == pytest.approx(352600000000.0)
    assert store.has_ingest("sec_fsds", "2024q1")
    assert store.loaded_quarters() == ["2024q1"]
    # accepted com sufixo .0 do FSDS real precisa ser preservado (não NULL)
    f = store.filings_as_of("2024-02-03", cik="320193", forms=["10-K/A"])
    assert pd.notna(f.iloc[0]["accepted_at"])
    assert f.iloc[0]["prevrpt"] == False  # noqa: E712
