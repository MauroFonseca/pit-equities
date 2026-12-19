"""Schema DuckDB e constantes do projeto."""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS securities (
    entity_id VARCHAR,
    cik VARCHAR,
    figi VARCHAR,
    symbol VARCHAR,
    name VARCHAR,
    exchange VARCHAR,
    share_class VARCHAR,
    source VARCHAR,
    updated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ticker_aliases (
    symbol VARCHAR,
    entity_id VARCHAR,
    valid_from DATE,
    valid_to DATE,
    source VARCHAR,
    retrieved_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS universe_membership (
    index_name VARCHAR,
    symbol VARCHAR,
    entity_id VARCHAR,
    valid_from DATE,
    valid_to DATE,
    source VARCHAR,
    retrieved_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS prices (
    ticker VARCHAR,
    date DATE,
    open DOUBLE,
    high DOUBLE,
    low DOUBLE,
    close DOUBLE,
    adj_close DOUBLE,
    volume DOUBLE,
    dividends DOUBLE,
    stock_splits DOUBLE,
    source VARCHAR,
    ingested_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS filings (
    source VARCHAR,
    adsh VARCHAR,
    cik VARCHAR,
    name VARCHAR,
    sic VARCHAR,
    form VARCHAR,
    filed_date DATE,
    accepted_at TIMESTAMP,
    period DATE,
    fy INTEGER,
    fp VARCHAR,
    prevrpt BOOLEAN,
    detail BOOLEAN,
    instance VARCHAR,
    primary_document VARCHAR,
    items VARCHAR,
    description VARCHAR,
    url VARCHAR,
    ingested_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS fundamentals (
    source VARCHAR,
    adsh VARCHAR,
    tag VARCHAR,
    version VARCHAR,
    ddate DATE,
    qtrs INTEGER,
    uom VARCHAR,
    segments VARCHAR,
    coreg VARCHAR,
    value DOUBLE,
    footnote VARCHAR,
    ingested_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ingest_log (
    dataset VARCHAR,
    source_key VARCHAR,
    source_url VARCHAR,
    retrieved_at TIMESTAMP,
    rows BIGINT,
    checksum VARCHAR
);

CREATE TABLE IF NOT EXISTS meta (
    key VARCHAR,
    value VARCHAR
);
"""
