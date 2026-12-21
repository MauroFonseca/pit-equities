# Verificação de dados locais (pit-equities)

O pacote não embute dados; cada instalação tem seu DuckDB local. Rotina recomendada:

```bash
# integridade básica (contagens, duplicados, inválidos, órfãos)
pit-equities --data-dir data quality

# cobertura do universo por data de amostra (frações de membros com preço)
pit-equities --data-dir data coverage --index SP500 --start 2016-01-01 --end 2026-12-31 --freq YE

# testes anti-lookahead e de schema (sem rede)
.venv/bin/python -m pytest tests/ -q
```

Frequência sugerida:
- **semanal**: `quality` + checagem de frescor em `acoes-opcoes/scripts/check_pit_data.py`;
- **após cada importação** (trimestral FSDS, preços/universo): `quality`, `coverage` e test suite;
- **anual/antes de decisão de capital**: revisar `docs/SOURCES.md` (licenças/termos) e lacunas
  conhecidas de cobertura (deslistadas, `accepted_at`, mapeamento ticker→CIK).

O que olhar nos números:
- `duplicate_price_rows` e `invalid_price_rows` devem ser 0;
- `orphan_fundamental_rows` deve ficar perto de 0% (fatos sem filing);
- `price_coverage` abaixo de ~90% no ano recente indica viés de sobrevivência relevante;
- os dados de fundamentos são as-filed (FSDS): `filed_date` é a data de disponibilidade
  conservadora; `accepted_at` pode estar NULL em bancos antigos.
