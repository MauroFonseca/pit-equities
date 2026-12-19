"""Armazenamento local bitemporal em DuckDB.

Modelo temporal:
- `universe_membership`: intervalos [valid_from, valid_to) por índice/símbolo
  (`valid_to` NULL = aberto). A consulta `universe_as_of(D)` devolve quem era
  membro no fechamento de D.
- `prices`: barras diárias; `prices_as_of(..., as_of=D)` só devolve datas <= D.
- `filings` / `fundamentals`: dados as-filed da SEC com `filed_date` e
  `accepted_at`; `fundamentals_as_of(D)` só enxerga submissões com
  `filed_date <= D` e escolhe, para cada período, o valor mais recente
  CONHECIDO até D (nunca uma restatement posterior).
- `ticker_aliases` / `securities`: identidade histórica; nunca junte só por
  ticker sem checar vigência/reciclagem.

Nenhum dado de terceiros é embutido no pacote: o usuário baixa/importa os
dados localmente (ver providers e CLI).
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

import duckdb
import pandas as pd

from .schema import SCHEMA_SQL

PRICE_COLUMNS = [
    "ticker", "date", "open", "high", "low", "close", "adj_close", "volume",
    "dividends", "stock_splits", "source", "ingested_at",
]
FILING_COLUMNS = [
    "source", "adsh", "cik", "name", "sic", "form", "filed_date", "accepted_at",
    "period", "fy", "fp", "prevrpt", "detail", "instance", "primary_document",
    "items", "description", "url", "ingested_at",
]
FUND_COLUMNS = [
    "source", "adsh", "tag", "version", "ddate", "qtrs", "uom", "segments",
    "coreg", "value", "footnote", "ingested_at",
]


def _as_date(value: Any) -> Optional[date]:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    ts = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(ts) else ts.date()


def _as_timestamp(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    ts = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(ts) else ts.to_pydatetime()


def _need_date(value: Any, name: str) -> Optional[date]:
    if value is None:
        return None
    d = _as_date(value)
    if d is None:
        raise ValueError(f"{name} inválida: {value!r}")
    return d


def _normalize_ciks(cik: Any) -> Optional[List[str]]:
    from numbers import Integral
    if cik is None:
        return None
    if isinstance(cik, (str, Integral)):
        vals = [cik]
    else:
        vals = list(cik)
    out: List[str] = []
    for c in vals:
        text = str(c).strip()
        if not text:
            continue
        out.append(text.zfill(10) if text.isdigit() else text)
    return out


def _clean_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    s = str(value).strip()
    return s or None


class PitStore:
    """Banco local point-in-time.

    Parâmetros
    ----------
    path_or_dir: caminho para um arquivo `.duckdb` OU diretório; se diretório,
        usa `<dir>/pit_equities.duckdb`.
    """

    def __init__(self, path_or_dir: str | Path = "data"):
        p = Path(path_or_dir)
        if p.suffix.lower() == ".duckdb" or p.suffix.lower() == ".db":
            self.db_path = p
        else:
            self.db_path = p / "pit_equities.duckdb"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self):
        return duckdb.connect(str(self.db_path))

    def _init_schema(self) -> None:
        con = self._connect()
        try:
            con.execute(SCHEMA_SQL)
        finally:
            con.close()

    # ------------------------------------------------------------------ writes
    @staticmethod
    def _insert_df(con, df: pd.DataFrame, table: str, columns: List[str]) -> int:
        if df is None or df.empty:
            return 0
        work = df.copy()
        for col in columns:
            if col not in work.columns:
                work[col] = None
        work = work[columns]
        con.register("_pit_insert_df", work)
        try:
            col_list = ", ".join(columns)
            con.execute(f"INSERT INTO {table} ({col_list}) SELECT {col_list} FROM _pit_insert_df")
        finally:
            con.unregister("_pit_insert_df")
        return len(work)

    def import_securities(self, df: pd.DataFrame, replace_source: Optional[str] = None) -> int:
        if df is None or df.empty:
            return 0
        cols = ["entity_id", "cik", "figi", "symbol", "name", "exchange",
                "share_class", "source", "updated_at"]
        work = df.copy()
        if "updated_at" not in work:
            work["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        con = self._connect()
        try:
            con.begin()
            if replace_source:
                con.execute("DELETE FROM securities WHERE source = ?", [replace_source])
            n = self._insert_df(con, work, "securities", cols)
            con.commit()
            return n
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def import_aliases(self, df: pd.DataFrame, replace_source: Optional[str] = None) -> int:
        if df is None or df.empty:
            return 0
        cols = ["symbol", "entity_id", "valid_from", "valid_to", "source", "retrieved_at"]
        work = df.copy()
        if "retrieved_at" not in work:
            work["retrieved_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        for c in ("valid_from", "valid_to"):
            if c in work:
                work[c] = work[c].map(_as_date)
        con = self._connect()
        try:
            con.begin()
            if replace_source:
                con.execute("DELETE FROM ticker_aliases WHERE source = ?", [replace_source])
            n = self._insert_df(con, work, "ticker_aliases", cols)
            con.commit()
            return n
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def import_universe(self, df: pd.DataFrame, index_name: str,
                        source: str, replace: bool = True) -> int:
        """Importa intervalos de universidade [valid_from, valid_to)."""
        if df is None or df.empty:
            return 0
        cols = ["index_name", "symbol", "entity_id", "valid_from", "valid_to",
                "source", "retrieved_at"]
        work = df.copy()
        work["index_name"] = index_name
        work["source"] = work.get("source", source)
        if "entity_id" not in work:
            work["entity_id"] = work["symbol"]
        if "retrieved_at" not in work:
            work["retrieved_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        work["valid_from"] = work["valid_from"].map(_as_date)
        if "valid_to" in work:
            work["valid_to"] = work["valid_to"].map(_as_date)
        else:
            work["valid_to"] = None
        con = self._connect()
        try:
            con.begin()
            if replace:
                con.execute(
                    "DELETE FROM universe_membership WHERE index_name = ? AND source = ?",
                    [index_name, source],
                )
            n = self._insert_df(con, work, "universe_membership", cols)
            con.commit()
            return n
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def import_prices(self, df: pd.DataFrame, source: str, replace: bool = True) -> int:
        if df is None or df.empty:
            return 0
        cols = PRICE_COLUMNS
        work = df.copy()
        if "ticker" not in work and "symbol" in work:
            work = work.rename(columns={"symbol": "ticker"})
        work["ticker"] = work["ticker"].astype(str).str.upper().str.strip()
        work["date"] = work["date"].map(_as_date)
        work = work[work["date"].notna()]
        numeric = ["open", "high", "low", "close", "adj_close", "volume",
                   "dividends", "stock_splits"]
        for col in numeric:
            if col not in work:
                work[col] = None
            work[col] = pd.to_numeric(work[col], errors="coerce")
        if "adj_close" not in df.columns:
            work["adj_close"] = work["close"]
        work["source"] = work.get("source", source)
        if "ingested_at" not in work:
            work["ingested_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        con = self._connect()
        try:
            con.begin()
            if replace:
                con.execute("DELETE FROM prices WHERE source = ?", [source])
            n = self._insert_df(con, work, "prices", cols)
            con.commit()
            return n
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def import_filings(self, df: pd.DataFrame, source: str, replace: bool = True) -> int:
        if df is None or df.empty:
            return 0
        cols = FILING_COLUMNS
        work = df.copy()
        work["source"] = work.get("source", source)
        for col in ("filed_date", "period"):
            if col in work:
                work[col] = work[col].map(_as_date)
        if "accepted_at" in work:
            work["accepted_at"] = work["accepted_at"].map(_as_timestamp)
        if "ingested_at" not in work:
            work["ingested_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        con = self._connect()
        try:
            con.begin()
            if replace:
                con.execute("DELETE FROM filings WHERE source = ?", [source])
            n = self._insert_df(con, work, "filings", cols)
            con.commit()
            return n
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def delete_fundamentals_source(self, source: str) -> None:
        con = self._connect()
        try:
            con.execute("DELETE FROM fundamentals WHERE source = ?", [source])
        finally:
            con.close()

    def import_fundamentals(self, df: pd.DataFrame, source: str,
                            replace: bool = True) -> int:
        if df is None or df.empty:
            return 0
        cols = FUND_COLUMNS
        work = df.copy()
        work["source"] = work.get("source", source)
        if "ddate" in work:
            work["ddate"] = work["ddate"].map(_as_date)
        if "qtrs" in work:
            work["qtrs"] = pd.to_numeric(work["qtrs"], errors="coerce").astype("Int64")
        if "value" in work:
            work["value"] = pd.to_numeric(work["value"], errors="coerce")
        if "ingested_at" not in work:
            work["ingested_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
        con = self._connect()
        try:
            con.begin()
            if replace:
                con.execute("DELETE FROM fundamentals WHERE source = ?", [source])
            n = self._insert_df(con, work, "fundamentals", cols)
            con.commit()
            return n
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def log_ingest(self, dataset: str, source_key: str, source_url: str = "",
                   rows: int = 0, checksum: str = "") -> None:
        con = self._connect()
        try:
            con.execute(
                "INSERT INTO ingest_log VALUES (?, ?, ?, ?, ?, ?)",
                [dataset, source_key, source_url,
                 datetime.now(timezone.utc).replace(tzinfo=None), int(rows), checksum],
            )
        finally:
            con.close()

    def has_ingest(self, dataset: str, source_key: str) -> bool:
        con = self._connect()
        try:
            row = con.execute(
                "SELECT COUNT(*) FROM ingest_log WHERE dataset = ? AND source_key = ?",
                [dataset, source_key],
            ).fetchone()
            return bool(row and row[0])
        finally:
            con.close()

    def loaded_quarters(self) -> list[str]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT DISTINCT source_key FROM ingest_log WHERE dataset = 'sec_fsds' ORDER BY source_key"
            ).fetchall()
            return [r[0] for r in rows]
        finally:
            con.close()

    def set_meta(self, key: str, value: str) -> None:
        con = self._connect()
        try:
            con.execute("DELETE FROM meta WHERE key = ?", [key])
            con.execute("INSERT INTO meta VALUES (?, ?)", [key, str(value)])
        finally:
            con.close()

    # ------------------------------------------------------------------- reads
    def universe_as_of(self, index_name: str, as_of: str | date) -> pd.DataFrame:
        """Constituintes do índice no fechamento de `as_of`."""
        d = _need_date(as_of, "as_of")
        con = self._connect()
        try:
            return con.execute(
                """
                SELECT index_name, symbol, entity_id, valid_from, valid_to, source
                FROM universe_membership
                WHERE index_name = ?
                  AND valid_from <= ?
                  AND (valid_to IS NULL OR valid_to > ?)
                ORDER BY symbol
                """,
                [index_name, d, d],
            ).df()
        finally:
            con.close()

    def universe_intervals(self, index_name: str, source: str | None = None) -> pd.DataFrame:
        """Todos os intervalos [valid_from, valid_to) de um índice (para máscaras)."""
        conds = ["index_name = ?"]
        params: List[Any] = [index_name]
        if source is not None:
            conds.append("source = ?")
            params.append(source)
        con = self._connect()
        try:
            return con.execute(
                f"""SELECT index_name, symbol, entity_id, valid_from, valid_to, source
                    FROM universe_membership
                    WHERE {' AND '.join(conds)}
                    ORDER BY symbol, valid_from""",
                params,
            ).df()
        finally:
            con.close()

    def universe_changes(self, index_name: str, start: str | date | None = None,
                         end: str | date | None = None) -> pd.DataFrame:
        """Eventos de entrada/saída (início/fim de intervalo) no período."""
        conds = ["index_name = ?"]
        params: List[Any] = [index_name]
        start_d = _need_date(start, "start")
        end_d = _need_date(end, "end")
        if start_d is not None:
            conds.append("valid_from >= ?")
            params.append(start_d)
        if end_d is not None:
            conds.append("valid_from <= ?")
            params.append(end_d)
        con = self._connect()
        try:
            return con.execute(
                f"""SELECT index_name, symbol, entity_id, valid_from, valid_to, source
                    FROM universe_membership
                    WHERE {' AND '.join(conds)}
                    ORDER BY valid_from, symbol""",
                params,
            ).df()
        finally:
            con.close()

    def prices_as_of(self, tickers: Sequence[str] | str | None = None,
                     start: str | date | None = None,
                     end: str | date | None = None,
                     as_of: str | date | None = None,
                     adjusted: bool = True) -> pd.DataFrame:
        """Barras diárias até `as_of` (inclusive), em formato longo.

        Se `adjusted=True`, devolve `close` = `adj_close` na coluna `close` e mantém
        o preço bruto em `raw_close`; se False, devolve o preço bruto em `close`.
        Datas posteriores a `as_of` nunca aparecem.
        """
        if isinstance(tickers, str):
            tickers = [tickers]
        if tickers is not None:
            tickers = [str(t).upper().strip() for t in tickers]
        end_d = _need_date(end, "end")
        as_of_d = _need_date(as_of, "as_of")
        start_d = _need_date(start, "start")
        eff_end = min([d for d in (end_d, as_of_d) if d is not None], default=None)
        if eff_end is None:
            eff_end = date.today()
        conds = ["date <= ?"]
        params: List[Any] = [eff_end]
        if start_d is not None:
            conds.append("date >= ?")
            params.append(start_d)
        if tickers is not None:
            if not tickers:
                return pd.DataFrame(columns=[
                    "ticker", "date", "open", "high", "low", "close", "raw_close",
                    "volume", "dividends", "stock_splits", "source",
                ])
            placeholders = ", ".join(["?"] * len(tickers))
            conds.append(f"ticker IN ({placeholders})")
            params.extend(tickers)
        price_col = "COALESCE(adj_close, close) AS close" if adjusted else "close"
        raw_col = "close AS raw_close" if adjusted else "close AS raw_close"
        con = self._connect()
        try:
            return con.execute(
                f"""
                SELECT ticker, date, open, high, low, {price_col}, {raw_col},
                       volume, dividends, stock_splits, source
                FROM prices
                WHERE {' AND '.join(conds)}
                ORDER BY date, ticker
                """,
                params,
            ).df()
        finally:
            con.close()

    def prices_wide(self, tickers: Sequence[str] | str | None = None,
                    start: str | date | None = None,
                    end: str | date | None = None,
                    as_of: str | date | None = None,
                    adjusted: bool = True) -> pd.DataFrame:
        long = self.prices_as_of(tickers, start=start, end=end, as_of=as_of, adjusted=adjusted)
        if long.empty:
            return pd.DataFrame()
        return long.pivot_table(index="date", columns="ticker", values="close", aggfunc="last").sort_index()

    def fundamentals_as_of(self, as_of: str | date, cik: str | Sequence[str] | None = None,
                           tags: Sequence[str] | None = None,
                           forms: Sequence[str] | None = None,
                           latest: bool = True) -> pd.DataFrame:
        """Fatos as-filed conhecidos até `as_of` (nunca aceitos depois dessa data).

        Por padrão (`latest=True`), para cada (cik, tag, ddate, qtrs, uom,
        segments, coreg) devolve o fato mais recente publicado até `as_of`
        (comparando `filed_date`, `accepted_at`, `adsh` — uma restatement
        posterior não aparece antes da sua própria data).
        """
        d = _need_date(as_of, "as_of")
        conds = ["f.filed_date <= ?"]
        params: List[Any] = [d]
        ciks = _normalize_ciks(cik)
        if ciks is not None:
            if not ciks:
                return pd.DataFrame()
            placeholders = ", ".join(["?"] * len(ciks))
            conds.append(f"f.cik IN ({placeholders})")
            params.extend(ciks)
        if tags:
            placeholders = ", ".join(["?"] * len(tags))
            conds.append(f"u.tag IN ({placeholders})")
            params.extend(list(tags))
        if forms:
            placeholders = ", ".join(["?"] * len(forms))
            conds.append(f"f.form IN ({placeholders})")
            params.extend(list(forms))
        base = f"""
            SELECT f.cik, f.name, f.sic, f.form, f.filed_date, f.accepted_at,
                   f.period, f.fy, f.fp, f.prevrpt, u.adsh, u.tag, u.version,
                   u.ddate, u.qtrs, u.uom, u.segments, u.coreg, u.value, u.footnote
            FROM fundamentals u
            JOIN filings f ON f.adsh = u.adsh AND f.source = u.source
            WHERE {' AND '.join(conds)}
        """
        if latest:
            sql = f"""
                SELECT * FROM ({base}) q
                QUALIFY ROW_NUMBER() OVER (
                    PARTITION BY q.cik, q.tag, q.ddate, q.qtrs, q.uom,
                                 COALESCE(q.segments, ''), COALESCE(q.coreg, '')
                    ORDER BY q.filed_date DESC, q.accepted_at DESC, q.adsh DESC
                ) = 1
                ORDER BY q.cik, q.ddate, q.tag
            """
        else:
            sql = f"SELECT * FROM ({base}) q ORDER BY q.cik, q.filed_date, q.ddate, q.tag"
        con = self._connect()
        try:
            return con.execute(sql, params).df()
        finally:
            con.close()

    def filings_as_of(self, as_of: str | date, cik: str | Sequence[str] | None = None,
                      forms: Sequence[str] | None = None,
                      since: str | date | None = None) -> pd.DataFrame:
        """Submissões conhecidas até `as_of` (deduplica fontes por `adsh`)."""
        d = _need_date(as_of, "as_of")
        conds = ["filed_date <= ?"]
        params: List[Any] = [d]
        if since is not None:
            conds.append("filed_date >= ?")
            params.append(_need_date(since, "since"))
        ciks = _normalize_ciks(cik)
        if ciks is not None:
            if not ciks:
                return pd.DataFrame()
            placeholders = ", ".join(["?"] * len(ciks))
            conds.append(f"cik IN ({placeholders})")
            params.extend(ciks)
        if forms:
            placeholders = ", ".join(["?"] * len(forms))
            conds.append(f"form IN ({placeholders})")
            params.extend(list(forms))
        con = self._connect()
        try:
            return con.execute(
                f"""
                SELECT * FROM filings
                WHERE {' AND '.join(conds)}
                QUALIFY ROW_NUMBER() OVER (
                    PARTITION BY adsh
                    ORDER BY CASE WHEN source = 'sec_fsds' THEN 0 ELSE 1 END, filed_date
                ) = 1
                ORDER BY filed_date DESC, adsh DESC
                """,
                params,
            ).df()
        finally:
            con.close()

    def resolve_ticker(self, symbol: str, as_of: str | date | None = None) -> Optional[str]:
        """Resolve o entity_id de um símbolo na data (None se não mapeado).

        Aliases sem vigência (valid_from/valid_to NULL, ex.: import de
        submissions atuais) não têm resolução histórica confiável; nesse caso o
        desempate é por `retrieved_at` mais recente e depois entity_id.
        """
        d = _need_date(as_of, "as_of") or date.today()
        con = self._connect()
        try:
            row = con.execute(
                """
                SELECT entity_id FROM ticker_aliases
                WHERE UPPER(symbol) = UPPER(?)
                  AND (valid_from IS NULL OR valid_from <= ?)
                  AND (valid_to IS NULL OR valid_to > ?)
                ORDER BY CASE WHEN valid_from IS NULL THEN 1 ELSE 0 END,
                         valid_from DESC, retrieved_at DESC NULLS LAST, entity_id
                LIMIT 1
                """,
                [symbol, d, d],
            ).fetchone()
            if row:
                return row[0]
        finally:
            con.close()
        return None

    def resolve_symbols(self, symbols: Sequence[str] | str,
                        as_of: str | date | None = None) -> pd.DataFrame:
        """Mapeia símbolos para (entity_id, cik) na data informada.

        Prioriza SEMPRE o vínculo exato alias.entity_id -> securities.entity_id
        (evita atribuir o CIK da empresa nova quando um ticker foi reutilizado);
        o fallback por símbolo só é usado se não houver security para a entidade.
        Aliases sem vigência (NULL) são desempatados por `retrieved_at` mais
        recente e entity_id (limitação de resolução histórica quando a fonte não
        traz datas de vigência).
        """
        if isinstance(symbols, str):
            symbols = [symbols]
        d = _need_date(as_of, "as_of") or date.today()
        syms = [str(s).upper().strip() for s in symbols]
        if not syms:
            return pd.DataFrame(columns=["symbol", "entity_id", "cik", "name"])
        con = self._connect()
        try:
            placeholders = ", ".join(["?"] * len(syms))
            aliases = con.execute(
                f"""
                SELECT UPPER(a.symbol) AS symbol, a.entity_id, a.valid_from, a.valid_to,
                       a.retrieved_at
                FROM ticker_aliases a
                WHERE UPPER(a.symbol) IN ({placeholders})
                  AND (a.valid_from IS NULL OR a.valid_from <= ?)
                  AND (a.valid_to IS NULL OR a.valid_to > ?)
                ORDER BY UPPER(a.symbol),
                         CASE WHEN a.valid_from IS NULL THEN 1 ELSE 0 END,
                         a.valid_from DESC, a.retrieved_at DESC NULLS LAST, a.entity_id
                """,
                syms + [d, d],
            ).df()
            rows = []
            seen = set()
            for rec in aliases.itertuples(index=False):
                sym = str(rec.symbol).upper().strip()
                if sym in seen:
                    continue
                seen.add(sym)
                # Presença da entidade em securities (mesmo com cik nulo) impede
                # o fallback por símbolo de pegar o CIK de outra empresa.
                sec = con.execute(
                    """SELECT cik, name FROM securities
                       WHERE entity_id = ?
                       ORDER BY CASE WHEN cik IS NOT NULL THEN 0 ELSE 1 END,
                                updated_at DESC NULLS LAST LIMIT 1""",
                    [rec.entity_id],
                ).fetchone()
                if sec is None:
                    sec = con.execute(
                        """SELECT cik, name FROM securities
                           WHERE UPPER(symbol) = ? AND cik IS NOT NULL
                           ORDER BY updated_at DESC NULLS LAST LIMIT 1""",
                        [sym],
                    ).fetchone()
                cik_val, name_val = (sec[0], sec[1]) if sec else (None, None)
                rows.append({"symbol": sym, "entity_id": rec.entity_id,
                             "cik": cik_val, "name": name_val})
            return pd.DataFrame(rows, columns=["symbol", "entity_id", "cik", "name"])
        finally:
            con.close()

    def fundamentals_for_symbols_as_of(self, as_of: str | date,
                                       symbols: Sequence[str],
                                       tags: Sequence[str] | None = None,
                                       forms: Sequence[str] | None = None) -> pd.DataFrame:
        """Atalho: resolve símbolos->CIKs (aliases) e consulta fundamentos as-of."""
        if isinstance(symbols, str):
            symbols = [symbols]
        mapping = self.resolve_symbols(symbols, as_of=as_of)
        ciks = sorted(set(mapping["cik"].dropna().astype(str)))
        if not ciks:
            return pd.DataFrame()
        df = self.fundamentals_as_of(as_of, cik=ciks, tags=tags, forms=forms)
        sym_by_cik = mapping.dropna(subset=["cik"]).drop_duplicates("cik").set_index("cik")["symbol"].to_dict()
        df.insert(0, "symbol", df["cik"].map(sym_by_cik))
        return df

    def security_as_of(self, symbol: str, as_of: str | date | None = None) -> pd.DataFrame:
        """Metadados atuais do símbolo (não é bitemporal: use resolve_symbols/ticker_aliases para histórico)."""
        con = self._connect()
        try:
            return con.execute(
                """
                SELECT * FROM securities
                WHERE UPPER(symbol) = UPPER(?)
                ORDER BY updated_at DESC NULLS LAST
                """,
                [symbol],
            ).df()
        finally:
            con.close()

    # ------------------------------------------------------------------ reports
    def coverage_report(self, index_name: str = "SP500",
                        start: str | date | None = None,
                        end: str | date | None = None,
                        freq: str = "ME") -> pd.DataFrame:
        """Cobertura de preços por data de amostra (padrão: fim de mês)."""
        start_arg = _need_date(start, "start")
        end_arg = _need_date(end, "end")
        con = self._connect()
        try:
            bounds = con.execute(
                "SELECT MIN(valid_from), MAX(COALESCE(valid_to, CURRENT_DATE)) "
                "FROM universe_membership WHERE index_name = ?",
                [index_name],
            ).fetchone()
        finally:
            con.close()
        if not bounds or bounds[0] is None:
            return pd.DataFrame(columns=["date", "universe_size", "priced_symbols", "price_coverage"])
        start_d = start_arg or _as_date(bounds[0])
        end_d = end_arg or _as_date(bounds[1])
        sample_dates = pd.date_range(start_d, end_d, freq=freq).date
        rows = []
        for sample in sample_dates:
            members = self.universe_as_of(index_name, sample)
            n = len(members)
            symbols = members["symbol"].astype(str).str.upper().tolist() if n else []
            priced = 0
            if symbols:
                con = self._connect()
                try:
                    placeholders = ", ".join(["?"] * len(symbols))
                    priced = con.execute(
                        f"""SELECT COUNT(DISTINCT ticker) FROM prices
                            WHERE ticker IN ({placeholders})
                              AND date <= ? AND date >= ?""",
                        symbols + [sample, sample - timedelta(days=7)],
                    ).fetchone()[0]
                finally:
                    con.close()
            rows.append({
                "date": sample,
                "universe_size": n,
                "priced_symbols": int(priced),
                "price_coverage": round(priced / n, 4) if n else 0.0,
            })
        return pd.DataFrame(rows)

    def quality_report(self) -> Dict[str, Any]:
        con = self._connect()
        try:
            def scalar(sql: str, params: Optional[List[Any]] = None):
                return con.execute(sql, params or []).fetchone()[0]
            return {
                "securities_rows": scalar("SELECT COUNT(*) FROM securities"),
                "universe_rows": scalar("SELECT COUNT(*) FROM universe_membership"),
                "universe_symbols": scalar("SELECT COUNT(DISTINCT symbol) FROM universe_membership"),
                "price_rows": scalar("SELECT COUNT(*) FROM prices"),
                "price_symbols": scalar("SELECT COUNT(DISTINCT ticker) FROM prices"),
                "price_min_date": scalar("SELECT MIN(date) FROM prices"),
                "price_max_date": scalar("SELECT MAX(date) FROM prices"),
                "duplicate_price_rows": scalar(
                    "SELECT COUNT(*) FROM (SELECT ticker, date, source, COUNT(*) c "
                    "FROM prices GROUP BY 1,2,3 HAVING c > 1)"
                ),
                "invalid_price_rows": scalar(
                    "SELECT COUNT(*) FROM prices WHERE close IS NOT NULL AND close <= 0"
                ),
                "filing_rows": scalar("SELECT COUNT(*) FROM filings"),
                "fundamental_rows": scalar("SELECT COUNT(*) FROM fundamentals"),
                "orphan_fundamental_rows": scalar(
                    "SELECT COUNT(*) FROM fundamentals u LEFT JOIN filings f "
                    "ON f.adsh=u.adsh AND f.source=u.source WHERE f.adsh IS NULL"
                ),
            }
        finally:
            con.close()
