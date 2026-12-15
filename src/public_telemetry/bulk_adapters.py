"""Executable bulk public data adapters: NRC, Census BPS, FDIC, Socrata, OpenFEMA, EPA TRI, and CSV/CSV.GZ."""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import urllib.request
from collections.abc import Callable
from typing import Any

from .http_client import TelemetryHttpClient


def normalize_col(name: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if not clean or clean[0].isdigit():
        clean = f"col_{clean}" if clean else "col_unknown"
    return clean


def _normalize_row(rec: dict[str, Any]) -> dict[str, Any]:
    return {normalize_col(k): v for k, v in rec.items()}


def default_fetch_json(url: str, timeout: int = 30) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "PublicTelemetryEngine/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def paginate_offset(
    base_url: str,
    *,
    page_size: int = 5000,
    max_pages: int = 500,
    fetch_json: Callable[[str], Any] = default_fetch_json,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    sep = "&" if "?" in base_url else "?"
    offset = 0
    for _ in range(max_pages):
        page_url = f"{base_url}{sep}$limit={page_size}&$offset={offset}"
        batch = fetch_json(page_url)
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        if len(batch) < page_size:
            break
        offset += page_size
    return rows


def paginate_openfema(
    base_url: str,
    *,
    entity_key: str = "DisasterDeclarationsSummaries",
    page_size: int = 1000,
    max_pages: int = 200,
    fetch_json: Callable[[str], Any] = default_fetch_json,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    sep = "&" if "?" in base_url else "?"
    skip = 0
    for _ in range(max_pages):
        page_url = f"{base_url}{sep}$top={page_size}&$skip={skip}"
        payload = fetch_json(page_url)
        batch = payload.get(entity_key, []) if isinstance(payload, dict) else []
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        if len(batch) < page_size:
            break
        skip += page_size
    return rows


def fetch_nrc_operating_units(client: TelemetryHttpClient, *, url: str) -> list[dict[str, Any]]:
    """Parse NRC pipe-delimited or CSV operating reactor status report."""
    text = client.get(url).text()
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    delim = "|" if "|" in lines[0] else ","
    reader = csv.DictReader(lines, delimiter=delim)
    return [_normalize_row(r) for r in reader]


def fetch_census_bps(client: TelemetryHttpClient, *, url: str) -> list[dict[str, Any]]:
    """Parse Census Bureau API matrix format (`[headers, *rows]`)."""
    matrix = client.get_json(url)
    if not isinstance(matrix, list) or len(matrix) < 2:
        return []
    headers = [normalize_col(h) for h in matrix[0]]
    out: list[dict[str, Any]] = []
    for data_row in matrix[1:]:
        out.append(dict(zip(headers, data_row)))
    return out


def fetch_fdic_institutions(client: TelemetryHttpClient, *, url: str, page_size: int = 1000, max_pages: int = 50) -> list[dict[str, Any]]:
    """Paginate FDIC BankFind Suite JSON (`data[].data`) without cap clipping."""
    out: list[dict[str, Any]] = []
    offset = 0
    for _ in range(max_pages):
        payload = client.get_json(url, params={"limit": page_size, "offset": offset})
        batch = payload.get("data") or []
        if not batch:
            break
        for item in batch:
            rec = item.get("data") if isinstance(item, dict) and "data" in item else item
            if isinstance(rec, dict):
                out.append(_normalize_row(rec))
        if len(batch) < page_size:
            break
        offset += page_size
    return out


def fetch_socrata_rows(client: TelemetryHttpClient, base_url: str, *, page_size: int = 5000, max_pages: int = 500) -> list[dict[str, Any]]:
    raw = paginate_offset(base_url, page_size=page_size, max_pages=max_pages, fetch_json=client.get_json)
    return [_normalize_row(r) for r in raw]


def fetch_openfema_rows(
    client: TelemetryHttpClient,
    base_url: str,
    *,
    entity_key: str = "DisasterDeclarationsSummaries",
    page_size: int = 1000,
    max_pages: int = 200,
) -> list[dict[str, Any]]:
    raw = paginate_openfema(base_url, entity_key=entity_key, page_size=page_size, max_pages=max_pages, fetch_json=client.get_json)
    return [_normalize_row(r) for r in raw]


def fetch_epa_tri_facilities(client: TelemetryHttpClient, *, url: str) -> list[dict[str, Any]]:
    """Parse EPA Envirofacts JSON array or CSV facility release table."""
    resp = client.get(url)
    txt = resp.text().strip()
    if not txt:
        return []
    if txt.startswith("["):
        data = json.loads(txt)
        return [_normalize_row(r) for r in data if isinstance(r, dict)]
    return [_normalize_row(r) for r in csv.DictReader(io.StringIO(txt))]


def fetch_csv_or_csvgz(client: TelemetryHttpClient, *, url: str) -> list[dict[str, Any]]:
    """Fetch plain CSV or gzip-compressed CSV bytes and normalize column headers."""
    resp = client.get(url)
    raw = resp.content
    if url.lower().endswith(".gz") or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    txt = raw.decode("utf-8-sig", errors="replace")
    return [_normalize_row(r) for r in csv.DictReader(io.StringIO(txt))]
