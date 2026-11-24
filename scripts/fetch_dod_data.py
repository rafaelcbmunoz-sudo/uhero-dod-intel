#!/usr/bin/env python3
"""
scripts/fetch_dod_data.py
UHERO DoD Intel — Zero-API-key data fetch
Fetches real public federal data into data/raw/ without any API key.

Outputs:
  data/raw/usaspending_fy23_fy26_baseline.json  — historical DoD Hawaii FY2023-FY2026
  data/raw/usaspending_recent_hi.json           — top 25 recent FY2026-FY2027 awards >=5M
  data/raw/defense_gov_hi.json                  — Defense.gov RSS (graceful fallback)
  data/raw/adv_mfg_news.json                    — Google News RSS (3 queries)
"""

import json
import time
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import requests
import feedparser

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("dod-fetch")

RAW_DIR = Path(__file__).parent.parent / "data" / "raw"
RAW_DIR.mkdir(parents=True, exist_ok=True)

USASPENDING_BASE = "https://api.usaspending.gov/api/v2"
HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36 UHERO-DoD-Intel/0.1.0"
    ),
}
HAWAII_KEYWORDS = [
    "hawaii", "oahu", "maui", "pearl harbor", "schofield",
    "jbphh", "phnsy", "hickam", "kaneohe", "honolulu",
    "joint base pearl harbor", "kauai", "pohakuloa"
]

SCRAPED_AT = datetime.now(timezone.utc).isoformat()


def save_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    log.info("Saved %s (%d records)", path.name, len(data) if isinstance(data, list) else 1)


# ---------------------------------------------------------------------------
# 1. Historical Baseline FY2023-FY2026
# ---------------------------------------------------------------------------
def fetch_historical_baseline() -> None:
    log.info("=== Fetching USAspending historical baseline FY2023-FY2026 ===")

    # Check for local xlsx override
    xlsx_path = RAW_DIR / "hawaii_federal_data.xlsx"
    if xlsx_path.exists():
        log.info("Found %s — will cross-reference after API pull", xlsx_path.name)

    all_results = []
    page_size = 100

    # Award type groups: Contracts, IDVs, Grants
    award_type_groups = {
        "contracts": ["A", "B", "C", "D"],
        "idvs": ["IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"],
        "grants": ["02", "03", "04", "05"],
    }

    for fy in [2023, 2024, 2025, 2026]:
        for group_name, award_types in award_type_groups.items():
            log.info("  FY%d / %s ...", fy, group_name)
            page = 1
            group_records = []

            while True:
                payload = {
                    "filters": {
                        "agencies": [
                            {
                                "type": "awarding",
                                "tier": "toptier",
                                "name": "Department of Defense"
                            }
                        ],
                        "award_type_codes": award_types,
                        "place_of_performance_locations": [
                            {"country": "USA", "state": "HI"}
                        ],
                        "time_period": [
                            {
                                "start_date": f"{fy - 1}-10-01",
                                "end_date": f"{fy}-09-30"
                            }
                        ],
                    },
                    "fields": [
                        "Award ID",
                        "Recipient Name",
                        "Award Amount",
                        "Total Outlayed Amount",
                        "Description",
                        "Start Date",
                        "End Date",
                        "Award Type",
                        "Awarding Agency",
                        "Awarding Sub Agency",
                        "recipient_id",
                    ],
                    "sort": "Award Amount",
                    "order": "desc",
                    "limit": page_size,
                    "page": page,
                    "subawards": False,
                }

                try:
                    r = requests.post(
                        f"{USASPENDING_BASE}/search/spending_by_award/",
                        headers=HEADERS,
                        json=payload,
                        timeout=30,
                    )
                    r.raise_for_status()
                    data = r.json()
                    results = data.get("results", [])
                    group_records.extend(results)
                    log.info("    Page %d: %d records (total so far: %d)", page, len(results), len(group_records))

                    has_next = data.get("page_metadata", {}).get("hasNext", False)
                    if not has_next or len(results) == 0 or page >= 5:
                        # Limit to 5 pages (500 records) per group/FY for MVP
                        break
                    page += 1
                    time.sleep(0.3)  # polite rate limiting

                except requests.RequestException as e:
                    log.error("    USAspending error FY%d/%s page %d: %s", fy, group_name, page, e)
                    break

            # Tag each record with metadata
            for rec in group_records:
                rec["_fy"] = fy
                rec["_award_group"] = group_name
                rec["_scraped_at"] = SCRAPED_AT

            all_results.extend(group_records)
            time.sleep(0.5)

    log.info("Historical baseline: %d total records", len(all_results))
    save_json(RAW_DIR / "usaspending_fy23_fy26_baseline.json", all_results)


