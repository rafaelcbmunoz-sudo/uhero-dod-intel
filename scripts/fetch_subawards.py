#!/usr/bin/env python3
"""
Fetch DoD Sub-Awards flowing to Hawaiʻi-based firms (≥ $500K) from USAspending.gov.

Measures local economic retention: captures subcontracts awarded by mainland
or local DoD primes to Hawaiʻi companies (recipient_locations = HI).
Deduplicates by (prime_award_id, sub_award_id) into data/hawaii_dod_subawards.csv.
"""

import csv
import json
import ssl
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()

API_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
MIN_SUBAWARD = 500_000
LOOKBACK_DAYS = 180

CSV_COLUMNS = [
    "subaward_key",
    "sub_award_id",
    "sub_awardee_name",
    "sub_award_amount",
    "sub_award_date",
    "prime_award_id",
    "prime_recipient_name",
    "description",
    "prime_usaspending_url",
    "first_observed",
    "last_observed",
]


def fetch_subawards(today_str: str) -> list[dict]:
    cutoff = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    rows: list[dict] = []
    page = 1

    while page <= 5:
        payload = json.dumps({
            "subawards": True,
            "filters": {
                "time_period": [{"start_date": cutoff, "end_date": today_str}],
                "award_type_codes": ["A", "B", "C", "D"],
                "agencies": [{"type": "funding", "tier": "toptier", "name": "Department of Defense"}],
                "recipient_locations": [{"country": "USA", "state": "HI"}],
            },
            "fields": [
                "Sub-Award ID",
                "Sub-Awardee Name",
                "Sub-Award Amount",
                "Sub-Award Date",
                "Sub-Award Description",
                "Prime Award ID",
                "Prime Recipient Name",
            ],
            "page": page,
            "limit": 100,
            "sort": "Sub-Award Amount",
            "order": "desc",
        }).encode("utf-8")

        req = Request(API_URL, data=payload, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=30, context=SSL_CTX) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        results = data.get("results", [])
        if not results:
            break

        below_floor = False
        for r in results:
            amt = float(r.get("Sub-Award Amount") or 0)
            if amt < MIN_SUBAWARD:
                below_floor = True
                continue
            sub_id = str(r.get("Sub-Award ID") or "").strip()
            prime_id = str(r.get("Prime Award ID") or "").strip()
            prime_gid = str(r.get("prime_award_generated_internal_id") or "").strip()
            url = f"https://www.usaspending.gov/award/{prime_gid}" if prime_gid else ""
            key = f"{prime_id}::{sub_id}"
            rows.append({
                "subaward_key": key,
                "sub_award_id": sub_id,
                "sub_awardee_name": (r.get("Sub-Awardee Name") or "").strip(),
                "sub_award_amount": amt,
                "sub_award_date": str(r.get("Sub-Award Date") or "")[:10],
                "prime_award_id": prime_id,
                "prime_recipient_name": (r.get("Prime Recipient Name") or "").strip(),
                "description": " ".join((r.get("Sub-Award Description") or "").split()),
                "prime_usaspending_url": url,
                "first_observed": today_str,
                "last_observed": today_str,
            })

        if below_floor or not data.get("page_metadata", {}).get("hasNext", False):
            break
        page += 1

    return rows


def load_existing(csv_path: Path) -> dict[str, dict]:
    records: dict[str, dict] = {}
    if not csv_path.exists():
        return records
    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            k = (row.get("subaward_key") or "").strip()
            if k:
                records[k] = row
    return records


def main():
    repo_root = Path(__file__).resolve().parent.parent
    out_dir = repo_root / "data"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "hawaii_dod_subawards.csv"
    today_str = datetime.now().strftime("%Y-%m-%d")

    fetched = fetch_subawards(today_str)
    merged = load_existing(out_path)

    newly_added = 0
    updated_existing = 0

    for item in fetched:
        k = item["subaward_key"]
        if k in merged:
            item["first_observed"] = merged[k].get("first_observed") or today_str
            item["last_observed"] = today_str
            merged[k] = item
            updated_existing += 1
        else:
            merged[k] = item
            newly_added += 1

    final_rows = sorted(
        merged.values(),
        key=lambda r: -float(r.get("sub_award_amount") or 0),
    )

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in final_rows:
            writer.writerow({col: r.get(col, "") for col in CSV_COLUMNS})

    total_usd = sum(float(r.get("sub_award_amount") or 0) for r in final_rows)
    print(f"Total HI DoD sub-awards (≥ ${MIN_SUBAWARD:,}): {len(final_rows)} (${total_usd/1e6:.2f}M)")
    print(f"Change detection: {newly_added} new sub-awards added, {updated_existing} updated")
    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
