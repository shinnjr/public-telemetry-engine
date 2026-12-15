"""CLI entrypoint for public-telemetry-engine."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from .spines import build_default_registry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Public telemetry collector registry & storage CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_list = sub.add_parser("list", help="List registered public telemetry collectors")
    p_list.add_argument("--country", default="ALL")
    p_list.add_argument("--tier", default="")

    args = parser.parse_args(argv)
    reg = build_default_registry()
    if args.cmd == "list":
        specs = reg.filter_specs(country=args.country, tier=args.tier or None)
        out = [{k: v for k, v in asdict(s).items() if k != "fn"} for s in specs]
        print(json.dumps({"count": len(out), "collectors": out}, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