# ---------------------------------------------------------------------------
# 2a. Recent Forward Awards FY2026-FY2027 (>=5M)
# ---------------------------------------------------------------------------
def fetch_recent_awards() -> None:
    log.info("=== Fetching recent FY2026-FY2027 DoD Hawaii awards >=5M ===")

    all_results = []
    award_types = ["A", "B", "C", "D", "IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"]

    for fy in [2026, 2027]:
        payload = {
            "filters": {
                "agencies": [
                    {
                        "type": "awarding",
                        "tier": "toptier",
                        "name": "Department of Defense"
                    }
                ],
                "award_type_codes": award_types,
                "place_of_performance_locations": [
                    {"country": "USA", "state": "HI"}
                ],
                "time_period": [
                    {
                        "start_date": f"{fy - 1}-10-01",
                        "end_date": f"{fy}-09-30"
                    }
                ],
                "award_amounts": [
                    {
                        "lower_bound": 5000000,
                        "upper_bound": 50000000000
                    }
                ],
            },
            "fields": [
                "Award ID",
                "Recipient Name",
                "Award Amount",
                "Total Outlayed Amount",
                "Description",
                "Start Date",
                "End Date",
                "Award Type",
                "Awarding Agency",
                "Awarding Sub Agency",
                "Place of Performance City Code",
                "Place of Performance State Code",
            ],
            "sort": "Start Date",
            "order": "desc",
            "limit": 25,
            "page": 1,
            "subawards": False,
        }

        try:
            r = requests.post(
                f"{USASPENDING_BASE}/search/spending_by_award/",
                headers=HEADERS,
                json=payload,
                timeout=30,
            )
            r.raise_for_status()
            data = r.json()
            results = data.get("results", [])
            for rec in results:
                rec["_fy"] = fy
                rec["_scraped_at"] = SCRAPED_AT
            all_results.extend(results)
            log.info("  FY%d: %d records", fy, len(results))
        except requests.RequestException as e:
            log.error("  USAspending recent FY%d error: %s", fy, e)

        time.sleep(0.5)

    log.info("Recent awards: %d total records", len(all_results))
    save_json(RAW_DIR / "usaspending_recent_hi.json", all_results)


# ---------------------------------------------------------------------------
# 2b. Defense.gov Contracts RSS
# ---------------------------------------------------------------------------
def fetch_defense_gov_rss() -> None:
    log.info("=== Fetching Defense.gov Contracts RSS ===")
    url = (
        "https://www.defense.gov/DesktopModules/ArticleCS/RSS.ashx"
        "?ContentType=400&Site=945&max=10"
    )
    hawaii_items = []

    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        if r.status_code in (403, 429, 503):
            log.warning(
                "Defense.gov RSS returned HTTP %d — blocked by CDN. "
                "Saving empty result; will retry in production with rotating UA.",
                r.status_code,
            )
            save_json(RAW_DIR / "defense_gov_hi.json", {
                "status": f"blocked_http_{r.status_code}",
                "url": url,
                "_scraped_at": SCRAPED_AT,
                "items": [],
            })
            return

        r.raise_for_status()
        feed = feedparser.parse(r.text)
        log.info("  Defense.gov RSS: %d total entries", len(feed.entries))

        for entry in feed.entries:
            text = " ".join([
                entry.get("title", ""),
                entry.get("summary", ""),
                entry.get("content", [{}])[0].get("value", "") if entry.get("content") else "",
            ]).lower()

            if any(kw in text for kw in HAWAII_KEYWORDS):
                hawaii_items.append({
                    "title": entry.get("title", ""),
                    "link": entry.get("link", ""),
                    "published": entry.get("published", ""),
                    "summary": entry.get("summary", ""),
                    "_scraped_at": SCRAPED_AT,
                })

        log.info("  Defense.gov Hawaii items: %d", len(hawaii_items))

    except requests.RequestException as e:
        log.warning("Defense.gov RSS fetch error: %s — saving empty result.", e)
        hawaii_items = []

    save_json(RAW_DIR / "defense_gov_hi.json", {
        "status": "ok" if hawaii_items else "no_hawaii_items",
        "url": url,
        "_scraped_at": SCRAPED_AT,
        "items": hawaii_items,
    })


