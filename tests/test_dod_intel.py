"""Unit tests for UHERO DoD Intel scripts."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import common
import fetch_monthly_series
import fetch_sam_opportunities
import fetch_usaspending
import generate_delta_brief
import post_to_slack
import run_pipeline


class TestCommon(unittest.TestCase):
    def test_validate_https_url(self):
        self.assertEqual(
            common.validate_https_url("https://api.usaspending.gov/api/v2/"),
            "https://api.usaspending.gov/api/v2/",
        )
        with self.assertRaises(ValueError):
            common.validate_https_url("http://api.usaspending.gov/")
        with self.assertRaises(ValueError):
            common.validate_https_url("file:///etc/passwd")

    def test_validate_slack_webhook_url(self):
        valid = "https://hooks.slack.com/services/T000/B000/XXXX"
        self.assertEqual(common.validate_slack_webhook_url(valid), valid)
        with self.assertRaises(ValueError):
            common.validate_slack_webhook_url("https://evil.example.com/services/T0/B0/X")
        with self.assertRaises(ValueError):
            common.validate_slack_webhook_url("http://hooks.slack.com/services/T0/B0/X")

    def test_sanitize_slack_text(self):
        cleaned = common.sanitize_slack_text("Alert <!channel> and <!here> and <!everyone>")
        self.assertNotIn("<!channel>", cleaned)
        self.assertNotIn("<!here>", cleaned)
        self.assertNotIn("<!everyone>", cleaned)

    def test_atomic_write_text_and_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub" / "test.txt"
            common.atomic_write_text(p, "hello\n")
            self.assertEqual(p.read_text(encoding="utf-8"), "hello\n")

            csv_p = Path(tmp) / "sub" / "test.csv"
            common.atomic_write_csv(csv_p, ["a", "b"], [{"a": "1", "b": "2"}])
            loaded = common.load_csv_dict(csv_p, "a")
            self.assertEqual(loaded["1"]["b"], "2")

    def test_load_env_var_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text('SAM_API_KEY="abc123"\n# comment\n', encoding="utf-8")
            with patch.dict("os.environ", {}, clear=True):
                self.assertEqual(common.load_env_var(root, "SAM_API_KEY"), "abc123")
                self.assertEqual(common.load_env_var(root, "MISSING", "fallback"), "fallback")

    def test_http_json_request_enforces_max_bytes(self):
        class FakeResp:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, n=-1):
                return b"x" * 101

        with patch.object(common, "urlopen", return_value=FakeResp()):
            with self.assertRaises(ValueError):
                common.http_json_request("https://api.usaspending.gov/api/v2/test", max_bytes=100)


class TestUsaspending(unittest.TestCase):
    def test_months_between_and_burn(self):
        self.assertEqual(fetch_usaspending.months_between("2026-01-01", "2026-01-01"), 1)
        self.assertEqual(fetch_usaspending.months_between("2026-01-01", "2027-01-01"), 12)
        self.assertEqual(
            fetch_usaspending.compute_monthly_burn("IDV", "Active", 12_000_000, "2026-01-01", "2027-01-01"),
            "",
        )
        self.assertEqual(
            fetch_usaspending.compute_monthly_burn("Contract", "Expired/Closeout Mod", 12_000_000, "2026-01-01", "2027-01-01"),
            "",
        )
        self.assertEqual(
            fetch_usaspending.compute_monthly_burn("Contract", "Active", 12_000_000, "2026-01-01", "2027-01-01"),
            1_000_000.0,
        )
        # Missing or unparseable dates must return blank instead of falling back to 1 month
        self.assertEqual(
            fetch_usaspending.compute_monthly_burn("Contract", "Active", 12_000_000, "", "2027-01-01"),
            "",
        )
        self.assertEqual(
            fetch_usaspending.compute_monthly_burn("Contract", "Active", 12_000_000, "2026-01-01", ""),
            "",
        )
        self.assertEqual(
            fetch_usaspending.compute_monthly_burn("Contract", "Active", 12_000_000, "not-a-date", "2027-01-01"),
            "",
        )

    def test_award_dedup_key_prefers_internal_id(self):
        row = {
            "award_id": "FA1234",
            "usaspending_url": "https://www.usaspending.gov/award/CONT_AWD_9999",
        }
        self.assertEqual(fetch_usaspending.award_dedup_key(row), "CONT_AWD_9999")
        self.assertEqual(fetch_usaspending.award_dedup_key({"award_id": "FA1234"}), "FA1234")

    def test_load_existing_csv_preserves_duplicate_award_ids_with_distinct_internal_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "awards.csv"
            common.atomic_write_csv(
                csv_path,
                ["award_id", "usaspending_url", "award_amount"],
                [
                    {
                        "award_id": "SHARED_PIID",
                        "usaspending_url": "https://www.usaspending.gov/award/CONT_AWD_1",
                        "award_amount": "1000000",
                    },
                    {
                        "award_id": "SHARED_PIID",
                        "usaspending_url": "https://www.usaspending.gov/award/CONT_AWD_2",
                        "award_amount": "2000000",
                    },
                ],
            )
            loaded = fetch_usaspending.load_existing_csv(csv_path)
            self.assertEqual(set(loaded.keys()), {"CONT_AWD_1", "CONT_AWD_2"})

    def test_classify_sector_and_pacific_aor(self):
        # Dry Dock 3 Replacement must be MILCON, not Ship Repair
        self.assertEqual(
            fetch_usaspending.classify_sector(
                "FY23 MCON PROJECT P-209, DRY DOCK 3 REPLACEMENT, JOINT BASE PEARL HARBOR HICKAM",
                "BLACK CONSTRUCTION",
                "NAVAL FACILITIES ENGINEERING COMMAND",
                "N6274223F4007",
            ),
            "[MILCON]",
        )
        # N62478 custodial/waste must be Base Ops, not MILCON
        self.assertEqual(
            fetch_usaspending.classify_sector(
                "SOLID WASTE COLLECTION AND CUSTODIAL SERVICES",
                "ALOHA WASTE",
                "NAVFAC HAWAII",
                "N6247824C0001",
            ),
            "[Base Ops]",
        )
        # NETWORK ENTERPRISES INC shelf stocking must be Base Ops, not IT/Cyber
        self.assertEqual(
            fetch_usaspending.classify_sector(
                "SHELF STOCKING AND CUSTODIAL OPERATIONS EO14042",
                "NETWORK ENTERPRISES INC",
                "DEFENSE COMMISSARY AGENCY",
                "HDEC0822C0009",
            ),
            "[Base Ops]",
        )
        # Deterministic NAICS / PSC classification
        self.assertEqual(fetch_usaspending.classify_sector("MODULAR WORK", naics_code="336611"), "[Ship Repair]")
        self.assertEqual(fetch_usaspending.classify_sector("ENTERPRISE SUPPORT", naics_code="541512"), "[IT/Cyber]")
        self.assertEqual(fetch_usaspending.classify_sector("PROTOTYPE", naics_code="541715"), "[R&D/Tech]")

        # PSC Z1 vs Z2 and bare "infrastructure" keyword refinement
        self.assertEqual(
            fetch_usaspending.classify_sector("REPAIR WHARF", naics_code="237990", psc_code="Z2PZ"),
            "[MILCON]",
        )
        self.assertEqual(
            fetch_usaspending.classify_sector("TIERED INFRASTRUCTURE MAINTENANCE", naics_code="541330", psc_code="Z1JZ"),
            "[Base Ops]",
        )
        self.assertEqual(
            fetch_usaspending.classify_sector("OPERATIONS AND MAINTENANCE", naics_code="236220", psc_code="Z1DA"),
            "[MILCON]",
        )
        self.assertEqual(
            fetch_usaspending.classify_sector(
                "SUPPORTING INFRASTRUCTURE",
                "GENERAL DYNAMICS INFORMATION TECHNOLOGY",
                "DEPT OF THE NAVY",
                "M6785418F4958",
                naics_code="517110",
                psc_code="5805",
            ),
            "[Base Ops]",
        )

        # Pacific AOR non-HI detection
        self.assertTrue(fetch_usaspending.is_pacific_aor_non_hi("FAMILY HOUSING CONSTRUCTION, KWAJALEIN ATOLL, REPUBLIC OF THE MARSHALL ISLANDS"))
        self.assertTrue(fetch_usaspending.is_pacific_aor_non_hi("ADVISORY SERVICES AT ANDERSEN AFB, GUAM"))
        self.assertFalse(fetch_usaspending.is_pacific_aor_non_hi("DRY DOCK 3 REPLACEMENT, JOINT BASE PEARL HARBOR HICKAM"))


class TestSamOpportunities(unittest.TestCase):
    def test_max_pages_capped_for_quota_safety(self):
        self.assertEqual(fetch_sam_opportunities.MAX_PAGES, 3)

    def test_fetch_uses_header_and_paginates(self):
        calls = []

        def fake_request(url, *, method="GET", payload=None, headers=None, timeout=30, **_):
            calls.append((url, headers))
            if "offset=0" in url:
                return 200, {
                    "totalRecords": 2,
                    "opportunitiesData": [
                        {
                            "noticeId": "N1",
                            "fullParentPathName": "DEPT OF DEFENSE.DEPT OF THE NAVY",
                            "title": "Pier Repair",
                            "postedDate": "2026-11-28",
                        }
                    ],
                }
            return 200, {"totalRecords": 2, "opportunitiesData": []}

        with patch.object(fetch_sam_opportunities, "PAGE_LIMIT", 1), patch.object(
            fetch_sam_opportunities, "http_json_request", side_effect=fake_request
        ):
            rows = fetch_sam_opportunities.fetch_sam_opportunities("secret-key")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["notice_id"], "N1")
        self.assertNotIn("secret-key", calls[0][0])
        self.assertEqual(calls[0][1]["X-Api-Key"], "secret-key")


class TestMonthlySeries(unittest.TestCase):
    def test_fiscal_month_conversion(self):
        self.assertEqual(fetch_monthly_series._fiscal_to_ym("2026", "1"), (2026, "2025-10"))
        self.assertEqual(fetch_monthly_series._fiscal_to_ym("2026", "4"), (2026, "2026-01"))
        self.assertEqual(fetch_monthly_series._ym_to_fiscal_year("2025-10"), 2026)
        self.assertEqual(fetch_monthly_series._ym_to_fiscal_year("2026-09"), 2026)

    def test_lag_window_calendar_days_on_dec_1(self):
        self.assertEqual(fetch_monthly_series.LAG_DAYS, 110)
        # On Dec 1, 2026, partial Dec month must not flip 2026-08 (92d since 2026-08-31) to mature
        rows = fetch_monthly_series.build_monthly_rows({}, {}, "2026-12", today=date(2026, 12, 1))
        by_m = {r["month"]: r["is_lag_window"] for r in rows}
        self.assertFalse(by_m["2026-07"])
        self.assertTrue(by_m["2026-08"])
        self.assertTrue(by_m["2026-09"])
        self.assertTrue(by_m["2026-10"])
        self.assertTrue(by_m["2026-11"])
        self.assertTrue(by_m["2026-12"])

        # Once 110 days have elapsed since 2026-08-31 (2026-12-19), 2026-08 becomes mature
        rows_dec19 = fetch_monthly_series.build_monthly_rows({}, {}, "2026-12", today=date(2026, 12, 19))
        by_m_dec19 = {r["month"]: r["is_lag_window"] for r in rows_dec19}
        self.assertFalse(by_m_dec19["2026-08"])
        self.assertTrue(by_m_dec19["2026-09"])


class TestBriefAndSlack(unittest.TestCase):
    def test_build_slack_payload_sanitizes_and_chunks(self):
        md = "# Title\n\n### Section\n* **Item** <!channel> — [Link](https://example.com)\n\n*Footer note*"
        payload = post_to_slack.build_slack_payload(md)
        serialized = json.dumps(payload)
        self.assertNotIn("<!channel>", serialized)
        self.assertEqual(payload["blocks"][0]["type"], "header")
        self.assertEqual(payload["blocks"][-1]["type"], "context")

    def test_manual_awards_merged_in_delta_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data" / "brief_state.json").write_text(
                json.dumps({"issue_number": 2, "last_run_date": "2026-11-25", "awards": {}, "subaward_keys": [], "sam_ids": []}),
                encoding="utf-8",
            )
            (root / "data" / "manual_awards.json").write_text(
                json.dumps([
                    {
                        "recipient": "CACI, Inc. – Federal",
                        "award_id": "FA8207-27-F-B003",
                        "amount_usd": 77197561,
                        "summary": "Honolulu, HI medical logistics",
                        "source_label": "defense.gov/News/Contracts/",
                        "url": "https://www.defense.gov/News/Contracts/",
                    }
                ]),
                encoding="utf-8",
            )
            md, state = generate_delta_brief.build_brief(root, mode="auto")
            self.assertEqual(state["issue_number"], 3)
            self.assertIn("CACI, Inc. – Federal", md)
            self.assertIn("FA8207-27-F-B003", md)
            self.assertIn("FA8207-27-F-B003", state["manual_award_ids"])

            # Second run with same manual_awards.json should not re-announce it
            (root / "data" / "brief_state.json").write_text(json.dumps(state), encoding="utf-8")
            md2, state2 = generate_delta_brief.build_brief(root, mode="auto")
            self.assertEqual(state2["issue_number"], 4)
            self.assertNotIn("CACI, Inc. – Federal", md2)

    def test_build_slack_payload_caps_at_50_blocks(self):
        sections = "\n\n".join(f"### Section {i}\n* Item {i}" for i in range(60))
        md = f"# Title\n\n{sections}\n\n*Footer note*"
        payload = post_to_slack.build_slack_payload(md)
        self.assertLessEqual(len(payload["blocks"]), 50)
        self.assertEqual(payload["blocks"][-1]["type"], "context")

    def test_delta_award_cap_and_legacy_state_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            # Legacy Issue #3 state keyed by award_id rather than generated_internal_id
            (root / "data" / "brief_state.json").write_text(
                json.dumps({
                    "issue_number": 3,
                    "last_run_date": "2026-11-23",
                    "awards": {
                        "EXISTING_ID": {"status": "Active", "award_amount": 5_000_000, "end_date": "2027-09-30"}
                    },
                    "subaward_keys": [],
                    "sam_ids": [],
                }),
                encoding="utf-8",
            )
            award_rows = [
                {
                    "award_id": "EXISTING_ID",
                    "tier": "Mid ($1M–$10M)",
                    "sector_tag": "[Base Ops]",
                    "status": "Active",
                    "award_category": "Contract",
                    "recipient_name": "Existing Co",
                    "award_amount": "5000000",
                    "est_monthly_burn_usd": "400000",
                    "end_date": "2027-09-30",
                    "description": "Unchanged",
                    "usaspending_url": "https://www.usaspending.gov/award/CONT_AWD_EXISTING",
                }
            ]
            for i in range(18):
                award_rows.append({
                    "award_id": f"NEW_{i}",
                    "tier": "Mid ($1M–$10M)",
                    "sector_tag": "[MILCON]",
                    "status": "Active",
                    "award_category": "Contract",
                    "recipient_name": f"Builder {i}",
                    "award_amount": "2000000",
                    "est_monthly_burn_usd": "200000",
                    "end_date": "2027-09-30",
                    "description": "Construction",
                    "usaspending_url": f"https://www.usaspending.gov/award/CONT_AWD_NEW_{i}",
                })
            common.atomic_write_csv(
                root / "data" / "hawaii_dod_awards.csv",
                list(award_rows[0].keys()),
                award_rows,
            )
            md, state = generate_delta_brief.build_brief(root, mode="auto")
            self.assertNotIn("Existing Co", md)
            self.assertIn("Plus 3 more prime changes", md)
            self.assertIn("CONT_AWD_EXISTING", state["awards"])

    def test_pacific_aor_excluded_from_hi_headline_backlog(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            common.atomic_write_csv(
                root / "data" / "hawaii_dod_awards.csv",
                ["award_id", "tier", "sector_tag", "status", "award_category", "recipient_name", "award_amount", "est_monthly_burn_usd", "end_date", "description", "is_pacific_aor_non_hi", "usaspending_url"],
                [
                    {
                        "award_id": "HI_1",
                        "tier": "Major (≥$10M)",
                        "sector_tag": "[MILCON]",
                        "status": "Active",
                        "award_category": "Contract",
                        "recipient_name": "HI Builder",
                        "award_amount": "50000000",
                        "est_monthly_burn_usd": "1000000",
                        "end_date": "2027-09-30",
                        "description": "Pearl Harbor pier",
                        "is_pacific_aor_non_hi": "False",
                        "usaspending_url": "https://www.usaspending.gov/award/CONT_HI_1",
                    },
                    {
                        "award_id": "KWAJ_1",
                        "tier": "Major (≥$10M)",
                        "sector_tag": "[MILCON]",
                        "status": "Active",
                        "award_category": "Contract",
                        "recipient_name": "Pacific Builder",
                        "award_amount": "68000000",
                        "est_monthly_burn_usd": "1000000",
                        "end_date": "2027-09-30",
                        "description": "Kwajalein Atoll housing",
                        "is_pacific_aor_non_hi": "True",
                        "usaspending_url": "https://www.usaspending.gov/award/CONT_KWAJ_1",
                    },
                ],
            )
            md, state = generate_delta_brief.build_brief(root, mode="baseline")
            self.assertEqual(state["active_contracts"], 1)
            self.assertEqual(state["active_backlog_usd"], 50_000_000.0)
            self.assertIn("1 off-island Pacific AOR/CONUS contracts ($68.0M) excluded from HI backlog", md)
            self.assertIn("aggregate monthly TTM series cannot text-filter descriptions", md)

    def test_pacific_aor_excluded_from_section1_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data" / "brief_state.json").write_text(
                json.dumps({
                    "issue_number": 4,
                    "last_run_date": "2026-11-30",
                    "lookback_days": 1095,
                    "awards": {},
                    "subaward_keys": [],
                    "sam_ids": [],
                }),
                encoding="utf-8",
            )
            common.atomic_write_csv(
                root / "data" / "hawaii_dod_awards.csv",
                ["award_id", "tier", "sector_tag", "status", "award_category", "recipient_name", "award_amount", "est_monthly_burn_usd", "end_date", "description", "is_pacific_aor_non_hi", "usaspending_url"],
                [
                    {
                        "award_id": "HI_NEW",
                        "tier": "Major (≥$10M)",
                        "sector_tag": "[MILCON]",
                        "status": "Active",
                        "award_category": "Contract",
                        "recipient_name": "NAN INC",
                        "award_amount": "58765400",
                        "est_monthly_burn_usd": "2560000",
                        "end_date": "2027-04-07",
                        "description": "Pearl Harbor construction",
                        "is_pacific_aor_non_hi": "False",
                        "usaspending_url": "https://www.usaspending.gov/award/CONT_HI_NEW",
                    },
                    {
                        "award_id": "GUAM_NEW",
                        "tier": "Major (≥$10M)",
                        "sector_tag": "[MILCON]",
                        "status": "Active",
                        "award_category": "Contract",
                        "recipient_name": "Guam Offshore Co",
                        "award_amount": "80000000",
                        "est_monthly_burn_usd": "1000000",
                        "end_date": "2028-01-01",
                        "description": "Construction at Andersen AFB, Guam",
                        "is_pacific_aor_non_hi": "True",
                        "usaspending_url": "https://www.usaspending.gov/award/CONT_GUAM_NEW",
                    },
                ],
            )
            md, state = generate_delta_brief.build_brief(root, mode="auto")
            self.assertIn("**Nan, Inc.**", md)
            self.assertNotIn("Guam Offshore Co", md)
            self.assertEqual(state["active_contracts"], 1)
            self.assertEqual(state["lookback_days"], fetch_usaspending.LOOKBACK_DAYS)

    def test_open_sam_and_180d_subaward_filtering(self):
        today = datetime.now()
        future_str = (today + timedelta(days=10)).strftime("%Y-%m-%d")
        past_str = (today - timedelta(days=2)).strftime("%Y-%m-%d")
        recent_sub_str = (today - timedelta(days=30)).strftime("%Y-%m-%d")
        old_sub_str = (today - timedelta(days=185)).strftime("%Y-%m-%d")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            common.atomic_write_csv(
                root / "data" / "hawaii_sam_opps.csv",
                ["notice_id", "solicitation_number", "notice_type", "title", "naics_code", "award_amount", "posted_date", "response_deadline", "sam_url"],
                [
                    {
                        "notice_id": "OPEN_1",
                        "solicitation_number": "SOL-OPEN",
                        "notice_type": "Solicitation",
                        "title": "Open Pier Construction",
                        "naics_code": "237990",
                        "award_amount": "",
                        "posted_date": today.strftime("%Y-%m-%d"),
                        "response_deadline": future_str,
                        "sam_url": "https://sam.gov/opp/OPEN_1/view",
                    },
                    {
                        "notice_id": "BLANK_1",
                        "solicitation_number": "SOL-BLANK",
                        "notice_type": "Award Notice",
                        "title": "Blank Deadline Award Notice",
                        "naics_code": "236220",
                        "award_amount": "5000000",
                        "posted_date": today.strftime("%Y-%m-%d"),
                        "response_deadline": "",
                        "sam_url": "https://sam.gov/opp/BLANK_1/view",
                    },
                    {
                        "notice_id": "CLOSED_1",
                        "solicitation_number": "SOL-CLOSED",
                        "notice_type": "Solicitation",
                        "title": "Expired Solicitation Should Hide",
                        "naics_code": "236220",
                        "award_amount": "",
                        "posted_date": past_str,
                        "response_deadline": past_str,
                        "sam_url": "https://sam.gov/opp/CLOSED_1/view",
                    },
                ],
            )
            common.atomic_write_csv(
                root / "data" / "hawaii_dod_subawards.csv",
                ["subaward_key", "sub_awardee_name", "prime_recipient_name", "sub_award_amount", "sub_award_date", "description", "prime_usaspending_url"],
                [
                    {
                        "subaward_key": "SUB_RECENT",
                        "sub_awardee_name": "RECENT HI SUB INC",
                        "prime_recipient_name": "PRIME CO",
                        "sub_award_amount": "2000000",
                        "sub_award_date": recent_sub_str,
                        "description": "Recent work",
                        "prime_usaspending_url": "https://www.usaspending.gov/award/CONT_1",
                    },
                    {
                        "subaward_key": "SUB_OLD",
                        "sub_awardee_name": "STALE HI SUB INC",
                        "prime_recipient_name": "PRIME CO",
                        "sub_award_amount": "9000000",
                        "sub_award_date": old_sub_str,
                        "description": "Old work beyond 180d",
                        "prime_usaspending_url": "https://www.usaspending.gov/award/CONT_2",
                    },
                ],
            )
            md, state = generate_delta_brief.build_brief(root, mode="baseline")
            self.assertIn("Open Pier Construction", md)
            self.assertIn("Blank Deadline Award Notice", md)
            self.assertNotIn("Expired Solicitation Should Hide", md)
            self.assertEqual(state["sam_opps_count"], 2)
            self.assertEqual(set(state["sam_ids"]), {"OPEN_1", "BLANK_1"})

            self.assertIn("Recent Hi Sub", md)
            self.assertNotIn("Stale Hi Sub", md)
            self.assertEqual(state["subawards_total_usd"], 2_000_000.0)
            self.assertEqual(state["subaward_keys"], ["SUB_RECENT"])

    def test_clean_company_preserves_nan_inc(self):
        self.assertEqual(generate_delta_brief._clean_company("NAN INC"), "Nan, Inc.")
        self.assertEqual(generate_delta_brief._clean_company("NAN, INC."), "Nan, Inc.")
        self.assertEqual(generate_delta_brief._clean_company("Nan Inc."), "Nan, Inc.")
        self.assertEqual(generate_delta_brief._clean_company("HENSEL PHELPS CONSTRUCTION CO"), "Hensel Phelps Construction Co")

    def test_lookback_change_note_and_stale_csv_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            awards_csv = root / "data" / "hawaii_dod_awards.csv"
            common.atomic_write_csv(awards_csv, ["award_id"], [])
            stale_ts = datetime.now().timestamp() - (26 * 3600)
            os.utime(awards_csv, (stale_ts, stale_ts))

            (root / "data" / "brief_state.json").write_text(
                json.dumps({
                    "issue_number": 3,
                    "last_run_date": "2026-11-23",
                    "lookback_days": 365,
                    "awards": {},
                    "subaward_keys": [],
                    "sam_ids": [],
                }),
                encoding="utf-8",
            )
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                _, state = generate_delta_brief.build_brief(root, mode="auto")
            self.assertIn("lookback_days changed from 365 to 1095", out_buf.getvalue())
            self.assertIn("hawaii_dod_awards.csv", err_buf.getvalue())
            self.assertEqual(state["lookback_days"], 1095)

    def test_section4_adv_mfg_baseline_and_delta_dedup(self):
        cols = [
            "signal_id", "published_date", "source_org", "title", "partners",
            "tech_domain", "dollar_value_optional", "summary", "canonical_url",
            "first_observed", "last_observed",
        ]
        rows = [
            {
                "signal_id": f"SIG-{i}",
                "published_date": f"2026-11-0{i + 1}",
                "source_org": "DVIDS",
                "title": f"Shipyard Pilot {i}",
                "partners": "PHNSY, UH Mānoa",
                "tech_domain": "Additive/3D Printing",
                "dollar_value_optional": "",
                "summary": f"Pilot summary {i}",
                "canonical_url": f"https://www.dvidshub.net/news/{100 + i}",
                "first_observed": "2026-12-01",
                "last_observed": "2026-12-01",
            }
            for i in range(7)
        ]
        # Duplicate signal_id should deduplicate cleanly
        rows.append(dict(rows[0]))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            csv_path = root / "data" / "hawaii_adv_mfg_signals.csv"
            common.atomic_write_csv(csv_path, cols, rows)

            # Baseline shows top 6 most recent (SIG-6 down to SIG-1) + "more signals" rollup
            md_base, state_base = generate_delta_brief.build_brief(root, mode="baseline")
            self.assertIn("### 4. Advanced Manufacturing & Shipyard Partnerships (Non-Dollar Signals & Pilots)", md_base)
            self.assertIn("⚙️ **Shipyard Pilot 6** [Additive/3D Printing]", md_base)
            self.assertNotIn("Shipyard Pilot 0", md_base)
            self.assertIn("Plus 1 more signals in", md_base)
            self.assertIn("[Adv Mfg CSV]", md_base)
            self.assertEqual(len(state_base["adv_mfg_signal_ids"]), 7)
            self.assertEqual(state_base["active_contracts"], 0)
            self.assertEqual(state_base["active_backlog_usd"], 0.0)

            # Delta mode with all signals already seen shows muted line
            (root / "data" / "brief_state.json").write_text(json.dumps(state_base), encoding="utf-8")
            md_no_new, state_no_new = generate_delta_brief.build_brief(root, mode="auto")
            self.assertIn("No new advanced manufacturing or shipyard partnership signals since Issue #1", md_no_new)

            # Adding a new signal surfaces only the new item with 🆕
            rows.append({
                "signal_id": "SIG-NEW",
                "published_date": "2026-12-01",
                "source_org": "NAVFAC Pacific",
                "title": "Pacific Greenfield MOU",
                "partners": "NAVFAC Pacific, JBPHH",
                "tech_domain": "Industrial Base/R&D",
                "dollar_value_optional": "",
                "summary": "New Oahu industrial resilience partnership",
                "canonical_url": "https://sam.gov/opp/new-signal/view",
                "first_observed": "2026-12-01",
                "last_observed": "2026-12-01",
            })
            common.atomic_write_csv(csv_path, cols, rows)
            md_delta, state_delta = generate_delta_brief.build_brief(root, mode="auto")
            self.assertIn("🆕 ⚙️ **Pacific Greenfield MOU** [Industrial Base/R&D]", md_delta)
            self.assertNotIn("Shipyard Pilot 6", md_delta)
            self.assertIn("SIG-NEW", state_delta["adv_mfg_signal_ids"])

    def test_section4_handles_empty_or_missing_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            # Missing CSV
            md_missing, state_missing = generate_delta_brief.build_brief(root, mode="baseline")
            self.assertNotIn("### 4.", md_missing)
            self.assertEqual(state_missing["adv_mfg_signal_ids"], [])

            # Empty (header-only) CSV
            common.atomic_write_csv(
                root / "data" / "hawaii_adv_mfg_signals.csv",
                ["signal_id", "published_date", "source_org", "title", "partners", "tech_domain", "dollar_value_optional", "summary", "canonical_url", "first_observed", "last_observed"],
                [],
            )
            md_empty, state_empty = generate_delta_brief.build_brief(root, mode="baseline")
            self.assertNotIn("### 4.", md_empty)
            self.assertEqual(state_empty["adv_mfg_signal_ids"], [])


class TestRunPipeline(unittest.TestCase):
    def test_run_pipeline_stops_on_fetcher_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def fake_run(script_path, args=None, cwd=None):
                if script_path.name == "fetch_sam_opportunities.py":
                    return script_path.name, 1, "", "API error"
                return script_path.name, 0, "ok", ""

            with patch.object(run_pipeline, "_run_script", side_effect=fake_run) as mocked:
                rc = run_pipeline.run_pipeline(root)
                self.assertEqual(rc, 1)
                called_names = [call.args[0].name for call in mocked.call_args_list]
                self.assertNotIn("generate_delta_brief.py", called_names)

    def test_run_pipeline_dry_run_never_saves_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def fake_run(script_path, args=None, cwd=None):
                return script_path.name, 0, "ok", ""

            with patch.object(run_pipeline, "_run_script", side_effect=fake_run) as mocked:
                rc = run_pipeline.run_pipeline(root, save_state=True, dry_run=True)
                self.assertEqual(rc, 0)
                brief_calls = [c for c in mocked.call_args_list if c.args[0].name == "generate_delta_brief.py"]
                self.assertEqual(len(brief_calls), 1)
                self.assertNotIn("--save-state", brief_calls[0].args[1] or [])
                post_calls = [c for c in mocked.call_args_list if c.args[0].name == "post_to_slack.py"]
                self.assertEqual(len(post_calls), 1)
                self.assertIn("--dry-run", post_calls[0].args[1] or [])

    def test_run_pipeline_dry_run_preserves_brief_state_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "outputs").mkdir()
            scripts_dir = root / "scripts"
            scripts_dir.mkdir()
            # Copy scripts so Path(__file__).resolve() stays inside tmp and isolates outputs/data
            for name in ("common.py", "fetch_usaspending.py", "generate_delta_brief.py", "post_to_slack.py"):
                shutil.copy2(REPO_ROOT / "scripts" / name, scripts_dir / name)
            initial_state = json.dumps({
                "issue_number": 4,
                "last_run_date": "2026-11-30",
                "lookback_days": 1095,
                "awards": {},
                "subaward_keys": [],
                "sam_ids": [],
            }) + "\n"
            state_path = root / "data" / "brief_state.json"
            state_path.write_text(initial_state, encoding="utf-8")

            rc = run_pipeline.run_pipeline(root, skip_fetch=True, save_state=True, dry_run=True)
            self.assertEqual(rc, 0)
            self.assertEqual(state_path.read_text(encoding="utf-8"), initial_state)
            self.assertFalse((root / "data" / "weekly_snapshots.csv").exists())


if __name__ == "__main__":
    unittest.main()
