#!/usr/bin/env python3
"""
Fetch active Hawaiʻi DoD solicitations and notices from the SAM.gov Opportunities v2 API.

Reads SAM_API_KEY from environment or local .env file.
Uses a single API call (limit=100) for state=HI over a 30-day window to stay well
within the free 10 req/day basic quota, filters for DEPT OF DEFENSE, and appends/
deduplicates by notice_id into data/hawaii_sam_opps.csv.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode

try:
    from scripts.common import atomic_write_csv, http_json_request, load_csv_dict, load_env_var
except ImportError:
    from common import atomic_write_csv, http_json_request, load_csv_dict, load_env_var

API_URL = "https://api.sam.gov/opportunities/v2/search"
LOOKBACK_DAYS = 30
PAGE_LIMIT = 100
MAX_PAGES = 10

CSV_COLUMNS = [
    "notice_id",
    "solicitation_number",
    "notice_type",
    "title",
    "agency",
    "naics_code",
    "set_aside",
    "award_amount",
    "posted_date",
    "response_deadline",
    "sam_url",
    "first_observed",
    "last_observed",
]


def load_sam_api_key(repo_root: Path) -> str:
    """Load SAM_API_KEY from environment or local .env file."""
    return load_env_var(repo_root, "SAM_API_KEY")


def _shorten_agency(full_path: str) -> str:
    """Turn 'DEPT OF DEFENSE.DEPT OF THE NAVY.NAVFAC...' into a concise agency label."""
    parts = [p.strip() for p in (full_path or "").split(".") if p.strip()]
    if len(parts) >= 3:
        return f"{parts[1]} ({parts[-1]})"
    if len(parts) == 2:
        return parts[1]
    return full_path


def fetch_sam_opportunities(api_key: str) -> list[dict]:
    """Fetch Hawaiʻi DoD opportunities with pagination and X-Api-Key header auth."""
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    posted_from = (today - timedelta(days=LOOKBACK_DAYS)).strftime("%m/%d/%Y")
    posted_to = today.strftime("%m/%d/%Y")

    rows: list[dict] = []
    seen_ids: set[str] = set()
    offset = 0

    for page_idx in range(MAX_PAGES):
        params = urlencode({
            "postedFrom": posted_from,
            "postedTo": posted_to,
            "state": "HI",
            "limit": PAGE_LIMIT,
            "offset": offset,
        })
        url = f"{API_URL}?{params}"
        _, data = http_json_request(
            url,
            method="GET",
            headers={"X-Api-Key": api_key, "User-Agent": "uhero-dod-intel/0.3"},
            timeout=30,
        )

        opps = data.get("opportunitiesData", [])
        if not opps:
            break

        for o in opps:
            parent = (o.get("fullParentPathName") or "").upper()
            if "DEPT OF DEFENSE" not in parent:
                continue
            notice_id = (o.get("noticeId") or "").strip()
            if not notice_id or notice_id in seen_ids:
                continue
            seen_ids.add(notice_id)
            award_info = o.get("award") or {}
            award_amt = award_info.get("amount") if isinstance(award_info, dict) else ""
            # Canonical public link (not workspace link)
            sam_url = f"https://sam.gov/opp/{notice_id}/view"
            rows.append({
                "notice_id": notice_id,
                "solicitation_number": (o.get("solicitationNumber") or "").strip(),
                "notice_type": (o.get("type") or "").strip(),
                "title": " ".join((o.get("title") or "").split()),
                "agency": _shorten_agency(o.get("fullParentPathName") or ""),
                "naics_code": str(o.get("naicsCode") or "").strip(),
                "set_aside": (o.get("typeOfSetAside") or "").strip(),
                "award_amount": str(award_amt or "").strip(),
                "posted_date": str(o.get("postedDate") or "")[:10],
                "response_deadline": str(o.get("responseDeadLine") or "")[:10],
                "sam_url": sam_url,
                "first_observed": today_str,
                "last_observed": today_str,
            })

        total_records = int(data.get("totalRecords") or 0)
        offset += len(opps)
        if offset >= total_records or len(opps) < PAGE_LIMIT:
            break
        if page_idx == MAX_PAGES - 1:
            print(
                f"Warning: SAM.gov reached MAX_PAGES ({MAX_PAGES}); {total_records - offset} records may remain.",
                file=sys.stderr,
            )

    return rows


def main():
    repo_root = Path(__file__).resolve().parent.parent
    out_dir = repo_root / "data"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "hawaii_sam_opps.csv"
    today_str = datetime.now().strftime("%Y-%m-%d")

    api_key = load_sam_api_key(repo_root)
    if not api_key:
        print("Skipping SAM.gov fetch: SAM_API_KEY not set in env or .env.", file=sys.stderr)
        sys.exit(0)

    try:
        fetched = fetch_sam_opportunities(api_key)
    except HTTPError as e:
        print(f"SAM.gov API error ({e.code}): {e.read().decode('utf-8', errors='replace')[:300]}", file=sys.stderr)
        sys.exit(1)

    merged = load_csv_dict(out_path, "notice_id")
    newly_added = 0
    updated_existing = 0

    for item in fetched:
        nid = item["notice_id"]
        if nid in merged:
            item["first_observed"] = merged[nid].get("first_observed") or today_str
            item["last_observed"] = today_str
            merged[nid] = item
            updated_existing += 1
        else:
            merged[nid] = item
            newly_added += 1

    final_rows = sorted(
        merged.values(),
        key=lambda r: (r.get("posted_date") or "", r.get("notice_id") or ""),
        reverse=True,
    )

    atomic_write_csv(out_path, CSV_COLUMNS, final_rows)

    print(f"Total DoD HI SAM opportunities: {len(final_rows)}")
    print(f"Change detection: {newly_added} new notices added, {updated_existing} existing notices updated")
    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
