#!/usr/bin/env python3
"""
Fetch active Hawaiʻi DoD solicitations and notices from the SAM.gov Opportunities v2 API.

Reads SAM_API_KEY from environment or local .env file.
Uses a single API call (limit=100) for state=HI over a 30-day window to stay well
within the free 10 req/day basic quota, filters for DEPT OF DEFENSE, and appends/
deduplicates by notice_id into data/hawaii_sam_opps.csv.
"""

from __future__ import annotations

import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode

try:
    from scripts.common import atomic_write_csv, http_json_request, is_pacific_aor_non_hi, load_csv_dict, load_env_var
except ImportError:
    from common import atomic_write_csv, http_json_request, is_pacific_aor_non_hi, load_csv_dict, load_env_var

API_URL = "https://api.sam.gov/opportunities/v2/search"
LOOKBACK_DAYS = 30
PAGE_LIMIT = 100
MAX_PAGES = 3

Q_EXCLUDE_KEYWORDS = (
    "valve", "coveralls", "grit", "gasket",
    "keynote", "workshop", "custodial", "refuse",
)
ADV_MFG_SIGNAL_KEYWORDS = (
    "additive", "3d print", "robotic", "autonomous", "uncrewed", "unmanned",
    "sbir", "sttr", "the forge", "ilab", "starr", "ibas", "icam",
    "pacific greenfield", "advanced manufacturing", "prototyp", "r&d",
    "experimentation", "iteams",
)
MAJOR_PROGRAM_REGEX = re.compile(
    r"\b(?:ota|other transaction|milcon|mcon|dry\s*dock|drydock|shipyard|"
    r"phnsy|siop|ship\s+repair|submarine|design-build|macc|waterfront|wharf|pier)\b"
)


def dedup_sam_notices(rows: list[dict]) -> list[dict]:
    """Deduplicate SAM notices by non-blank solicitation_number, keeping the newest posted notice."""
    by_sol: dict[str, dict] = {}
    blank_sol: dict[str, dict] = {}
    for r in rows:
        sol = (r.get("solicitation_number") or "").strip().upper()
        nid = (r.get("notice_id") or "").strip()
        if sol:
            prev = by_sol.get(sol)
            cur_key = (str(r.get("posted_date") or ""), str(r.get("last_observed") or ""), nid)
            if prev is None:
                by_sol[sol] = r
            else:
                prev_key = (str(prev.get("posted_date") or ""), str(prev.get("last_observed") or ""), (prev.get("notice_id") or "").strip())
                if cur_key > prev_key:
                    by_sol[sol] = r
        elif nid:
            blank_sol[nid] = r
    return list(by_sol.values()) + list(blank_sol.values())


def is_major_signal(row: dict) -> bool:
    """Return True if a SAM.gov notice passes the tightened high-signal gate for Slack Section 3."""
    sol = (row.get("solicitation_number") or "").strip().upper()
    title = (row.get("title") or "").strip()
    title_l = title.lower()
    ntype_l = (row.get("notice_type") or "").strip().lower()
    naics = (row.get("naics_code") or "").strip()

    # Hard-exclude DLA supply quotes, surplus sales, and off-island Pacific AOR notices
    if sol.startswith("SPMYM4"):
        return False
    if "sale of surplus" in ntype_l or "sale of surplus" in title_l or "metalsale" in sol.lower():
        return False
    geo_blob = " ".join(
        str(row.get(k) or "") for k in ("title", "solicitation_number", "pop_state", "pop_city")
    )
    if is_pacific_aor_non_hi(geo_blob):
        return False

    # Hard-exclude Q-series / SAP quotes (even under NAICS 23*), preserving only explicit
    # major ship-repair exceptions (e.g., N32253 PHNSY / NAICS 336611) without parts keywords
    is_q_series = bool(re.search(r"(?:-Q-|\d{2}-?Q-?[A-Z0-9]|-Q$|^Q-)", sol))
    if is_q_series:
        if any(k in title_l for k in Q_EXCLUDE_KEYWORDS):
            return False
        if naics != "336611" and not sol.startswith("N32253"):
            return False

    # Require $1M+ award amount, major NAICS (23*, 336611, 5417*), or explicit major-program/Adv Mfg signal
    amt_raw = row.get("award_amount") or ""
    if amt_raw:
        try:
            if float(amt_raw) >= 1_000_000:
                return True
        except (ValueError, TypeError):
            pass

    if naics.startswith("23") or naics == "336611" or naics.startswith("5417"):
        return True

    signal_blob = f"{title_l} {sol.lower()}"
    if MAJOR_PROGRAM_REGEX.search(signal_blob):
        return True

    if any(re.search(rf"\b{re.escape(k)}", title_l) for k in ADV_MFG_SIGNAL_KEYWORDS):
        return True

    return False

CSV_COLUMNS = [
    "notice_id",
    "solicitation_number",
    "notice_type",
    "title",
    "agency",
    "naics_code",
    "set_aside",
    "award_amount",
    "est_magnitude",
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
                "est_magnitude": "",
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


def merge_sam_rows(
    existing_by_id: dict[str, dict],
    fetched: list[dict],
    today_str: str,
) -> tuple[dict[str, dict], int, int]:
    """Merge fetched SAM rows into existing dict, preserving first_observed and non-blank est_magnitude."""
    merged = {k: dict(v) for k, v in existing_by_id.items()}
    newly_added = 0
    updated_existing = 0

    for raw_item in fetched:
        item = dict(raw_item)
        nid = item["notice_id"]
        if nid in merged:
            prev = merged[nid]
            item["first_observed"] = prev.get("first_observed") or today_str
            item["last_observed"] = today_str
            existing_mag = (prev.get("est_magnitude") or "").strip()
            if existing_mag:
                item["est_magnitude"] = existing_mag
            else:
                item.setdefault("est_magnitude", "")
            merged[nid] = item
            updated_existing += 1
        else:
            item.setdefault("est_magnitude", "")
            merged[nid] = item
            newly_added += 1

    return merged, newly_added, updated_existing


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

    existing = load_csv_dict(out_path, "notice_id")
    merged, newly_added, updated_existing = merge_sam_rows(existing, fetched, today_str)

    final_rows = sorted(
        merged.values(),
        key=lambda r: (r.get("posted_date") or "", r.get("notice_id") or ""),
        reverse=True,
    )

    atomic_write_csv(out_path, CSV_COLUMNS, final_rows)

    major_count = sum(1 for r in final_rows if is_major_signal(r))
    print(f"Total DoD HI SAM opportunities: {len(final_rows)} ({major_count} major signal)")
    print(f"Change detection: {newly_added} new notices added, {updated_existing} existing notices updated")
    print(f"Saved to {out_path}")


if __name__ == "__main__":
    main()
