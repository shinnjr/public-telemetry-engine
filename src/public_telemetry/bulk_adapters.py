"""Zero-cap pagination helpers for public Socrata, OpenFEMA, and FDIC JSON APIs."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any


def normalize_col(name: str) -> str:
    clean = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if not clean or clean[0].isdigit():
        clean = f"col_{clean}" if clean else "col_unknown"
    return clean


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
