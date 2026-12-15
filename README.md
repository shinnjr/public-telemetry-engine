# public-telemetry-engine

Multi-continent sovereign telemetry collector framework, HTTP client with exponential backoff retries and scoped TLS allowlisting, SHA-256 compressed raw vaulting, strict PII column firewall, DuckDB ZSTD-9 Parquet append-dedupe storage, and full zero-cap public API adapters (BIS, Eurostat, World Bank, PortWatch Maritime, NASA POWER, NRC, Census BPS, FDIC, Socrata, OpenFEMA, EPA TRI, CSV/CSV.GZ).

## Capabilities

- **Resilient HTTP Transport (`http_client`)**: Retries transient `429`/`5xx` and socket timeouts with `Retry-After` respect, scoped TLS allowlist for legacy broken-chain sovereign hosts, and automatic charset fallback.
- **DuckDB ZSTD-9 Parquet Append-Dedupe (`storage`)**: Sanitizes PII/restricted columns before archiving ZSTD-12/gzip raw bytes, writes deduplicated ZSTD-9 Parquet via `ROW_NUMBER()` windowing (with automatic stdlib JSONL fallback when DuckDB CLI is absent), and emits `manifest.json` + `runs.jsonl`.
- **Executable Sovereign Collectors (`spines`)**: Live SDMX BIS macro parser, Eurostat JSON-stat multi-dimensional cube decoder, World Bank macro paginator, IMF PortWatch ArcGIS paginator, NASA POWER ag-climate extractor, and OpenFEMA disaster declarations.
- **Zero-Cap Bulk Adapters (`bulk_adapters`)**: Full unclipped extraction for NRC reactors, Census Building Permits, FDIC BankFind, Socrata `$limit/$offset`, OpenFEMA `$top/$skip`, EPA TRI facilities, and `.csv.gz` feeds.

## Quick Start

```bash
git clone https://github.com/shinnjr/public-telemetry-engine.git
cd public-telemetry-engine
PYTHONPATH=src python3 -m public_telemetry.cli list
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

All Rights Reserved (Source-Available, View-Only). See [LICENSE](LICENSE).
