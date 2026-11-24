#!/usr/bin/env python3
"""
Fetch Hawaiʻi DoD contract awards (≥ $10 M) from USAspending.gov.

No API key required — uses the public REST endpoint.
Output: data/hawaii_dod_awards.csv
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
MIN_AWARD = 10_000_000
LOOKBACK_DAYS = 90

FIELDS = [
    "Award ID", "Award Type", "Recipient Name", "Award Amount",
    "Start Date", "End Date", "Awarding Sub Agency", "Description",
    "generated_internal_id",
]

CSV_COLUMNS = [
    "award_id", "award_type", "recipient_name", "award_amount",
    "start_date", "end_date", "awarding_sub_agency", "description",
    "usaspending_url",
]

# API requires separate queries for contracts vs. IDVs
CONTRACT_CODES = ["A", "B", "C", "D"]
IDV_CODES = ["IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C",
             "IDV_C", "IDV_D", "IDV_E"]


def build_payload(award_type_codes: list[str], page: int = 1) -> dict:
    cutoff = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    return {
        "filters": {
            "time_period": [{"start_date": cutoff,
                             "end_date": datetime.now().strftime("%Y-%m-%d")}],
            "award_type_codes": award_type_codes,
            "agencies": [{"type": "funding", "tier": "toptier",
                          "name": "Department of Defense"}],
            "place_of_performance_locations": [{"country": "USA", "state": "HI"}],
            "award_amounts": [{"lower_bound": MIN_AWARD}],
        },
        "fields": FIELDS,
        "page": page,
        "limit": 100,
        "sort": "Award Amount",
        "order": "desc",
    }


def _fetch_group(codes: list[str], label: str) -> list[dict]:
    """Page through the API for one award-type group."""
    rows: list[dict] = []
    page = 1
    while True:
        payload = json.dumps(build_payload(codes, page)).encode()
        req = Request(API_URL, data=payload,
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=30, context=SSL_CTX) as resp:
            data = json.loads(resp.read())
        results = data.get("results", [])
        if not results:
            break
        for r in results:
            gid = r.get("generated_internal_id", "")
            url = f"https://www.usaspending.gov/award/{gid}" if gid else ""
            rows.append({
                "award_id": r.get("Award ID", ""),
                "award_type": label,
                "recipient_name": r.get("Recipient Name", ""),
                "award_amount": r.get("Award Amount", ""),
                "start_date": r.get("Start Date", ""),
                "end_date": r.get("End Date", ""),
                "awarding_sub_agency": r.get("Awarding Sub Agency", ""),
                "description": (r.get("Description") or "").strip(),
                "usaspending_url": url,
            })
        if not data.get("page_metadata", {}).get("hasNext", False):
            break
        page += 1
    return rows


def fetch_awards() -> list[dict]:
    contracts = _fetch_group(CONTRACT_CODES, "Contract")
    print(f"  Contracts: {len(contracts)}")
    idvs = _fetch_group(IDV_CODES, "IDV")
    print(f"  IDVs:      {len(idvs)}")
    combined = contracts + idvs
    combined.sort(key=lambda r: float(r.get("award_amount") or 0), reverse=True)
    return combined


def main():
    out_dir = Path(__file__).resolve().parent.parent / "data"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "hawaii_dod_awards.csv"

    print(f"Querying USAspending.gov — DoD awards in HI ≥ ${MIN_AWARD:,}, "
          f"past {LOOKBACK_DAYS} days …")
    rows = fetch_awards()
    print(f"  → {len(rows)} total award(s).")

    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