# ---------------------------------------------------------------------------
# 2c. Advanced Manufacturing Google News RSS
# ---------------------------------------------------------------------------
ADV_MFG_QUERIES = [
    {
        "id": "additive_mfg_the_forge",
        "label": "Additive Manufacturing / The Forge",
        "q": '(Hawaii OR "Pearl Harbor" OR Schofield) AND ("additive manufacturing" OR "3D printing" OR "The Forge")',
    },
    {
        "id": "pacific_greenfield_honcc",
        "label": "Pacific Greenfield / HonCC IBAS / Kuʻi Hao",
        "q": '(Hawaii OR Oahu) AND ("Pacific Greenfield" OR "Honolulu Community College" OR IBAS OR "Ku\'i Hao")',
    },
    {
        "id": "phnsy_robotics_htdc",
        "label": "PHNSY Robotics / STARR / HTDC",
        "q": '(Hawaii OR PHNSY) AND (robotics OR STARR OR HTDC) defense manufacturing',
    },
]


def fetch_adv_mfg_news() -> None:
    log.info("=== Fetching Advanced Manufacturing News (Google News RSS) ===")
    all_articles = []

    for query in ADV_MFG_QUERIES:
        log.info("  Query: %s", query["label"])
        encoded_q = requests.utils.quote(query["q"])
        url = f"https://news.google.com/rss/search?q={encoded_q}&hl=en-US&gl=US&ceid=US:en"

        try:
            # Google News RSS works best with a real browser UA
            r = requests.get(url, headers=HEADERS, timeout=20)
            if r.status_code == 429:
                log.warning("  Google News rate-limited for query '%s' — skipping.", query["label"])
                time.sleep(5)
                continue
            r.raise_for_status()
            feed = feedparser.parse(r.text)
            log.info("  '%s': %d articles", query["label"], len(feed.entries))

            for entry in feed.entries:
                all_articles.append({
                    "query_id": query["id"],
                    "query_label": query["label"],
                    "title": entry.get("title", ""),
                    "link": entry.get("link", ""),
                    "published": entry.get("published", ""),
                    "source": entry.get("source", {}).get("title", "") if isinstance(entry.get("source"), dict) else "",
                    "summary": entry.get("summary", "")[:500],
                    "_scraped_at": SCRAPED_AT,
                })

        except requests.RequestException as e:
            log.warning("  Google News error for '%s': %s", query["label"], e)

        time.sleep(2)  # polite gap between queries

    log.info("Advanced mfg news: %d total articles", len(all_articles))
    save_json(RAW_DIR / "adv_mfg_news.json", all_articles)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    log.info("UHERO DoD Intel — Data Fetch Starting at %s", SCRAPED_AT)
    log.info("Output dir: %s", RAW_DIR)

    fetch_historical_baseline()
    fetch_recent_awards()
    fetch_defense_gov_rss()
    fetch_adv_mfg_news()

    # Summary
    log.info("=== Fetch Complete ===")
    for fname in [
        "usaspending_fy23_fy26_baseline.json",
        "usaspending_recent_hi.json",
        "defense_gov_hi.json",
        "adv_mfg_news.json",
    ]:
        fpath = RAW_DIR / fname
        if fpath.exists():
            size_kb = fpath.stat().st_size / 1024
            data = json.loads(fpath.read_text())
            count = len(data) if isinstance(data, list) else len(data.get("items", [data]))
            log.info("  ✓ %-45s  %6.1f KB  %d records", fname, size_kb, count)
        else:
            log.warning("  ✗ %s MISSING", fname)


if __name__ == "__main__":
    main()
