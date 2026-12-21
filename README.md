# pit-equities

Camada de dados **point-in-time** para ações dos EUA: universo histórico de índices
(incluindo empresas removidas), preços até a data da decisão e fundamentos
**as-filed** da SEC (nunca uma restatement publicada depois). O objetivo é servir
de fonte confiável para backtests e agentes financeiros — em vez de cada projeto
ler yfinance/SEC de forma ad hoc.

> **Escopo atual:** S&P 500 / ações dos EUA, dados diários, fundamentals XBRL da SEC
> a partir de 2009 (Financial Statement Data Sets). O repositório **não embute
> dados**: contém código, schema, testes com fixtures sintéticas e scripts de
> importação. Você baixa/importa os dados localmente, respeitando os termos de
> cada fonte.

## O problema que resolve

- **Survivorship bias:** filtrar o S&P 500 de hoje para trás deleta empresas que
  saíram/faliram. `universe_as_of("SP500", "2020-03-23")` devolve quem era membro
  no fechamento daquela data, com intervalo `[valid_from, valid_to)`.
- **Look-ahead em fundamentos:** dados “latest restated” não existiam na data da
  decisão. O store guarda `adsh`, `filed_date`, `accepted_at` e `prevrpt` por
  submissão; `fundamentals_as_of(D)` só enxerga filings com `filed_date <= D` e
  escolhe o fato mais recente **conhecido até D** (cada emenda/restatement só
  aparece depois da sua própria data).
- **Ticker reutilizado/renomeado:** existe `ticker_aliases`/`securities` e
  `resolve_ticker(symbol, as_of)`; nunca junte séries só por ticker sem vigência.
- **Preços futuros:** `prices_as_of(..., as_of=D)` nunca devolve datas > D.

## Instalação

```bash
python3 -m venv .venv
.venv/bin/pip install -e . pytest
.venv/bin/python -m pytest tests/ -q
```

## Uso rápido (CLI)

```bash
# 1) Universo histórico S&P 500 (exemplo: coiltrade, licença MIT/CC-BY — ver docs/SOURCES.md)
pit-equities --data-dir data import-universe \
  --format coiltrade \
  --path https://raw.githubusercontent.com/coiltrade/point-in-time-sp500/main/data/membership.json \
  --index SP500 --snapshot-date 2026-06-30

# Também aceita fja05680 (CSV date,tickers) e index-constitution (CSV history/*.csv)
pit-equities --data-dir data import-universe --format fja --path caminho.csv --index SP500

# 2) Preços locais (CSV/Parquet longo ou CSV largo)
pit-equities --data-dir data import-prices --path prices.parquet
pit-equities --data-dir data import-prices --path wide.csv --wide --source "meu_vendor"

# 3) Fundamentos as-filed (ZIP trimestral oficial da SEC; ~120MB por trimestre)
export PIT_SEC_USER_AGENT="SeuApp/0.1 seu-email@exemplo.com"
pit-equities --data-dir data fetch-sec-fsds --quarter 2024q1
# bulk (inclusive, retomável): --start 2010q1 --end 2026q4 --skip-loaded --delete-zip

# 4) Metadados/identidade/filings recentes por CIK (SEC submissions)
pit-equities --data-dir data fetch-sec-submissions --cik 320193

# 5) Mapa ticker atual -> CIK (company_tickers.json da SEC)
pit-equities --data-dir data fetch-sec-company-tickers

# 6) Consultas point-in-time
pit-equities --data-dir data query --kind universe --index SP500 --as-of 2020-03-23
pit-equities --data-dir data query --kind fundamentals --as-of 2024-06-28 --cik 320193 --tags Assets Revenues
# também disponível: `--format fja-start-end` (CSV ticker,start_date,end_date)
pit-equities --data-dir data query --kind prices --tickers AAPL MSFT --as-of 2024-06-28 --start 2023-01-01
pit-equities --data-dir data quality
pit-equities --data-dir data coverage --index SP500 --start 2020-01-31 --end 2024-12-31
```

## Uso como biblioteca

```python
from pit_equities import PitStore

store = PitStore("data")  # data/pit_equities.duckdb

membros = store.universe_as_of("SP500", "2020-03-23")
precos = store.prices_as_of(["AAPL", "MSFT"], start="2023-01-01", as_of="2024-06-28")
fund = store.fundamentals_as_of("2024-06-28", cik="0000320193", tags=["Assets", "Revenues"])
# atalho por símbolo via mapa SEC/aliases:
mapa = store.resolve_symbols(["AAPL", "MSFT"], as_of="2024-06-28")
fund_sym = store.fundamentals_for_symbols_as_of("2024-06-28", ["AAPL"], tags=["Assets"])
filings = store.filings_as_of("2024-06-28", cik="0000320193", forms=["10-K", "10-Q"])
```

