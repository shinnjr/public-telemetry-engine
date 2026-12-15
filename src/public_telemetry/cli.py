"""CLI entrypoint for public-telemetry-engine."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .http_client import TelemetryHttpClient
from .spines import build_default_registry
from .storage import archive_raw_bytes, write_manifest_and_audit, write_parquet_deduped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Public telemetry collector registry, runner & storage CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="List registered public telemetry collectors")
    p_list.add_argument("--country", default="ALL")
    p_list.add_argument("--tier", default="")

    p_run = sub.add_parser("run", help="Execute a registered collector and write ZSTD-9 Parquet/JSONL + raw archive")
    p_run.add_argument("--slug", required=True)
    p_run.add_argument("--out-dir", default="./output")
    p_run.add_argument("--raw-dir", default="./raw")
    p_run.add_argument("--meta-dir", default="./meta")

    args = parser.parse_args(argv)
    reg = build_default_registry()
    if args.cmd == "list":
        specs = reg.filter_specs(country=args.country, tier=args.tier or None)
        out = [{k: v for k, v in asdict(s).items() if k != "fn"} for s in specs]
        print(json.dumps({"count": len(out), "collectors": out}, indent=2))
        return 0

    if args.cmd == "run":
        matches = reg.filter_specs(slugs=[args.slug])
        if not matches:
            raise SystemExit(f"Unknown collector slug: {args.slug}")
        spec = matches[0]
        client = TelemetryHttpClient()
        res = spec.fn(client)
        raw_meta = [archive_raw_bytes(Path(args.raw_dir), spec.slug, tag, payload, ext) for tag, payload, ext in res.get("raw_payloads", [])]
        write_info = write_parquet_deduped(Path(args.out_dir), spec.slug, res.get("rows", []))
        audit = write_manifest_and_audit(
            Path(args.meta_dir),
            spec.slug,
            stats=res.get("stats", {}),
            raw_artifacts=raw_meta,
            out_file=write_info.get("path", ""),
        )
        print(json.dumps({"slug": spec.slug, "storage": write_info, "audit": audit}, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
