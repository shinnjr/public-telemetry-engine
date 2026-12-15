"""Executable public telemetry collectors and SDMX/JSON-stat/ArcGIS/NASA/FEMA parsers."""

from __future__ import annotations

import csv
import datetime as dt
import io
from typing import Any

from .http_client import TelemetryHttpClient
from .registry import CollectorRegistry, CollectorSpec
from .storage import utc_iso

ISO3_TO_REGION: dict[str, str] = {
    "GBR": "EU_EUROPE", "DEU": "EU_EUROPE", "FRA": "EU_EUROPE", "ITA": "EU_EUROPE", "ESP": "EU_EUROPE",
    "NLD": "EU_EUROPE", "BEL": "EU_EUROPE", "POL": "EU_EUROPE", "SWE": "EU_EUROPE", "NOR": "EU_EUROPE",
    "EGY": "MIDDLE_EAST_TURKIYE", "TUR": "MIDDLE_EAST_TURKIYE", "SAU": "MIDDLE_EAST_TURKIYE", "ARE": "MIDDLE_EAST_TURKIYE",
    "CHN": "ASIA", "JPN": "ASIA", "KOR": "ASIA", "IND": "ASIA", "SGP": "ASIA", "MYS": "ASIA", "IDN": "ASIA",
    "ZAF": "AFRICA", "NGA": "AFRICA", "KEN": "AFRICA",
    "USA": "NORTH_AMERICA", "CAN": "NORTH_AMERICA", "MEX": "NORTH_AMERICA", "PAN": "NORTH_AMERICA",
    "BRA": "SOUTH_AMERICA", "ARG": "SOUTH_AMERICA", "CHL": "SOUTH_AMERICA",
}


def period_to_iso_date(period: str) -> str:
    s = (period or "").strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return s
    if "-Q" in s and len(s) == 7:
        yr, q = s.split("-Q", 1)
        m = {"1": "03", "2": "06", "3": "09", "4": "12"}.get(q, "01")
        return f"{yr}-{m}-01"
    if len(s) == 7 and s[4] == "-":
        return f"{s}-01"
    if len(s) == 4 and s.isdigit():
        return f"{s}-01-01"
    return s


