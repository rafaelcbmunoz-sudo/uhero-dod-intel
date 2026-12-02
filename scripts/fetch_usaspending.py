#!/usr/bin/env python3
"""
Fetch Hawaiʻi DoD prime contract awards (≥ $1M) from USAspending.gov.

Uses the public USAspending.gov REST endpoint with zero API keys required.
Features:
- Separate queries for firm Contracts vs. IDVs
- Tier tagging: Major (≥$10M) vs. Mid ($1M–$10M)
- Status tracking: Active (end_date >= today) vs. Expired/Closeout Mod
- Deterministic est_monthly_burn_usd computed ONLY for Active Contract rows
- Change-detection append and deduplication by award_id (preserves first_observed)

Output: data/hawaii_dod_awards.csv
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    from scripts.common import (
        atomic_write_csv,
        award_dedup_key,
        http_json_request,
        load_csv_rows,
    )
except ImportError:
    from common import (
        atomic_write_csv,
        award_dedup_key,
        http_json_request,
        load_csv_rows,
    )

API_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
AWARD_DETAIL_URL = "https://api.usaspending.gov/api/v2/awards/"
MIN_AWARD = 1_000_000
MAJOR_THRESHOLD = 10_000_000
LOOKBACK_DAYS = 1095
MAX_PAGES = 20
IDV_MAX_PAGES = 5

FIELDS = [
    "Award ID", "Award Type", "Recipient Name", "Recipient Location",
    "Place of Performance State Code", "Award Amount",
    "Start Date", "End Date", "Awarding Sub Agency", "Description",
    "NAICS Code", "PSC Code", "generated_internal_id",
]

CSV_COLUMNS = [
    "award_id",
    "tier",
    "sector_tag",
    "status",
    "award_category",
    "award_type",
    "naics_code",
    "psc_code",
    "recipient_name",
    "recipient_state",
    "is_local_prime",
    "is_pacific_aor_non_hi",
    "place_of_performance_state",
    "award_amount",
    "est_monthly_burn_usd",
    "start_date",
    "end_date",
    "awarding_sub_agency",
    "description",
    "usaspending_url",
    "first_observed",
    "last_observed",
]

CONTRACT_CODES = ["A", "B", "C", "D"]
IDV_CODES = ["IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C",
             "IDV_C", "IDV_D", "IDV_E"]


def months_between(start_str: str, end_str: str) -> int:
    """Calculate elapsed months between two YYYY-MM-DD dates (minimum 1)."""
    try:
        s = datetime.strptime(str(start_str)[:10], "%Y-%m-%d")
        e = datetime.strptime(str(end_str)[:10], "%Y-%m-%d")
        days = (e - s).days
        if days <= 0:
            return 1
        return max(int(round(days / 30.4375)), 1)
    except Exception:
        return 1


def get_status(end_date_str: str, today_str: str) -> str:
    """Return Active if performance period end_date >= today, else Expired/Closeout Mod."""
    try:
        if str(end_date_str)[:10] >= today_str:
            return "Active"
        return "Expired/Closeout Mod"
    except Exception:
        return "Active"


def get_tier(amount_val: any) -> str:
    try:
        return "Major (≥$10M)" if float(amount_val or 0) >= MAJOR_THRESHOLD else "Mid ($1M–$10M)"
    except (ValueError, TypeError):
        return "Mid ($1M–$10M)"


def is_pacific_aor_non_hi(description: str) -> bool:
    """Detect contracts administered from HI whose description specifies work outside Hawaiʻi."""
    desc = (description or "").lower()
    if not desc:
        return False
    non_hi_markers = (
        "kwajalein", "marshall islands", "republic of the marshall",
        "andersen afb", "guam", "apra harbor", "tinian", "saipan",
        "mariana islands", "palau", "wake island", "diego garcia",
        "salt lake city", "okinawa", "yokosuka", "conus",
    )
    if not any(m in desc for m in non_hi_markers):
        return False
    hi_markers = (
        "hawaii", "oahu", "oʻahu", "pearl harbor", "hickam", "schofield",
        "kaneohe", "pohakuloa", "tripler", "barking sands", "wheeler",
        "fort shafter", "maui", "kauai", "hilo", "kona",
    )
    return not any(h in desc for h in hi_markers)


def classify_sector(
    description: str,
    recipient: str = "",
    sub_agency: str = "",
    award_id: str = "",
    naics_code: str = "",
    psc_code: str = "",
) -> str:
    """Deterministically map a prime award to a sector tag using NAICS/PSC first, then keywords."""
    desc_lower = (description or "").lower()
    desc_sub = f"{description} {sub_agency}".lower()
    blob = f"{description} {recipient} {sub_agency}".lower()
    aid = (award_id or "").upper()
    naics = (naics_code or "").strip()
    psc = (psc_code or "").strip().upper()

    # 1. Explicit utilities, custodial, waste, groundskeeping, and commissary ops -> [Base Ops]
    if psc.startswith(("S201", "S205", "S208", "S216")) or any(k in blob for k in (
        "hawaiian electric", "electric company", "electric utility",
        "utility service", "power purchase", "kauai island utility",
        "maui electric", "hawaii gas", "pural water", "aqua engineers",
        "shelf stocking", "custodial", "solid waste", "refuse",
        "groundskeeping", "grounds maintenance", "grease trap", "janitorial",
    )):
        return "[Base Ops]"

    # 2. Deterministic NAICS / PSC classification
    if naics.startswith("23") or psc.startswith(("Y", "Z2")):
        return "[MILCON]"
    if psc.startswith("Z1"):
        return "[Base Ops]"
    if naics == "336611" or psc.startswith(("J019", "J999", "19")):
        return "[Ship Repair]"
    if naics.startswith("5415") or psc.startswith("D"):
        return "[IT/Cyber]"
    if naics.startswith("5417") or psc.startswith("A"):
        return "[R&D/Tech]"
    if naics.startswith("5416") or psc.startswith("R4"):
        return "[Consulting]"

    # 3. Keyword fallback (MILCON checked BEFORE Ship Repair so Dry Dock 3 MCON -> [MILCON];
    #    no blanket N62478 prefix override; IT/Cyber excludes recipient_name)
    if any(k in blob for k in (
        "sbir", "sttr", "experimentation", "iteams", "maestro",
        "additive", "3d print", "robotic", "autonomous", "uncrewed", "unmanned",
    )):
        return "[R&D/Tech]"
    if any(k in desc_lower for k in (
        "mcon", "milcon", "construction", "family housing",
        "dry dock 3 replacement", "drydock replacement",
        "modular facility", "site work", "dredg", "pier", "wharf",
        "facilities engineering",
    )):
        return "[MILCON]"
    if any(k in desc_sub for k in (
        "ship", "drydock", "dry dock", "pacflt", "score modular",
        "vessel", "hull", "maritime", "naval shipyard",
    )) or aid.startswith("N32253"):
        return "[Ship Repair]"
    if any(k in desc_sub for k in (
        "c4", "c5isr", "network", "agun", "cyber", "software",
        "cross domain", "deoc", "it system", "j6 support",
    )):
        return "[IT/Cyber]"
    if any(k in blob for k in (
        "deloitte", "professional services", "acquisition support",
        "genmod", "financial management", "analytic", "consulting",
        "advisory and assistance",
    )):
        return "[Consulting]"
    return "[Base Ops]"


def _parse_ymd(date_str: Any) -> datetime | None:
    """Parse a YYYY-MM-DD prefix, returning None when missing or invalid."""
    s = str(date_str or "").strip()[:10]
    if len(s) != 10:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except ValueError:
        return None


def compute_monthly_burn(category: str, status: str, amount_val: any, start_str: str, end_str: str) -> any:
    """Compute monthly burn ONLY for Active Contract rows with valid dates; blank otherwise."""
    if category != "Contract" or status != "Active":
        return ""
    if _parse_ymd(start_str) is None or _parse_ymd(end_str) is None:
        return ""
    try:
        amt = float(amount_val or 0)
        m = max(months_between(start_str, end_str), 1)
        return round(amt / m, 2)
    except (ValueError, TypeError):
        return ""


def build_payload(award_type_codes: list[str], page: int = 1, min_award: int | None = MIN_AWARD) -> dict:
    cutoff = (datetime.now() - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    filters: dict[str, Any] = {
        "time_period": [{"start_date": cutoff,
                         "end_date": datetime.now().strftime("%Y-%m-%d")}],
        "award_type_codes": award_type_codes,
        "agencies": [{"type": "funding", "tier": "toptier",
                      "name": "Department of Defense"}],
        "place_of_performance_locations": [{"country": "USA", "state": "HI"}],
    }
    if min_award is not None:
        filters["award_amounts"] = [{"lower_bound": min_award}]
    return {
        "filters": filters,
        "fields": FIELDS,
        "page": page,
        "limit": 100,
        "sort": "Award Amount",
        "order": "desc",
    }


def fetch_award_naics_psc(generated_internal_id: str) -> tuple[str, str]:
    """Fetch NAICS and PSC codes from /api/v2/awards/{gid}/ when missing from search projection."""
    if not generated_internal_id:
        return "", ""
    try:
        _, data = http_json_request(f"{AWARD_DETAIL_URL}{generated_internal_id}/", timeout=15, max_retries=1)
        tx = data.get("latest_transaction_contract_data") or {}
        naics = str(tx.get("naics") or "").strip()
        psc = str(tx.get("product_or_service_code") or "").strip()
        return naics, psc
    except Exception:
        return "", ""


def load_existing_csv(csv_path: Path) -> dict[str, dict]:
    """Load existing records keyed by unique award_dedup_key, preserving first_observed."""
    records: dict[str, dict] = {}
    for row in load_csv_rows(csv_path):
        k = award_dedup_key(row)
        if k:
            records[k] = row
    return records


def _fetch_group(
    codes: list[str],
    category_label: str,
    *,
    min_award: int | None = MIN_AWARD,
    max_pages: int = MAX_PAGES,
) -> list[dict]:
    """Page through the API for one award-type group (up to max_pages)."""
    rows: list[dict] = []
    page = 1
    today_str = datetime.now().strftime("%Y-%m-%d")
    while page <= max_pages:
        _, data = http_json_request(
            API_URL,
            method="POST",
            payload=build_payload(codes, page, min_award=min_award),
            timeout=30,
        )
        results = data.get("results", [])
        if not results:
            break
        for r in results:
            gid = r.get("generated_internal_id", "")
            url = f"https://www.usaspending.gov/award/{gid}" if gid else ""
            award_amount = r.get("Award Amount", "")
            start_date = r.get("Start Date", "")
            end_date = r.get("End Date", "")
            status = get_status(end_date, today_str)
            tier = get_tier(award_amount)
            desc_clean = (r.get("Description") or "").strip()
            rec_clean = r.get("Recipient Name", "")
            sub_ag = r.get("Awarding Sub Agency", "")
            aid_val = r.get("Award ID", "")
            naics_val = str(r.get("NAICS Code") or "").strip()
            psc_val = str(r.get("PSC Code") or "").strip()
            rec_loc = r.get("Recipient Location") or {}
            rec_state = (rec_loc.get("state_code") or rec_loc.get("location_country_code") or "").strip()
            is_local = rec_state == "HI"
            non_hi_aor = is_pacific_aor_non_hi(desc_clean)
            pop_state = (r.get("Place of Performance State Code") or "HI").strip()
            sector = classify_sector(desc_clean, rec_clean, sub_ag, aid_val, naics_val, psc_val)
            burn = compute_monthly_burn(category_label, status, award_amount, start_date, end_date)

            rows.append({
                "award_id": aid_val,
                "tier": tier,
                "sector_tag": sector,
                "status": status,
                "award_category": category_label,
                "award_type": r.get("Award Type", category_label),
                "naics_code": naics_val,
                "psc_code": psc_val,
                "recipient_name": rec_clean,
                "recipient_state": rec_state,
                "is_local_prime": is_local,
                "is_pacific_aor_non_hi": non_hi_aor,
                "place_of_performance_state": pop_state,
                "award_amount": award_amount,
                "est_monthly_burn_usd": burn,
                "start_date": start_date,
                "end_date": end_date,
                "awarding_sub_agency": r.get("Awarding Sub Agency", ""),
                "description": desc_clean,
                "usaspending_url": url,
                "first_observed": today_str,
                "last_observed": today_str,
            })
        has_next = bool(data.get("page_metadata", {}).get("hasNext", False))
        if not has_next:
            break
        if page == max_pages:
            print(
                f"Warning: {category_label} reached max_pages ({max_pages}); results may be truncated.",
                file=sys.stderr,
            )
        page += 1
    return rows


def main():
    out_dir = Path(__file__).resolve().parent.parent / "data"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / "hawaii_dod_awards.csv"
    today_str = datetime.now().strftime("%Y-%m-%d")

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_contracts = pool.submit(_fetch_group, CONTRACT_CODES, "Contract", min_award=MIN_AWARD, max_pages=MAX_PAGES)
        f_idvs = pool.submit(_fetch_group, IDV_CODES, "IDV", min_award=None, max_pages=IDV_MAX_PAGES)
        fetched_awards = f_contracts.result() + f_idvs.result()

    existing_records = load_existing_csv(out_path)
    newly_added = 0
    updated_existing = 0

    merged_records: dict[str, dict] = {}
    for key, old_row in existing_records.items():
        aid = old_row.get("award_id", "").strip()
        cat = old_row.get("award_category") or old_row.get("award_type") or "Contract"
        old_row["award_category"] = "IDV" if "IDV" in cat else "Contract"
        status = get_status(old_row.get("end_date", ""), today_str)
        old_row["status"] = status
        old_row["tier"] = get_tier(old_row.get("award_amount"))
        old_row["is_pacific_aor_non_hi"] = is_pacific_aor_non_hi(old_row.get("description", ""))
        old_row["sector_tag"] = classify_sector(
            old_row.get("description", ""),
            old_row.get("recipient_name", ""),
            old_row.get("awarding_sub_agency", ""),
            aid,
            old_row.get("naics_code", ""),
            old_row.get("psc_code", ""),
        )
        if not old_row.get("place_of_performance_state"):
            old_row["place_of_performance_state"] = "HI"
        if old_row.get("is_local_prime") in ("", None):
            old_row["is_local_prime"] = old_row.get("recipient_state") == "HI"
        if not old_row.get("first_observed"):
            old_row["first_observed"] = old_row.get("start_date") or today_str
        old_row["last_observed"] = today_str
        old_row["est_monthly_burn_usd"] = compute_monthly_burn(
            old_row["award_category"], status, old_row.get("award_amount"), old_row.get("start_date"), old_row.get("end_date")
        )
        merged_records[key] = old_row

    for award in fetched_awards:
        key = award_dedup_key(award)
        if key in merged_records:
            prev = merged_records[key]
            award["first_observed"] = prev.get("first_observed") or today_str
            award["last_observed"] = today_str
            if not award.get("naics_code") and prev.get("naics_code"):
                award["naics_code"] = prev["naics_code"]
            if not award.get("psc_code") and prev.get("psc_code"):
                award["psc_code"] = prev["psc_code"]
            award["sector_tag"] = classify_sector(
                award.get("description", ""),
                award.get("recipient_name", ""),
                award.get("awarding_sub_agency", ""),
                award.get("award_id", ""),
                award.get("naics_code", ""),
                award.get("psc_code", ""),
            )
            merged_records[key] = award
            updated_existing += 1
        else:
            award["first_observed"] = today_str
            award["last_observed"] = today_str
            merged_records[key] = award
            newly_added += 1

    # Enrich active contracts missing NAICS/PSC via /api/v2/awards/{gid}/
    missing_meta_keys = [
        k for k, r in merged_records.items()
        if r.get("award_category") == "Contract"
        and r.get("status") == "Active"
        and (not r.get("naics_code") or not r.get("psc_code"))
        and "/award/" in str(r.get("usaspending_url") or "")
    ]
    if missing_meta_keys:
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {
                pool.submit(
                    fetch_award_naics_psc,
                    str(merged_records[k]["usaspending_url"]).rsplit("/award/", 1)[-1],
                ): k
                for k in missing_meta_keys
            }
            for fut, k in [(f, futs[f]) for f in futs]:
                naics_v, psc_v = fut.result()
                row = merged_records[k]
                if naics_v:
                    row["naics_code"] = naics_v
                if psc_v:
                    row["psc_code"] = psc_v
                if naics_v or psc_v:
                    row["sector_tag"] = classify_sector(
                        row.get("description", ""),
                        row.get("recipient_name", ""),
                        row.get("awarding_sub_agency", ""),
                        row.get("award_id", ""),
                        row.get("naics_code", ""),
                        row.get("psc_code", ""),
                    )

    final_rows = list(merged_records.values())
    final_rows.sort(
        key=lambda r: (
            0 if r.get("award_category") == "Contract" else 1,
            -float(r.get("award_amount") or 0)
        )
    )

    atomic_write_csv(out_path, CSV_COLUMNS, final_rows)

    active_contracts = sum(1 for r in final_rows if r.get("award_category") == "Contract" and r.get("status") == "Active")
    expired_contracts = sum(1 for r in final_rows if r.get("award_category") == "Contract" and r.get("status") != "Active")
    total_idvs = sum(1 for r in final_rows if r.get("award_category") == "IDV")
    active_burn_total = sum(float(r["est_monthly_burn_usd"]) for r in final_rows if r.get("est_monthly_burn_usd"))
    duplicate_count = len(final_rows) - len(set(award_dedup_key(r) for r in final_rows))

    print(f"Total Contract rows: {len(final_rows)} ({active_contracts} Active, {expired_contracts} Expired/Closeout Mod)")
    print(f"Total IDV rows: {total_idvs}")
    print(f"Active Contract aggregate monthly burn: ${active_burn_total:,.2f} (${active_burn_total/1e6:.2f}M/mo)")
    print(f"Change detection: {newly_added} new rows added, {updated_existing} existing rows updated")
    print(f"Integrity check: Confirmed {duplicate_count} duplicate keys ({len(final_rows)} unique awards)")


if __name__ == "__main__":
    main()
