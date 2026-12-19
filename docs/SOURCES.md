# Fontes públicas de dados point-in-time — mapa de pesquisa

Este documento registra o que foi pesquisado publicamente (documentação/READMEs
oficiais e de projetos open-source) em dez/2026 para escolher as fontes do
`pit-equities`. **Revalide licenças e termos antes de usar ou redistribuir**, e
audite independentemente qualquer número alegado por projetos comunitários.

## 1. Universo / constituintes históricos

| Fonte | Conteúdo | Licença / observação |
|---|---|---|
| [coiltrade/point-in-time-sp500](https://github.com/coiltrade/point-in-time-sp500) | S&P 500, mudanças 1976-07-01→2026-06-30, loader `members_asof`; validado 2016–2026, pré-2016 não validado | Código MIT; dados CC BY 4.0 derivados da Wikipedia (CC BY-SA). **Adaptador padrão do CLI (`--format coiltrade`)**. |
| [fja05680/sp500](https://github.com/fja05680/sp500) | S&P 500 desde 1996; CSV de snapshots/histórico + changes | MIT; base Clenow (1996–2019)+Wikipedia; primeiros ~5 anos podem faltar símbolos; não distingue troca de ticker de remoção. **Adaptador `--format fja`.** |
| [unliftedq/index-constitution](https://github.com/unliftedq/index-constitution) | Membership + security master + eventos ticker/rename (S&P 500, Nasdaq-100, Dow 30, CSI) | Fonte S&P 500: Wikipedia; **verificar LICENSE do repo** antes de usar. **Adaptador `--format index-constitution`.** |
| [Johnbrick123/sp500-data](https://github.com/Johnbrick123/sp500-data) (em dez/2026 a API do GitHub indicava **sem arquivo LICENSE**; não redistribuir dados até esclarecer termos) | Membership + preços S&P 500 1970→hoje, dividendos/splits, flags de ticker reciclado, `exit_gaps`; Parquet em Releases, DuckDB | README diz grátis/reprodutível; usa Yahoo/Tiingo/Quandl WIKI/CRSP e Wikipedia 2019+; **licença do repo/dados precisa ser verificada**. O README alega validação contra CRSP (99,990% member-days <0,5pp) — não auditado por este projeto. Candidato nº 1 para preços+deslistadas S&P 500 após auditoria/licença. |
| [Zenodo 7789601](https://zenodo.org/records/7789601) | U.S. & Global Stock Indices Constituents & Changes Database (~56,5MB) | Licença/termos não confirmados; há versão comercial “History Licence” (~US$349) de terceiro. Verificar. |
| [Siblis Research](https://siblisresearch.com/data/data-categories/constituents) | Base histórica global de constituintes, licença perpétua | Comercial (~US$378 conforme página pública); não é grátis. |
| [datasets/s-and-p-500-companies](https://github.com/datasets/s-and-p-500-companies) | Apenas lista atual + setores | CC-BY-SA 4.0; não serve como histórico. |
| Wikipedia “List of S&P 500 companies” / “Historical components” | Mudanças comunitárias | CC BY-SA; datas podem ser anúncio e não efetivação; mudanças incompletas. Fonte-base de coiltrade/fja. |

## 2. Preços incluindo deslistadas

| Fonte | O que oferece | Status/ressalva |
|---|---|---|
| **Johnbrick123/sp500-data** | Preços diários de todos os membros S&P 500 desde 1970, `close` vs `adj_close` derivado, dividendos, splits, flags de ticker reciclado; Releases Parquet | Melhor achado público para S&P 500; verificabilidade documentada; **checar licença/termos e auditar**. 1970–95 depende de CRSP; 2019+ membership via Wikipedia antigo; Yahoo é scraper não oficial. |
| [codeshark94/FONA](https://github.com/codeshark94/FONA) | Pipeline local (não redistribui dados): SEC Form 25/25-NSE para deslistagens, Yahoo para OHLCV, Kaggle Arandkei suplementar, FMP opcional; DuckDB; classificação/higiene | Código robusto de referência; cobertura “survivorship-reduced”, **não** S&P 500 completo nem CRSP/Norgate; snapshot local 2010–2026 com 11,8k símbolos/1.782 deslistados (contagens do README). |
| [K0D1Z/sp500-quantitative-dataset](https://github.com/K0D1Z/sp500-quantitative-dataset) | Pipeline MIT 2015+; composição diária via Wikipedia/SEC, preços Yahoo + backfill Tiingo, fundamentos XBRL, features | Bom esqueleto ETL; free Tiingo tem limite 45 req/h; faltantes/overrides manuais; não é fonte de verdade sem auditoria. |
| **Tiingo** | Delisted para tickers não reciclados; PermaTicker; free tier limitado | Fóruns indicam deslistadas ~2015 em diante; não cobre S&P 500 histórico profundo com robustez. Pago acessível. |
| **EODHD** | API de deslistadas (`delisted=1`), ~60.191 símbolos US deslistados medidos em set/2026; EOD/fundamentals | Pago; metodologia avisa que cobertura/histórico de deslistadas varia e pode ter gaps. Não confirmar PIT fundamentals sem due diligence. |
| **Norgate Data** | Ações deslistadas inclusas nos planos US Platinum/Diamond; sufixo `-YYYYMM` | Pago (comparativos de terceiros ~US$630/ano Platinum; conferir oficial). Forte para preços; verificar cobertura/limites de fundamentals PIT. |
| **Sharadar (Nasdaq Data Link)** | `SEP` preços e `SF1` fundamentos ativas+deslistadas (~18–21k tickers), `AR` point-in-time/as-reported | Pago; cobertura declarada ~99% livre de survivorship; reatribui histórico em troca de ticker. Alternativa prática para terceirizar PIT. |
| **Polygon.io / Massive** | `active=false`, `delisted_utc`; histórico de ticker deslistado | Pago; bom para referência/identidade; validar cobertura histórica e PIT. |
| **FirstRate Data** | ~16.322 tickers US, 7.000+ deslistados, diário/intraday desde jan/2000, CSV/amostras grátis | Pago, download único; testar amostra (relatos comunitários divergem sobre completude). |
| **CRSP (via WRDS)** | Survivor-Bias-Free US Stock Database, desde 1925, com **delisting returns (DLRET)**; Compustat PIT via WRDS | Padrão acadêmico/institucional; licença caríssima/institucional. Benchmark de qualidade (não é opção pública gratuita). |
| Yahoo/yfinance, Stooq, Kaggle Arandkei | Fáceis de baixar | Não confiáveis como fonte única histórica: Yahoo limpa deslistadas/reutiliza ticker/ajusta retroativamente; Stooq sem garantia; Arandkei licença/conteúdo a verificar. |

## 3. Fundamentos as-filed / PIT

| Fonte | Conteúdo | Observação |
|---|---|---|
| **SEC Financial Statement Data Sets (FSDS)** — [página](https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets) / [PDF](https://www.sec.gov/files/financial-statement-data-sets.pdf) | Dados “as filed” das demonstrações primárias XBRL, desde 15/04/2009, ZIPs trimestrais (SUB/NUM/TAG/PRE); inclui emendas/restatements; `filed`, `accepted`, `prevrpt`, `adsh`, `cik`, `form`, `period`, `ddate`, `qtrs`, `uom`, `segments`; aceite após 17:30 EST vira filed no dia útil seguinte | **Fonte principal do `pit-equities`.** Documentação alerta que dados podem ter inconsistências e não substituem o filing completo. Reprocessado em dez/2024 (apenas dados renderizados; `segments` no NUM). |
| **SEC EDGAR APIs** — [docs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | `submissions`, `companyconcept`, `companyfacts`, `frames`; sem chave; `submissions` traz nome atual/formerNames/tickers/histórico | `frames` = “last filed” (não PIT puro; linha não traz `form/filed`; resolver `accn`). `companyfacts` permite reconstrução as-of filtrando `filed` + `accn`, mas exige política de restatement/tags. Fair access: ≤10 req/s + `User-Agent` ([link](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)). Bulk ZIP noturno ~03:00 ET. |
| [sec-gov/python-for-dera-financial-datasets](https://github.com/sec-gov/python-for-dera-financial-datasets) | Exemplos oficiais de leitura do FSDS | Governo/SEC; referência para loader. |
| [SFSDSTools](https://hansjoergw.github.io/sec-fincancial-statement-data-set/doc_main/read.html) | Biblioteca Python para FSDS | Open source; verificar licença/versão. |
| [Navid-A-08/asfiled](https://github.com/Navid-A-08/asfiled) | Protocolo/consulta as-of em `companyfacts` com detecção de look-ahead/`conflict`/`ambiguous` | Referência conceitual; pequeno/novo — revisar código/licença. |
| [valuein/valuein](https://github.com/valuein/valuein) | Fundamentos PIT de 19k+ empresas desde 1993, 120M+ fatos, delisted em tiers pagos; amostra grátis | Licença de dados separada (redistribuição restrita); alternativa comercial. |
| **Compustat Point-in-Time / CRSP-Compustat (WRDS)** | Benchmark acadêmico PIT | Licença institucional paga. |
| **Sharadar SF1** | Fundamentos as-reported/point-in-time, ativas+deslistadas | Pago; bundle com preços. |

## 4. Identidade, ticker changes e delistings

- **SEC CIK** continua sendo o eixo histórico mais estável para emissores; `submissions` inclui `formerNames`/tickers/exchanges atuais (não um mapa completo de aliases históricos).
- **OpenFIGI** ([docs](https://openfigi.com/api/documentation), [features](https://openfigi.com/about/features)): API gratuita de mapeamento ticker/ISIN/CUSIP → FIGI; FIGI nunca é reutilizado. Bom complemento de identidade; não fornece sozinho o histórico completo de tickers.
- **SEC Form 25 / 25-NSE** ([form](https://www.sec.gov/about/forms/form25.pdf)): notificações de remoção de listagem/registro; base pública para descoberta de delisting (usada pelo FONA), mas não fornece preço/retorno de delisting.
- **index-constitution**: eventos de mudança de ticker/nome/merger e `resolve_symbol`; fonte Wikipedia para S&P 500; verificar licença.
- **Johnbrick123/sp500-data**: `renames.csv`, sufixo `-YYYYMM`, lista de tickers reciclados; modelo útil a auditar.

## 5. Decisões deste projeto

1. Fonte principal de fundamentos: **SEC FSDS as-filed** + `submissions` para metadados.
2. Universo: adaptadores para **coiltrade** (padrão), **fja05680** e **index-constitution**; dados não são embutidos.
3. Preços: importador local (CSV/Parquet) — sem scraping embutido; para cobertura histórica completa de deslistadas recomenda-se fonte licenciada ou auditoria de dataset público (ex.: `Johnbrick123/sp500-data`).
4. Nenhum dado de terceiros é commitado; o repositório público contém apenas código, schema, fixtures sintéticas e documentação.
