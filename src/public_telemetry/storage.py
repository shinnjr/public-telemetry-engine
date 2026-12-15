"""Raw payload SHA-256 compressed archiving, PII column firewall, and atomic record output."""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import re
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


def archive_raw_bytes(raw_dir: Path, slug: str, source_tag: str, raw_bytes: bytes, ext: str = "bin") -> dict[str, Any]:
    if not raw_bytes:
        raise ValueError(f"Refusing to archive empty payload for {slug}:{source_tag}")
    safe_slug = re.sub(r"[^a-z0-9_-]+", "-", slug.lower()).strip("-") or "dataset"
    safe_tag = re.sub(r"[^a-z0-9_-]+", "_", source_tag.lower()).strip("_")[:48] or "raw"
    safe_ext = re.sub(r"[^a-z0-9]+", "", ext.lower()) or "bin"
    day_str = dt.datetime.now(dt.UTC).strftime("%Y%m%d")
    sha256 = hashlib.sha256(raw_bytes).hexdigest()

    target_dir = Path(raw_dir) / safe_slug
    target_dir.mkdir(parents=True, exist_ok=True)
    compressed = gzip.compress(raw_bytes, compresslevel=6)
    out_path = target_dir / f"{day_str}_{safe_tag}_{sha256[:12]}.{safe_ext}.gz"
    if not out_path.is_file():
        tmp = out_path.with_suffix(out_path.suffix + f".tmp.{os.getpid()}")
        tmp.write_bytes(compressed)
        os.replace(tmp, out_path)

    return {
        "source_tag": safe_tag,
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
