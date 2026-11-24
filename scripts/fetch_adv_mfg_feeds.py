#!/usr/bin/env python3
"""
Fetch Hawaiʻi DoD & Advanced Manufacturing news from open primary feeds.

Queries unauthenticated official endpoints:
- University of Hawaiʻi News WordPress JSON API (hawaii.edu/news/wp-json/wp/v2/posts)
- DVIDS News RSS feed (dvidshub.net/rss/news)

Filters strictly for Hawaiʻi DoD + Advanced Manufacturing / 3D printing /
IBAS / The Forge / PHNSY / INDOPACOM keywords (excluding sports/unrelated news)
and deduplicates by URL into data/hawaii_adv_mfg_news.csv.
"""

import csv
import html
import json
import re
import ssl
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()

CSV_COLUMNS = [
    "url",
    "source",
    "title",
    "published_date",
    "matched_keywords",
    "first_observed",
    "last_observed",
]

UH_SEARCH_TERMS = [
    "advanced manufacturing",
    "Department of Defense",
    "IBAS",
    "Pearl Harbor Naval Shipyard",
]

HI_KEYWORDS = (
    "hawaii", "hawaiʻi", "oahu", "oʻahu", "pearl harbor",
    "schofield", "indopacom", "rimpac", "honolulu", "maui", "kauai",
)
STRICT_DEFENSE_TERMS = (
    "department of defense", "dod", "u.s. navy", "u.s. army", "military",
    "indopacom", "navfac", "phnsy", "pearl harbor naval shipyard", "ibas",
    "the forge", "marine corps", "devcom", "rimpac",
)
STRICT_MFG_TERMS = (
    "3d print", "additive manufacturing", "advanced manufacturing",
    "the forge", "ibas", "robotics", "uncrewed", "unmanned", "shipyard",
)


def _clean_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return " ".join(html.unescape(text).split())


def _match_keywords(blob: str, keywords: tuple[str, ...]) -> list[str]:
    return [kw for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", blob)]


def fetch_uh_news(today_str: str) -> list[dict]:
    """Query UH News WordPress API for DoD + manufacturing/robotics stories (2025+)."""
    seen: dict[str, dict] = {}
    for term in UH_SEARCH_TERMS:
        params = urlencode({
            "search": term,
            "per_page": 10,
            "after": "2025-01-01T00:00:00",
        })
        url = f"https://www.hawaii.edu/news/wp-json/wp/v2/posts?{params}"
        req = Request(url, headers={"User-Agent": "uhero-dod-intel/0.2"})
        try:
            with urlopen(req, timeout=15, context=SSL_CTX) as resp:
                posts = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"  [warn] UH News ({term}): {e}")
            continue
        for p in posts:
            link = (p.get("link") or "").strip()
            title = _clean_html((p.get("title") or {}).get("rendered", ""))
            excerpt = _clean_html((p.get("excerpt") or {}).get("rendered", ""))
            content = _clean_html((p.get("content") or {}).get("rendered", ""))
            blob = f"{title} {excerpt} {content}".lower()
            def_hits = _match_keywords(blob, STRICT_DEFENSE_TERMS)
            mfg_hits = _match_keywords(blob, STRICT_MFG_TERMS)
            if not link or not (def_hits and mfg_hits):
                continue
            pub_date = str(p.get("date") or "")[:10]
            seen[link] = {
                "url": link,
                "source": "UH News",
                "title": title,
                "published_date": pub_date,
                "matched_keywords": ", ".join(sorted(set(def_hits + mfg_hits))),
                "first_observed": today_str,
                "last_observed": today_str,
            }
    return list(seen.values())


def fetch_dvids_rss(today_str: str) -> list[dict]:
    """Fetch DVIDS RSS news feed and filter for Hawaiʻi + Adv Mfg / DoD tech."""
    url = "https://www.dvidshub.net/rss/news"
    req = Request(url, headers={"User-Agent": "uhero-dod-intel/0.2"})
    items: list[dict] = []
    try:
        with urlopen(req, timeout=15, context=SSL_CTX) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
    except Exception as e:
        print(f"  [warn] DVIDS RSS: {e}")
        return items

    for item in root.findall("./channel/item"):
        link = (item.findtext("link") or "").strip()
        title = _clean_html(item.findtext("title") or "")
        desc = _clean_html(item.findtext("description") or "")
        pub_raw = (item.findtext("pubDate") or "").strip()
        try:
            pub_date = parsedate_to_datetime(pub_raw).strftime("%Y-%m-%d")
        except Exception:
            pub_date = today_str
        blob = f"{title} {desc}".lower()
        hi_hit = any(k in blob for k in HI_KEYWORDS)
        mfg_hits = [k for k in STRICT_MFG_TERMS if k in blob]
        if link and hi_hit and mfg_hits:
            items.append({
                "url": link,
                "source": "DVIDS",
                "title": title,
                "published_date": pub_date,
                "matched_keywords": ", ".join(sorted(set(mfg_hits))),
                "first_observed": today_str,
                "last_observed": today_str,
            })
    return items


def load_existing(csv_path: Path) -> dict[str, dict]:
    records: dict[str, dict] = {}
    if not csv_path.exists():
        return records
    with open(csv_path, "r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            u = (row.get("url") or "").strip()
            if u:
                records[u] = row
    return records


def main():
    repo_root = Path(__file__).resolve().parent.parent
    out_dir = repo_root / "data"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "hawaii_adv_mfg_news.csv"
    today_str = datetime.now().strftime("%Y-%m-%d")

    fetched = fetch_uh_news(today_str) + fetch_dvids_rss(today_str)
    merged = load_existing(out_path)

    newly_added = 0
    updated_existing = 0

    for item in fetched:
        u = item["url"]
        if u in merged:
            item["first_observed"] = merged[u].get("first_observed") or today_str
            item["last_observed"] = today_str
            merged[u] = item
            updated_existing += 1
        else:
            merged[u] = item
            newly_added += 1

    final_rows = sorted(
        merged.values(),
        key=lambda r: (r.get("published_date") or "", r.get("url") or ""),
        reverse=True,
    )

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in final_rows:
            writer.writerow({col: r.get(col, "") for col in CSV_COLUMNS})

    print(f"Total Adv Mfg / DoD news items: {len(final_rows)}")
    print(f"Change detection: {newly_added} new items added, {updated_existing} existing items updated")
    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
