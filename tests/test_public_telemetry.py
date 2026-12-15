import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]

from public_telemetry import (
    CollectorRegistry,
    CollectorSpec,
    TelemetryHttpClient,
    archive_raw_bytes,
    build_default_registry,
    collect_bis_macro,
    collect_eurostat_wb,
    collect_nasa_ag_climate,
    collect_openfema_disasters,
    collect_portwatch_maritime,
    fetch_census_bps,
    fetch_csv_or_csvgz,
    fetch_epa_tri_facilities,
    fetch_fdic_institutions,
    fetch_nrc_operating_units,
    fetch_openfema_rows,
    fetch_socrata_rows,
    normalize_col,
    paginate_offset,
    paginate_openfema,
    parse_bis_csv_rows,
    resolve_duckdb_bin,
    sanitize_compliance_rows,
    write_manifest_and_audit,
    write_parquet_deduped,
    write_records_jsonl,
)


def _start_mock_feed_server():
    flaky_state = {"calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            path = parsed.path

            if path == "/flaky":
                flaky_state["calls"] += 1
                if flaky_state["calls"] == 1:
                    self.send_response(503)
                    self.send_header("Retry-After", "0.05")
                    self.end_headers()
                    self.wfile.write(b"retry later")
                    return
                self._send_json({"ok": True, "attempt": flaky_state["calls"]})
            elif path == "/bis.csv":
                self._send_bytes(b"REF_AREA,TIME_PERIOD,OBS_VALUE\nUS,2026-Q1,4.25\nGB,2026-03,4.00\n", "text/csv")
            elif path == "/eurostat.json":
                self._send_json({
                    "id": ["geo", "time"],
                    "size": [2, 2],
                    "dimension": {
                        "geo": {"category": {"index": {"DE": 0, "FR": 1}}},
                        "time": {"category": {"index": {"2026-01": 0, "2026-02": 1}}},
                    },
                    "value": {"0": 2.1, "3": 1.8},
                })
            elif path == "/wb.json":
                self._send_json([{"page": 1}, [{"countryiso3code": "BRA", "date": "2025", "value": 2170000000000.0, "indicator": {"id": "NY.GDP.MKTP.CD"}}]])
            elif path == "/portwatch":
                off = int((qs.get("resultOffset") or ["0"])[0])
                if off == 0:
                    self._send_json({"exceededTransferLimit": True, "features": [{"attributes": {"portid": "suez", "ISO3": "EGY", "date": 1775001600000, "n_total": 48}}]})
                else:
                    self._send_json({"exceededTransferLimit": False, "features": [{"attributes": {"portid": "panama", "ISO3": "PAN", "date": "2026-04-02", "n_total": 33}}]})
            elif path == "/nasa":
                self._send_json({"properties": {"parameter": {"T2M": {"20260401": 14.5, "20260402": -999.0}, "PRECTOTCORR": {"20260401": 3.2}}}})
            elif path == "/nrc.txt":
                self._send_bytes(b"ReportDt|UnitName|PowerPct\n04/01/2026|Palo Verde 1|100\n", "text/plain")
            elif path == "/census.json":
                self._send_json([["NAME", "PERMITS", "state"], ["Colorado", "1842", "08"], ["Texas", "9102", "48"]])
            elif path == "/fdic":
                off = int((qs.get("offset") or ["0"])[0])
                batch = [{"data": {"CERT": 3510, "NAME": "Bank A"}}] if off == 0 else []
                self._send_json({"data": batch})
            elif path == "/socrata":
                off = int((qs.get("$offset") or ["0"])[0])
                lim = int((qs.get("$limit") or ["2"])[0])
                rows = [{"permit_id": "P1"}, {"permit_id": "P2"}] if (off == 0 and lim >= 2) else ([{"permit_id": "P3"}] if off == 2 else [])
                self._send_json(rows)
            elif path == "/fema":
                skip = int((qs.get("$skip") or ["0"])[0])
                rows = [{"disasterNumber": 4810, "state": "NC", "declarationDate": "2026-04-01T00:00:00.000Z"}] if skip == 0 else []
                self._send_json({"DisasterDeclarationsSummaries": rows})
            elif path == "/epa.json":
                self._send_json([{"TRI_FACILITY_ID": "80202X", "CHEMICAL_NAME": "Benzene"}])
            elif path == "/feed.csv.gz":
                gz = gzip.compress(b"Plant Name,Capacity MW\nPrairie Wind,450\n")
                self._send_bytes(gz, "application/gzip")
            else:
                self.send_response(404)
                self.end_headers()

        def _send_json(self, obj) -> None:
            self._send_bytes(json.dumps(obj).encode("utf-8"), "application/json")

        def _send_bytes(self, body: bytes, ctype: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _fmt, *_args) -> None:
            return

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t, f"http://127.0.0.1:{srv.server_address[1]}"


class PublicTelemetryTests(unittest.TestCase):
    def test_registry_filtering_callable_specs_and_cli(self) -> None:
        reg = CollectorRegistry()
        reg.register(CollectorSpec(slug="a", title="A", country_iso2="US", region="NA", vertical="hazard", cadence_tier="tier_1_intraday", source_url="https://example.gov"))
        reg.register(CollectorSpec(slug="b", title="B", country_iso2="GL", region="GLOBAL", vertical="macro", cadence_tier="tier_2_daily", source_url="https://example.org"))
        self.assertEqual([s.slug for s in reg.filter_specs(country="US")], ["a"])
        self.assertEqual([s.slug for s in reg.filter_specs(tier="tier_2_daily")], ["b"])

        default_reg = build_default_registry()
        for spec in default_reg.all_specs():
            self.assertNotEqual(spec.fn.__name__, "<lambda>")

        cli = subprocess.run(
            [sys.executable, "-m", "public_telemetry.cli", "list"],
            check=False,
            cwd=ROOT,
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src")),
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli.returncode, 0, cli.stderr)
        self.assertGreaterEqual(json.loads(cli.stdout)["count"], 5)

    def test_live_http_spines_and_all_7_bulk_adapters(self) -> None:
        srv, thread, base = _start_mock_feed_server()
        client = TelemetryHttpClient(max_retries=3, backoff_base_sec=0.02)
        try:
            # HTTP retry verification (503 -> 200)
            self.assertEqual(client.get_json(f"{base}/flaky")["attempt"], 2)

            # Executable spines against real HTTP endpoints
            bis = collect_bis_macro(client, source_url=f"{base}/bis.csv")
            self.assertEqual(len(bis["rows"]), 2)

            eu_wb = collect_eurostat_wb(client, eurostat_url=f"{base}/eurostat.json", wb_url=f"{base}/wb.json")
            self.assertEqual(len(eu_wb["rows"]), 3)

            pw = collect_portwatch_maritime(client, source_url=f"{base}/portwatch")
            self.assertEqual(len(pw["rows"]), 2)
            self.assertEqual(pw["rows"][0]["region"], "MIDDLE_EAST_TURKIYE")

            nasa = collect_nasa_ag_climate(client, source_url=f"{base}/nasa")
            self.assertEqual(len(nasa["rows"]), 2)

            fema = collect_openfema_disasters(client, source_url=f"{base}/fema", page_size=10)
            self.assertEqual(len(fema["rows"]), 1)

            # All 7 bulk adapters
            nrc = fetch_nrc_operating_units(client, url=f"{base}/nrc.txt")
            self.assertEqual(nrc[0]["unitname"], "Palo Verde 1")

            bps = fetch_census_bps(client, url=f"{base}/census.json")
            self.assertEqual(len(bps), 2)
            self.assertEqual(bps[0]["permits"], "1842")

            fdic = fetch_fdic_institutions(client, url=f"{base}/fdic", page_size=1)
            self.assertEqual(fdic[0]["name"], "Bank A")

            socrata = fetch_socrata_rows(client, f"{base}/socrata", page_size=2)
            self.assertEqual(len(socrata), 3)

            ofema = fetch_openfema_rows(client, f"{base}/fema", page_size=10)
            self.assertEqual(ofema[0]["state"], "NC")

            epa = fetch_epa_tri_facilities(client, url=f"{base}/epa.json")
            self.assertEqual(epa[0]["chemical_name"], "Benzene")

            csvgz = fetch_csv_or_csvgz(client, url=f"{base}/feed.csv.gz")
            self.assertEqual(csvgz[0]["plant_name"], "Prairie Wind")
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=2)

    def test_storage_archiving_duckdb_parquet_dedupe_and_pii_firewall(self) -> None:
        csv_data = "REF_AREA,TIME_PERIOD,OBS_VALUE\nUS,2026-Q1,4.25\nEU,2026-03,2.50\n"
        parsed = parse_bis_csv_rows(csv_data, metric="policy_rate_pct", known_at_utc="2026-04-01T00:00:00Z")
        self.assertEqual(len(parsed), 2)

        with self.assertRaises(ValueError):
            sanitize_compliance_rows([{"ssn": "123-45-6789"}])

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            meta = archive_raw_bytes(tmp / "raw", "bis-macro", "policy", csv_data.encode("utf-8"), ext="csv")
            self.assertTrue(Path(meta["raw_path"]).is_file())
            self.assertEqual(write_records_jsonl(tmp / "out.jsonl", parsed), 2)

            # Fallback JSONL dedupe verification (explicit duckdb_bin="")
            fb1 = write_parquet_deduped(
                tmp / "serving_fb",
                "bis_rates",
                parsed,
                dedupe_keys=("metric", "ref_area_iso2", "event_date"),
                duckdb_bin="",
            )
            self.assertEqual(fb1["engine"], "jsonl-fallback")
            self.assertEqual(fb1["rows_written"], 2)

            newer = [{"source_system": "bis", "metric": "policy_rate_pct", "ref_area_iso2": "US", "country_iso2": "US", "period": "2026-Q1", "event_date": "2026-03-01", "value": 4.5, "known_at_utc": "2026-04-02T00:00:00Z"}]
            fb2 = write_parquet_deduped(
                tmp / "serving_fb",
                "bis_rates",
                newer,
                dedupe_keys=("metric", "ref_area_iso2", "event_date"),
                duckdb_bin="",
            )
            self.assertEqual(fb2["rows_written"], 2)

            # Real DuckDB ZSTD-9 Parquet dedupe verification when duckdb binary is present
            duck = resolve_duckdb_bin()
            if duck:
                pq1 = write_parquet_deduped(
                    tmp / "serving_pq",
                    "bis_rates",
                    parsed,
                    dedupe_keys=("metric", "ref_area_iso2", "event_date"),
                    duckdb_bin=duck,
                )
                self.assertEqual(pq1["engine"], "duckdb-zstd9")
                self.assertTrue(Path(pq1["path"]).is_file())
                pq2 = write_parquet_deduped(
                    tmp / "serving_pq",
                    "bis_rates",
                    newer,
                    dedupe_keys=("metric", "ref_area_iso2", "event_date"),
                    duckdb_bin=duck,
                )
                self.assertEqual(pq2["rows_written"], 2)

            audit = write_manifest_and_audit(tmp / "meta", "bis-macro", stats={"rows": 2}, raw_artifacts=[meta], out_file=fb2["path"])
            self.assertTrue(Path(audit["manifest_path"]).is_file())
            self.assertTrue(Path(audit["audit_path"]).is_file())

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
