"""Unit tests for UHERO DoD Intel scripts."""

import json
import sys
import tempfile
import unittest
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


class TestSamOpportunities(unittest.TestCase):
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

    def test_run_pipeline_full_success_with_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def fake_run(script_path, args=None, cwd=None):
                return script_path.name, 0, "ok", ""

            with patch.object(run_pipeline, "_run_script", side_effect=fake_run) as mocked:
                rc = run_pipeline.run_pipeline(root, dry_run=True)
                self.assertEqual(rc, 0)
                called_names = [call.args[0].name for call in mocked.call_args_list]
                self.assertIn("generate_delta_brief.py", called_names)
                self.assertIn("post_to_slack.py", called_names)


if __name__ == "__main__":
    unittest.main()
