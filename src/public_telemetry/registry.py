"""Country-agnostic CollectorSpec registry with metadata and cadence filtering."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

CollectorFn = Callable[[Any], dict[str, Any]]


@dataclass(frozen=True)
class CollectorSpec:
    slug: str
    title: str
    country_iso2: str
    region: str
    vertical: str
    cadence_tier: str
    source_url: str
    description: str = ""
    fn: CollectorFn = field(repr=False, default=lambda _client: {})


class CollectorRegistry:
    def __init__(self) -> None:
        self._items: dict[str, CollectorSpec] = {}

    def register(self, spec: CollectorSpec) -> CollectorSpec:
        self._items[spec.slug] = spec
        return spec

    def all_specs(self) -> list[CollectorSpec]:
        return list(self._items.values())

    def filter_specs(
        self,
        *,
        country: str | None = None,
        tier: str | None = None,
        slugs: list[str] | None = None,
    ) -> list[CollectorSpec]:
        slug_set = set(slugs) if slugs else None
        out: list[CollectorSpec] = []
        for s in self._items.values():
            if slug_set is not None and s.slug not in slug_set:
                continue
            if country and country.upper() != "ALL" and s.country_iso2.upper() != country.upper():
                continue
            if tier and s.cadence_tier != tier:
                continue
            out.append(s)
        return out
