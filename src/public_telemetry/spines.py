"""Public multi-continent collector definitions and SDMX/CSV parsers (BIS, WB, Maritime, Climate)."""

from __future__ import annotations

import csv
import io
from typing import Any

from .registry import CollectorRegistry, CollectorSpec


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
    ))
    reg.register(CollectorSpec(
        slug="global-maritime-chokepoints",
        title="IMF PortWatch Daily Maritime Transit",
        country_iso2="GL",
        region="GLOBAL",
        vertical="energy_straits",
        cadence_tier="tier_1_intraday",
        source_url="https://portwatch.imf.org/",
        description="Public chokepoint transit counts and cargo volume indicators.",
    ))
    reg.register(CollectorSpec(
        slug="global-wb-eurostat",
        title="World Bank & Eurostat Macro Indicators",
        country_iso2="GL",
        region="EU",
        vertical="macro_fx_banking",
        cadence_tier="tier_3_weekly",
        source_url="https://api.worldbank.org/v2/",
        description="GDP, inflation, and trade series across sovereign reporting regions.",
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
    ))
    return reg
