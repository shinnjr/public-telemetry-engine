# public-telemetry-engine

Reusable framework for ingesting open public-sector datasets cleanly into compressed raw vaults and typed structured tables. Combines a typed collector registry, atomic SHA-256 raw archiving (`zstandard` or stdlib `gzip` fallback), PII column firewall checks, public global macro parsers (BIS, Eurostat/World Bank, maritime choke points, climate indices), and paginated bulk adapters (Socrata, OpenFEMA, FDIC BankFind, direct CSV).

## Quick Start

```bash
git clone https://github.com/shinnjr/public-telemetry-engine.git
cd public-telemetry-engine
PYTHONPATH=src python3 -m public_telemetry.cli list
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

All Rights Reserved (Source-Available, View-Only). See [LICENSE](LICENSE).
