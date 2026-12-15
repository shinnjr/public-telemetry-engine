"""Compressed ZSTD-12/gzip raw archiving, PII column firewall, and DuckDB ZSTD-9 Parquet append-dedupe writer."""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

FORBIDDEN_PII_COLUMNS: frozenset[str] = frozenset(
    {
        "citizen_id", "national_id", "ssn", "personal_phone", "personal_email",
        "mobile_phone", "home_address", "bet_odds", "moneyline", "sportsbook",
    }
)
_ID_HINT_RE = re.compile(r"\b(?:ssn|national_id)\s*[:#-]?\s*[0-9-]{7,14}\b", re.IGNORECASE)


def utc_iso(ts: dt.datetime | None = None) -> str:
    val = ts or dt.datetime.now(dt.UTC)
    return val.astimezone(dt.UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_duckdb_bin() -> str:
    for cand in (
        os.environ.get("DUCKDB_BIN", ""),
        "/opt/homebrew/bin/duckdb",
        "/usr/local/bin/duckdb",
        "/usr/bin/duckdb",
        shutil.which("duckdb") or "",
    ):
        if cand and Path(cand).is_file():
            return cand
    return ""


def _sql_lit(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def archive_raw_bytes(
    raw_dir: Path,
    slug: str,
    source_tag: str,
    raw_bytes: bytes,
    ext: str = "bin",
    *,
    prefer_zstd: bool = True,
) -> dict[str, Any]:
    if not raw_bytes:
        raise ValueError(f"Refusing to archive empty payload for {slug}:{source_tag}")
    safe_slug = re.sub(r"[^a-z0-9_-]+", "-", slug.lower()).strip("-") or "dataset"
    safe_tag = re.sub(r"[^a-z0-9_-]+", "_", source_tag.lower()).strip("_")[:48] or "raw"
    safe_ext = re.sub(r"[^a-z0-9]+", "", ext.lower()) or "bin"
    day_str = dt.datetime.now(dt.UTC).strftime("%Y%m%d")
    sha256 = hashlib.sha256(raw_bytes).hexdigest()

    target_dir = Path(raw_dir) / safe_slug
    target_dir.mkdir(parents=True, exist_ok=True)

    codec = "gzip"
    compressed: bytes
    suffix = "gz"
    if prefer_zstd:
        try:
            import zstandard as zstd

            compressed = zstd.ZstdCompressor(level=12).compress(raw_bytes)
            codec = "zstd"
            suffix = "zst"
        except ImportError:
            compressed = gzip.compress(raw_bytes, compresslevel=9)
    else:
        compressed = gzip.compress(raw_bytes, compresslevel=6)

    out_path = target_dir / f"{day_str}_{safe_tag}_{sha256[:12]}.{safe_ext}.{suffix}"
    if not out_path.is_file():
        tmp = out_path.with_suffix(out_path.suffix + f".tmp.{os.getpid()}")
        tmp.write_bytes(compressed)
        os.replace(tmp, out_path)

    return {
        "source_tag": safe_tag,
        "codec": codec,
        "raw_path": str(out_path),
        "raw_sha256": sha256,
        "raw_bytes": len(raw_bytes),
        "compressed_bytes": out_path.stat().st_size,
        "archived_at_utc": utc_iso(),
    }


def sanitize_compliance_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        out: dict[str, Any] = {}
        for k, v in row.items():
            kl = str(k).strip().lower()
            if kl in FORBIDDEN_PII_COLUMNS:
                raise ValueError(f"Compliance firewall violation: forbidden column '{k}' detected")
            if isinstance(v, str) and _ID_HINT_RE.search(v):
                v = _ID_HINT_RE.sub("[REDACTED_ID]", v)
            out[k] = v
        cleaned.append(out)
    return cleaned


def write_records_jsonl(out_path: Path, rows: list[dict[str, Any]]) -> int:
    sanitized = sanitize_compliance_rows(rows)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + f".tmp.{os.getpid()}")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in sanitized:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, out_path)
    return len(sanitized)


