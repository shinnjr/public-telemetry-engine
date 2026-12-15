import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

from public_telemetry import (
    CollectorRegistry,
    CollectorSpec,
    archive_raw_bytes,
    normalize_col,
    paginate_offset,
    paginate_openfema,
    parse_bis_csv_rows,
    sanitize_compliance_rows,
    write_records_jsonl,
)


class PublicTelemetryTests(unittest.TestCase):
    def test_registry_filtering_and_cli(self) -> None:
        reg = CollectorRegistry()
        reg.register(CollectorSpec(slug="a", title="A", country_iso2="US", region="NA", vertical="hazard", cadence_tier="tier_1_intraday", source_url="https://example.gov"))
        reg.register(CollectorSpec(slug="b", title="B", country_iso2="GL", region="GLOBAL", vertical="macro", cadence_tier="tier_2_daily", source_url="https://example.org"))
        self.assertEqual([s.slug for s in reg.filter_specs(country="US")], ["a"])
        self.assertEqual([s.slug for s in reg.filter_specs(tier="tier_2_daily")], ["b"])

        cli = subprocess.run(
            [sys.executable, "-m", "public_telemetry.cli", "list"],
            check=False,
            cwd=ROOT,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertGreaterEqual(json.loads(cli.stdout)["count"], 4)

    def test_storage_archiving_pii_firewall_and_bis_csv(self) -> None:
        csv_data = "REF_AREA,TIME_PERIOD,OBS_VALUE\nUS,2026-Q1,4.25\nEU,2026-03,2.50\n"
        parsed = parse_bis_csv_rows(csv_data, metric="policy_rate_pct", known_at_utc="2026-04-01T00:00:00Z")
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["event_date"], "2026-03-01")

        with self.assertRaises(ValueError):
            sanitize_compliance_rows([{"ssn": "123-45-6789"}])

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            meta = archive_raw_bytes(tmp / "raw", "bis-macro", "policy", csv_data.encode("utf-8"), ext="csv")
            self.assertTrue(Path(meta["raw_path"]).is_file())
            n = write_records_jsonl(tmp / "out.jsonl", parsed)
            self.assertEqual(n, 2)

    def test_zero_cap_pagination_helpers(self) -> None:
        self.assertEqual(normalize_col("1st Permit #"), "col_1st_permit")
        pages = [[{"id": 1}, {"id": 2}], [{"id": 3}], []]
        idx = {"i": 0}
        def fake_socrata(_url):
            res = pages[idx["i"]]
            idx["i"] += 1
            return res
        self.assertEqual(len(paginate_offset("https://data.city.gov/resource/abc.json", page_size=2, fetch_json=fake_socrata)), 3)

        fema_pages = [{"DisasterDeclarationsSummaries": [{"id": 10}, {"id": 11}]}, {"DisasterDeclarationsSummaries": [{"id": 12}]}]
        idx2 = {"i": 0}
        def fake_fema(_url):
            res = fema_pages[idx2["i"]]
            idx2["i"] += 1
            return res
        self.assertEqual(len(paginate_openfema("https://fema.gov/api", page_size=2, fetch_json=fake_fema)), 3)

    def test_hygiene_no_secrets_private_domains_or_dashes(self) -> None:
        banned = ["kopek" + "tides", "altdata" + "feeds", "shinns" + "list", "shinn" + "gov", "livepolitical" + "data", "shinn" + "company", "l5o." + "io", "rentcap" + "atlas"]
        home_pat = re.compile(r"\x2fUsers\x2f")
        ts_pat = re.compile(r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+\b")
        mit_pat = re.compile(r"\b" + "MI" + r"T\b")
        for p in ROOT.rglob("*"):
            if not p.is_file() or any(part in {".git", "__pycache__", ".venv", "venv", ".pytest_cache"} or part.endswith(".egg-info") for part in p.parts):
                continue
            txt = p.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("\u2014", txt, f"em-dash in {p}")
            self.assertNotIn("\u2013", txt, f"en-dash in {p}")
            self.assertIsNone(home_pat.search(txt), f"home path in {p}")
            self.assertIsNone(ts_pat.search(txt), f"tailscale IP in {p}")
            self.assertIsNone(mit_pat.search(txt), f"unexpected license term in {p}")
            low = txt.lower()
            for dom in banned:
                self.assertNotIn(dom, low, f"private domain in {p}")


if __name__ == "__main__":
    unittest.main()
