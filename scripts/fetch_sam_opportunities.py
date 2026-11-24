#!/usr/bin/env python3
"""
Fetch active Hawaiʻi DoD solicitations and notices from the SAM.gov Opportunities v2 API.

Reads SAM_API_KEY from environment or local .env file.
Uses a single API call (limit=100) for state=HI over a 30-day window to stay well
within the free 10 req/day basic quota, filters for DEPT OF DEFENSE, and appends/
deduplicates by notice_id into data/hawaii_sam_opps.csv.
"""

import csv
import json
import os
import ssl
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()

API_URL = "https://api.sam.gov/opportunities/v2/search"
LOOKBACK_DAYS = 30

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
    key = os.environ.get("SAM_API_KEY", "").strip()
    if key:
        return key
    env_path = repo_root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "SAM_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


def _shorten_agency(full_path: str) -> str:
    """Turn 'DEPT OF DEFENSE.DEPT OF THE NAVY.NAVFAC...' into a concise agency label."""
    parts = [p.strip() for p in (full_path or "").split(".") if p.strip()]
    if len(parts) >= 3:
        return f"{parts[1]} ({parts[-1]})"
    if len(parts) == 2:
        return parts[1]
    return full_path


def fetch_sam_opportunities(api_key: str) -> list[dict]:
    """Fetch Hawaiʻi DoD opportunities in a single API call."""
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    params = urlencode({
        "api_key": api_key,
        "postedFrom": (today - timedelta(days=LOOKBACK_DAYS)).strftime("%m/%d/%Y"),
        "postedTo": today.strftime("%m/%d/%Y"),
        "state": "HI",
        "limit": 100,
    })
    url = f"{API_URL}?{params}"
    req = Request(url, headers={"User-Agent": "uhero-dod-intel/0.2"})
    with urlopen(req, timeout=30, context=SSL_CTX) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    rows: list[dict] = []
    for o in data.get("opportunitiesData", []):
        parent = (o.get("fullParentPathName") or "").upper()
        if "DEPT OF DEFENSE" not in parent:
            continue
        notice_id = (o.get("noticeId") or "").strip()
        if not notice_id:
            continue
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
    return rows


def load_existing(csv_path: Path) -> dict[str, dict]:
    records: dict[str, dict] = {}
    if not csv_path.exists():
        return records
    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            nid = (row.get("notice_id") or "").strip()
            if nid:
                records[nid] = row
    return records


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

    merged = load_existing(out_path)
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

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in final_rows:
            writer.writerow({col: r.get(col, "") for col in CSV_COLUMNS})

    print(f"Total DoD HI SAM opportunities: {len(final_rows)}")
    print(f"Change detection: {newly_added} new notices added, {updated_existing} existing notices updated")
    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