def parse_bis_csv_rows(csv_text: str, *, metric: str, known_at_utc: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rec in csv.DictReader(io.StringIO(csv_text)):
        val_raw = rec.get("OBS_VALUE") or ""
        if not val_raw:
            continue
        try:
            val = float(val_raw)
        except ValueError:
            continue
        ref_area = (rec.get("REF_AREA") or "").strip().upper()
        period = (rec.get("TIME_PERIOD") or "").strip()
        ev_date = period_to_iso_date(period)
        if not ref_area or not ev_date:
            continue
        rows.append(
            {
                "source_system": "bis",
                "metric": metric,
                "ref_area_iso2": ref_area,
                "country_iso2": ref_area[:2],
                "period": period,
                "event_date": ev_date,
                "value": val,
                "known_at_utc": known_at_utc,
            }
        )
    return rows


def parse_eurostat_jsonstat(payload: dict[str, Any], *, metric: str, known_at_utc: str) -> list[dict[str, Any]]:
    dims = payload.get("id") or []
    sizes = payload.get("size") or []
    values = payload.get("value") or {}
    dim_meta = payload.get("dimension") or {}
    if not dims or not sizes or not values or "geo" not in dims or "time" not in dims:
        return []
    geo_pos = dims.index("geo")
    time_pos = dims.index("time")

    def inv_map(name: str) -> dict[int, str]:
        idx = ((dim_meta.get(name) or {}).get("category") or {}).get("index") or {}
        if isinstance(idx, list):
            return {i: str(v) for i, v in enumerate(idx)}
        return {int(pos): str(code) for code, pos in idx.items()}

    geo_map = inv_map("geo")
    time_map = inv_map("time")
    strides = [1] * len(sizes)
    for i in range(len(sizes) - 2, -1, -1):
        strides[i] = strides[i + 1] * sizes[i + 1]

    out: list[dict[str, Any]] = []
    items = values.items() if isinstance(values, dict) else enumerate(values)
    for flat_k, val in items:
        if val is None:
            continue
        k = int(flat_k)
        geo = geo_map.get((k // strides[geo_pos]) % sizes[geo_pos], "")
        tcode = time_map.get((k // strides[time_pos]) % sizes[time_pos], "")
        if not geo or not tcode:
            continue
        out.append(
            {
                "source_system": "eurostat",
                "metric": metric,
                "country_iso2": geo[:2].upper(),
                "period": tcode,
                "event_date": period_to_iso_date(tcode),
                "value": float(val),
                "known_at_utc": known_at_utc,
            }
        )
    return out


def collect_bis_macro(
    client: TelemetryHttpClient,
    *,
    source_url: str = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/M..?format=csv",
    metric: str = "central_bank_policy_rate_pct",
) -> dict[str, Any]:
    now_iso = utc_iso()
    resp = client.get(source_url)
    raw_text = resp.text()
    rows = parse_bis_csv_rows(raw_text, metric=metric, known_at_utc=now_iso)
    return {
        "rows": rows,
        "raw_payloads": [("bis_csv", resp.content, "csv")],
        "stats": {"rows": len(rows), "source_url": source_url},
    }


def collect_eurostat_wb(
    client: TelemetryHttpClient,
    *,
    eurostat_url: str = "",
    wb_url: str = "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CD?format=json&per_page=500",
    metric: str = "macro_indicator",
) -> dict[str, Any]:
    now_iso = utc_iso()
    rows: list[dict[str, Any]] = []
    raw_payloads: list[tuple[str, bytes, str]] = []
    if eurostat_url:
        res_eu = client.get(eurostat_url)
        raw_payloads.append(("eurostat_jsonstat", res_eu.content, "json"))
        rows.extend(parse_eurostat_jsonstat(res_eu.json(), metric=metric, known_at_utc=now_iso))
    if wb_url:
        res_wb = client.get(wb_url)
        raw_payloads.append(("worldbank_json", res_wb.content, "json"))
        payload = res_wb.json()
        records = payload[1] if isinstance(payload, list) and len(payload) > 1 and isinstance(payload[1], list) else []
        for rec in records:
            if rec.get("value") is None:
                continue
            iso2 = (rec.get("countryiso3code") or (rec.get("country") or {}).get("id") or "")[:2].upper()
            yr = str(rec.get("date") or "")
            if not iso2 or not yr:
                continue
            rows.append(
                {
                    "source_system": "worldbank",
                    "metric": (rec.get("indicator") or {}).get("id") or metric,
                    "country_iso2": iso2,
                    "period": yr,
                    "event_date": period_to_iso_date(yr),
                    "value": float(rec["value"]),
                    "known_at_utc": now_iso,
                }
            )
    return {"rows": rows, "raw_payloads": raw_payloads, "stats": {"rows": len(rows)}}


def collect_portwatch_maritime(
    client: TelemetryHttpClient,
    *,
    source_url: str = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0/query",
) -> dict[str, Any]:
    now_iso = utc_iso()
    rows: list[dict[str, Any]] = []
    raw_payloads: list[tuple[str, bytes, str]] = []
    offset = 0
    for page_idx in range(25):
        res = client.get(
            source_url,
            params={"where": "1=1", "outFields": "*", "returnGeometry": "false", "resultOffset": offset, "resultRecordCount": 1000, "f": "json"},
        )
        raw_payloads.append((f"portwatch_p{page_idx}", res.content, "json"))
        payload = res.json()
        feats = payload.get("features") or []
        for f in feats:
            attr = f.get("attributes") or {}
            port_id = str(attr.get("portid") or attr.get("chokepoint") or attr.get("portname") or "").strip()
            ts_ms = attr.get("date")
            ev_date = ""
            if isinstance(ts_ms, (int, float)):
                ev_date = dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=dt.UTC).strftime("%Y-%m-%d")
            elif isinstance(ts_ms, str):
                ev_date = ts_ms[:10]
            iso3 = str(attr.get("ISO3") or "GL").upper()
            rows.append(
                {
                    "source_system": "portwatch",
                    "metric": "chokepoint_transit_count",
                    "chokepoint_id": port_id,
                    "country_iso2": iso3[:2],
                    "region": ISO3_TO_REGION.get(iso3, "GLOBAL"),
                    "event_date": ev_date,
                    "value": float(attr.get("n_total") or attr.get("capacity") or 0),
                    "known_at_utc": now_iso,
                }
            )
        if not payload.get("exceededTransferLimit") or not feats:
            break
        offset += len(feats)
    return {"rows": rows, "raw_payloads": raw_payloads, "stats": {"rows": len(rows)}}


def collect_nasa_ag_climate(
    client: TelemetryHttpClient,
    *,
    source_url: str = "https://power.larc.nasa.gov/api/temporal/daily/point",
    zones: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    now_iso = utc_iso()
    target_zones = zones or [{"zone_id": "us_iowa_corn", "country_iso2": "US", "lat": 42.03, "lon": -93.62}]
    rows: list[dict[str, Any]] = []
    raw_payloads: list[tuple[str, bytes, str]] = []
    for z in target_zones:
        res = client.get(
            source_url,
            params={
                "parameters": "T2M,PRECTOTCORR",
                "community": "AG",
                "longitude": z["lon"],
                "latitude": z["lat"],
                "format": "JSON",
            },
        )
        raw_payloads.append((f"nasa_power_{z['zone_id']}", res.content, "json"))
        params = ((res.json().get("properties") or {}).get("parameter")) or {}
        for metric_name, series in params.items():
            for day_key, val in (series or {}).items():
                if val is None or float(val) <= -900:
                    continue
                ev_date = f"{day_key[:4]}-{day_key[4:6]}-{day_key[6:8]}" if len(day_key) == 8 and day_key.isdigit() else day_key
                rows.append(
                    {
                        "source_system": "nasa_power",
                        "metric": metric_name.lower(),
                        "zone_id": z["zone_id"],
                        "country_iso2": z.get("country_iso2", "GL"),
                        "event_date": ev_date,
                        "value": float(val),
                        "known_at_utc": now_iso,
                    }
                )
    return {"rows": rows, "raw_payloads": raw_payloads, "stats": {"rows": len(rows)}}


def collect_openfema_disasters(
    client: TelemetryHttpClient,
    *,
    source_url: str = "https://www.fema.gov/api/open/v2/DisasterDeclarationsSummaries",
    page_size: int = 1000,
) -> dict[str, Any]:
    now_iso = utc_iso()
    rows: list[dict[str, Any]] = []
    raw_payloads: list[tuple[str, bytes, str]] = []
    skip = 0
    for page_idx in range(100):
        res = client.get(source_url, params={"$top": page_size, "$skip": skip})
        raw_payloads.append((f"openfema_p{page_idx}", res.content, "json"))
        payload = res.json()
        batch = payload.get("DisasterDeclarationsSummaries", []) if isinstance(payload, dict) else []
        if not batch:
            break
        for rec in batch:
            rows.append(
                {
                    "source_system": "openfema",
                    "metric": "disaster_declaration",
                    "disaster_number": rec.get("disasterNumber"),
                    "country_iso2": "US",
                    "state": rec.get("state", ""),
                    "event_date": str(rec.get("declarationDate") or "")[:10],
                    "value": 1.0,
                    "known_at_utc": now_iso,
                }
            )
        if len(batch) < page_size:
            break
        skip += page_size
    return {"rows": rows, "raw_payloads": raw_payloads, "stats": {"rows": len(rows)}}


def build_default_registry() -> CollectorRegistry:
    reg = CollectorRegistry()
    reg.register(CollectorSpec(
        slug="global-bis-macro",
        title="BIS Global Policy Rates & FX",
        country_iso2="GL",
        region="GLOBAL",
        vertical="macro_fx_banking",
        cadence_tier="tier_2_daily",
        source_url="https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/M..?format=csv",
        description="Bank for International Settlements central bank policy rates and FX series.",
        fn=collect_bis_macro,
    ))
    reg.register(CollectorSpec(
        slug="global-maritime-chokepoints",
        title="IMF PortWatch Daily Maritime Transit",
        country_iso2="GL",
        region="GLOBAL",
        vertical="energy_straits",
        cadence_tier="tier_1_intraday",
        source_url="https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0/query",
        description="Public chokepoint transit counts and cargo volume indicators.",
        fn=collect_portwatch_maritime,
    ))
    reg.register(CollectorSpec(
        slug="global-wb-eurostat",
        title="World Bank & Eurostat Macro Indicators",
        country_iso2="GL",
        region="EU",
        vertical="macro_fx_banking",
        cadence_tier="tier_3_weekly",
        source_url="https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CD?format=json",
        description="GDP, inflation, and trade series across sovereign reporting regions.",
        fn=collect_eurostat_wb,
    ))
    reg.register(CollectorSpec(
        slug="global-nasa-ag-climate",
        title="NASA POWER Ag Weather Series",
        country_iso2="GL",
        region="GLOBAL",
        vertical="hazard_climate",
        cadence_tier="tier_2_daily",
        source_url="https://power.larc.nasa.gov/api/temporal/daily/point",
        description="Global agricultural belt precipitation, temperature, and root-zone wetness daily series.",
        fn=collect_nasa_ag_climate,
    ))
    reg.register(CollectorSpec(
        slug="us-openfema-disasters",
        title="OpenFEMA Disaster Declarations",
        country_iso2="US",
        region="NA",
        vertical="hazard_climate",
        cadence_tier="tier_2_daily",
        source_url="https://www.fema.gov/api/open/v2/DisasterDeclarationsSummaries",
        description="Full skip-paginated U.S. federal disaster declaration archive.",
        fn=collect_openfema_disasters,
    ))
    return reg