def write_parquet_deduped(
    out_dir: Path,
    partition_key: str,
    rows: list[dict[str, Any]],
    *,
    dedupe_keys: tuple[str, ...] = ("metric", "event_date"),
    order_col: str = "known_at_utc",
    duckdb_bin: str | None = None,
) -> dict[str, Any]:
    """Write deduplicated ZSTD-9 Parquet via DuckDB CLI (with deterministic JSONL fallback when absent)."""
    sanitized = sanitize_compliance_rows(rows)
    if not sanitized:
        return {"engine": "noop", "rows_written": 0, "path": ""}

    safe_part = re.sub(r"[^a-zA-Z0-9_.-]+", "_", partition_key).strip("_") or "data"
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    duck = duckdb_bin if duckdb_bin is not None else resolve_duckdb_bin()

    if duck and Path(duck).is_file():
        pq_path = out_dir / f"{safe_part}.parquet"
        tmp_pq = out_dir / f".{safe_part}.tmp.{os.getpid()}.parquet"
        with tempfile.TemporaryDirectory(prefix="pte_duck_") as td:
            ndjson_path = Path(td) / "stage.jsonl"
            write_records_jsonl(ndjson_path, sanitized)
            new_rel = f"SELECT * FROM read_json_auto({_sql_lit(str(ndjson_path))})"
            if pq_path.is_file():
                base_rel = f"SELECT * FROM read_parquet({_sql_lit(str(pq_path))}) UNION ALL BY NAME {new_rel}"
            else:
                base_rel = new_rel
            valid_keys = [k for k in dedupe_keys if k in sanitized[0]]
            if valid_keys:
                part_expr = ", ".join(f'"{k}"' for k in valid_keys)
                ord_expr = f'"{order_col}" DESC NULLS LAST' if order_col in sanitized[0] else "1"
                dedupe_sql = (
                    f"SELECT * EXCLUDE (_rn) FROM ("
                    f"SELECT *, ROW_NUMBER() OVER (PARTITION BY {part_expr} ORDER BY {ord_expr}) AS _rn FROM ({base_rel}) s"
                    f") q WHERE _rn = 1"
                )
            else:
                dedupe_sql = f"SELECT * FROM ({base_rel}) s"

            sql = (
                f"COPY ({dedupe_sql}) TO {_sql_lit(str(tmp_pq))} "
                f"(FORMAT PARQUET, COMPRESSION ZSTD, COMPRESSION_LEVEL 9);"
            )
            subprocess.run([duck, "-c", sql], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            os.replace(tmp_pq, pq_path)
            cnt_raw = subprocess.check_output(
                [duck, "-json", "-c", f"SELECT COUNT(*)::BIGINT AS c FROM read_parquet({_sql_lit(str(pq_path))});"],
                text=True,
            )
            total_rows = int(json.loads(cnt_raw)[0]["c"])
        return {"engine": "duckdb-zstd9", "rows_written": total_rows, "path": str(pq_path)}

    # Pure-Python fallback deduplication + JSONL write when duckdb binary is not present
    jsonl_path = out_dir / f"{safe_part}.jsonl"
    merged: list[dict[str, Any]] = []
    if jsonl_path.is_file():
        for ln in jsonl_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                merged.append(json.loads(ln))
    merged.extend(sanitized)

    by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in merged:
        key = tuple(row.get(k) for k in dedupe_keys) if dedupe_keys else (json.dumps(row, sort_keys=True),)
        prev = by_key.get(key)
        if prev is None or str(row.get(order_col, "")) >= str(prev.get(order_col, "")):
            by_key[key] = row
    deduped = list(by_key.values())
    write_records_jsonl(jsonl_path, deduped)
    return {"engine": "jsonl-fallback", "rows_written": len(deduped), "path": str(jsonl_path)}


def write_manifest_and_audit(
    meta_dir: Path,
    slug: str,
    *,
    stats: dict[str, Any],
    raw_artifacts: list[dict[str, Any]],
    out_file: str,
) -> dict[str, str]:
    meta_dir = Path(meta_dir) / slug
    meta_dir.mkdir(parents=True, exist_ok=True)
    ts = utc_iso()
    manifest = {
        "slug": slug,
        "updated_at_utc": ts,
        "output_path": out_file,
        "stats": stats,
        "raw_artifacts": raw_artifacts,
    }
    manifest_path = meta_dir / "manifest.json"
    tmp = manifest_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(tmp, manifest_path)

    audit_path = meta_dir / "runs.jsonl"
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"slug": slug, "run_at_utc": ts, "stats": stats, "output_path": out_file}) + "\n")
    return {"manifest_path": str(manifest_path), "audit_path": str(audit_path)}