### Regras de disponibilidade adotadas

- **Universo:** evento com data `D` vale para o fechamento de `D`; intervalos são
  `[valid_from, valid_to)` (as-of `D` inclui `valid_from <= D < valid_to`).
- **Preços:** uma barra de data `D` pode ser usada em consulta `as_of >= D`;
  `close` ajustado (`adj_close`, padrão) e bruto (`--raw`) ficam ambos armazenados.
  Ajustes por dividendos/splits são retrospectivos por construção; use `--raw`
  quando a decisão original precisa do preço nominal.
- **Fundamentos:** filtro por `filed_date <= as_of` (conservador; a SEC considera
  aceites após 17:30 EST como filed no dia útil seguinte). `fundamentals_as_of`
  devolve a versão mais recente conhecida até a data; em caso de mesmo dia,
  desempata por `accepted_at` e `adsh`. `--all-vintages` devolve todas as versões
  disponíveis até a data. Valores `latest` podem escolher emendas (`10-K/A`) ou
  comparativos reexpressos publicados depois — é isso que diferencia PIT de
  “latest restated”.
- **Fonte duplicada:** `filings_as_of` deduplica por `adsh`, preferindo FSDS.

## Limitações conhecidas (honestas)

- **FSDS começa em 15/04/2009** e é trimestral (um trimestre só fecha após o fim
  do período). Para decisões dentro do trimestre, combine com `submissions`/filings
  brutos ou outro provedor.
- **Preços:** não há fonte pública embutida. O projeto espera CSV/Parquet seu ou
  adaptadores futuros. O yfinance não preserva bem histórico de empresas
  deslistadas/ajustes reprodutíveis; para pesquisa séria use dados licenciados
  (CRSP, Norgate, Sharadar, EODHD, FirstRate etc.) ou um dataset público
  auditado (ver `docs/SOURCES.md`). **Não redistribua dados de vendor no repo.**
- **Retorno de delisting completo / preços deslistados** não estão resolvidos por
  padrão: seu importador precisa fornecê-los; o store não inventa preço terminal
  nem preenche zero.
- **Identidade:** `resolve_ticker` depende de `ticker_aliases` importados; FSDS só
  traz CIK/nome, não ticker histórico. Converta/forneça o mapa histórico
  ticker→CIK/FIGI antes de juntar membros do índice a fundamentos.
- **Nomes/CIK:** `securities`/`ticker_aliases` via submissions são atuais (aliases
  sem vigência histórica completa); renomes/troca de ticker precisam de dataset de
  eventos (ex.: index-constitution) ou vendor.
- **XBRL:** tags e unidades mudam entre empresas/períodos; `segments`/`coreg`
  variam; mapeamento de métricas precisa ser explícito e auditado.
- **Licenças e fair access:** SEC exige `User-Agent` identificável e ≤10 req/s
  ([política](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)).
  Datasets comunitários têm licenças próprias (Wikipedia CC BY-SA etc.); ver
  `docs/SOURCES.md`.

## Verificação de dados

Rotina de verificação e frequência sugerida: ver `docs/VERIFICACAO.md`.

## Fontes e pesquisa

`docs/SOURCES.md` reúne a pesquisa de fontes públicas (universo, preços de
deslistadas, FSDS/EDGAR, identidade) com links, licenças, cobertura e ressalvas
para quem quiser plugar outros adaptadores.

## Estrutura

```text
src/pit_equities/
  store.py              # DuckDB, schema temporal, queries as-of, import, relatórios
  schema.py             # DDL das tabelas
  cli.py                # CLI pit-equities
  providers/
    universe.py         # coiltrade / fja05680 / index-constitution -> intervalos
    prices.py           # CSV/Parquet longo ou largo -> preços normalizados
    sec_fsds.py         # ZIP trimestral Financial Statement Data Sets (as-filed)
    sec_submissions.py  # submissions API da SEC -> filings/securities/aliases
tests/                  # fixtures sintéticas, testes anti-lookahead
```

## Licença

Código sob **MIT**. Dados de terceiros não são distribuídos e permanecem sob os
termos de suas fontes. Nada aqui é recomendação de investimento.

## Integração já validada

- `SistemaPares`: `statarb/data/pit.py` + `scripts/build_pit_store.py --coiltrade`.
- `acoes-opcoes`: `src/incremental_value/pit_bridge.py` + `scripts/build_pit_store.py`.
- Os projetos importam dados locais; este repositório continua só com código, testes e documentação.
