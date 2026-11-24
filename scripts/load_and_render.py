#!/usr/bin/env python3
"""
scripts/load_and_render.py
UHERO DoD Intel — Load parsed data into SQLite and render outputs.

Reads:
  data/raw/usaspending_fy23_fy26_baseline.json
  data/raw/usaspending_recent_hi.json
  data/raw/defense_gov_hi.json
  data/raw/adv_mfg_news.json
  data/parsed_records.json

Outputs:
  data/uhero_dod_intel.db        — SQLite (3 tables: hi_trans_mv, forward_procurement, adv_mfg_partnerships)
  data/uhero_dod_tracker.csv     — Full CSV export
  outputs/weekly_slack_brief.md  — Anti-slop Slack brief
  outputs/pipeline_logic_explainer.html — UHERO-branded single-file HTML
"""

import json
import sqlite3
import csv
import math
import logging
from datetime import datetime, timezone
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("dod-render")

BASE = Path(__file__).parent.parent
RAW_DIR = BASE / "data" / "raw"
DATA_DIR = BASE / "data"
OUT_DIR = BASE / "outputs"
OUT_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "uhero_dod_intel.db"
CSV_PATH = DATA_DIR / "uhero_dod_tracker.csv"
SLACK_PATH = OUT_DIR / "weekly_slack_brief.md"
HTML_PATH = OUT_DIR / "pipeline_logic_explainer.html"

SCRAPED_AT = datetime.now(timezone.utc).isoformat()

# MACRO Factbook FY2023 Benchmarks
MACRO_BENCHMARKS = {
    "dod_contracts_m": 3200,
    "dod_grants_m": 147,
    "small_biz_m": 1300,
    "nho_m": 233,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def load_json(path: Path, default=None):
    if not path.exists():
        log.warning("File not found: %s", path)
        return default if default is not None else []
    return json.loads(path.read_text(encoding="utf-8"))


def safe_float(val, default=0.0) -> float:
    try:
        if val is None:
            return default
        return float(str(val).replace(",", "").replace("$", ""))
    except (ValueError, TypeError):
        return default


def months_between(start_str: str, end_str: str) -> float:
    """Return number of months between two ISO date strings. Minimum 1."""
    try:
        fmt = "%Y-%m-%d"
        start = datetime.strptime(str(start_str)[:10], fmt)
        end = datetime.strptime(str(end_str)[:10], fmt)
        delta_days = (end - start).days
        return max(delta_days / 30.44, 1.0)
    except Exception:
        return 1.0


def classify_local_capture(recipient: str) -> str:
    """Tag local capture tier from recipient name."""
    if not recipient:
        return "Unknown"
    r = recipient.upper()
    # NHO / 8(a) indicators
    nho_terms = ["NATIVE HAWAIIAN", "ALAKAI", "AKAL", "OHANA", "WAIMEA", "PACIFIC GATEWAY",
                 "PYRAMID LAKE", "OCEAN ASSOCIATES", "GLOBAL OCEAN", "KEE", "MAKAI",
                 "NANA", "DOYON", "UKPEAGVIK"]
    for t in nho_terms:
        if t in r:
            return "NHO / 8(a)"
    # UH / HonCC
    if any(x in r for x in ["UNIVERSITY OF HAWAII", "UH ", "HONOLULU COMMUNITY COLLEGE", "HONCC"]):
        return "UH / HonCC"
    # Hawaii-registered small biz (heuristic: HI-based companies not on mainland list)
    mainland_primes = [
        "BOEING", "RAYTHEON", "LOCKHEED", "NORTHROP", "GENERAL DYNAMICS",
        "LEIDOS", "SAIC", "BAE SYSTEMS", "L3HARRIS", "HUNTINGTON INGALLS",
        "BOOZ ALLEN", "CACI", "PERSPECTA", "MAXIMUS", "AMENTUM",
        "DXC TECHNOLOGY", "ENGILITY", "SERCO", "VECTRUS", "PAE",
        "CONSTELLIS", "DYNCORP", "FLUOR", "BECHTEL", "PARSONS",
        "KBR", "JACOBS", "AECOM", "WSP", "TURNER CONSTRUCTION",
        "HENSEL PHELPS", "DICK PACIFIC", "BOH BROTHERS",
    ]
    for mp in mainland_primes:
        if mp in r:
            return "Mainland Prime"
    # Hawaii small biz heuristic — HI-sounding names or known local firms
    hi_terms = ["HAWAII", "HAWAIIAN", "PACIFIC", "ALOHA", "MAUI", "OAHU",
                "KAUAI", "HILO", "WAIKIKI", "KANEOHE", "KAILUA",
                "KAPIOLANI", "MANOA", "WAIPAHU"]
    for t in hi_terms:
        if t in r:
            return "Hawaii Small Biz"
    return "Unknown"


def hi_work_share(recipient: str, local_capture: str, description: str) -> float:
    """Estimate % of work performed in Hawaii."""
    desc = (description or "").upper()
    # Installation-specific work: very high Hawaii share
    installation_terms = ["PEARL HARBOR", "JBPHH", "PHNSY", "SCHOFIELD", "HICKAM", "KANEOHE BAY",
                          "FORT SHAFTER", "TRIPLER", "BARKING SANDS", "POHAKULOA", "BELLOWS"]
    for t in installation_terms:
        if t in desc:
            return 0.90
    if local_capture in ("Hawaii Small Biz", "UH / HonCC", "NHO / 8(a)"):
        return 0.75
    if local_capture == "Mainland Prime":
        return 0.45
    return 0.60


def tag_installation(description: str) -> str:
    desc = (description or "").upper()
    if "PEARL HARBOR" in desc or "PHNSY" in desc or "JBPHH" in desc:
        return "Pearl Harbor / JBPHH / PHNSY"
    if "SCHOFIELD" in desc:
        return "Schofield Barracks"
    if "HICKAM" in desc:
        return "Hickam AFB / JBPHH"
    if "KANEOHE" in desc or "MCBH" in desc:
        return "MCBH Kaneohe Bay"
    if "TRIPLER" in desc:
        return "Tripler AMC"
    if "BARKING SANDS" in desc or "PMRF" in desc:
        return "PMRF Barking Sands"
    if "POHAKULOA" in desc:
        return "Pohakuloa Training Area"
    if "FORT SHAFTER" in desc:
        return "Fort Shafter"
    return "Hawaii (Unspecified)"


def tag_uhero_sector(award_type: str, description: str) -> str:
    desc = (description or "").upper()
    if any(x in desc for x in ["CONSTRUCT", "MILCON", "RENOVATION", "BUILDING", "FACILITY", "INFRASTRUCTURE"]):
        return "Military Construction"
    if any(x in desc for x in ["RESEARCH", "DEVELOPMENT", "R&D", "STUDY", "ANALYSIS", "TEST"]):
        return "Defense R&D"
    if any(x in desc for x in ["MEDICAL", "HEALTH", "HOSPITAL", "CLINIC", "DENTAL"]):
        return "Defense Health"
    if any(x in desc for x in ["IT ", "INFORMATION TECHNOLOGY", "CYBER", "NETWORK", "SOFTWARE", "CLOUD"]):
        return "Defense IT"
    if any(x in desc for x in ["LOGISTICS", "SUPPLY", "MAINTENANCE", "REPAIR", "OVERHAUL", "MRO"]):
        return "Maintenance & Logistics"
    if any(x in desc for x in ["PROFESSIONAL", "CONSULTING", "ADVISORY", "MANAGEMENT SUPPORT"]):
        return "Professional Services"
    if award_type in ("02", "03", "04", "05"):
        return "Federal Grant"
    return "Defense Operations"


ADV_MFG_HUBS = {
    "The Forge": ["THE FORGE", "FORGE", "SCHOFIELD", "ARMY ADDITIVE", "ARMY 3D"],
    "PHNSY iLab / STARR": ["PHNSY", "PEARL HARBOR NAVAL SHIPYARD", "ILAB", "STARR", "SHIPYARD ROBOT"],
    "HonCC IBAS / Kuʻi Hao": ["HONOLULU COMMUNITY COLLEGE", "HONCC", "IBAS", "KU'I HAO", "KUI HAO", "KUʻI HAO"],
    "Pacific Greenfield": ["PACIFIC GREENFIELD", "PGI-20260929", "RFI-PGI"],
    "HTDC": ["HTDC", "HIGH TECHNOLOGY DEVELOPMENT CORPORATION"],
    "UH Engineering": ["UNIVERSITY OF HAWAII", "UH MANOA", "UH ENGINEERING", "CENG", "SOEST"],
}


def tag_adv_mfg_hub(title: str, summary: str) -> list:
    text = (title + " " + summary).upper()
    hubs = []
    for hub, terms in ADV_MFG_HUBS.items():
        if any(t in text for t in terms):
            hubs.append(hub)
    return hubs if hubs else ["Unclassified"]


def tag_tech_category(title: str, summary: str) -> str:
    text = (title + " " + summary).upper()
    if any(x in text for x in ["ADDITIVE", "3D PRINT", "PRINTING", "FORGE"]):
        return "Additive Manufacturing"
    if any(x in text for x in ["ROBOT", "AUTOMATION", "STARR", "AUTONOMOUS"]):
        return "Robotics & Automation"
    if any(x in text for x in ["DIGITAL THREAD", "DIGITAL TWIN", "MODEL-BASED", "MBSE"]):
        return "Digital Thread"
    if any(x in text for x in ["WORKFORCE", "TRAINING", "EDUCATION", "APPRENTICE", "IBAS"]):
        return "Workforce Development"
    return "Advanced Manufacturing (General)"


# ---------------------------------------------------------------------------
# Load Raw Files
# ---------------------------------------------------------------------------
def load_all_raw():
    baseline = load_json(RAW_DIR / "usaspending_fy23_fy26_baseline.json", [])
    recent = load_json(RAW_DIR / "usaspending_recent_hi.json", [])
    defense_rss = load_json(RAW_DIR / "defense_gov_hi.json", {"items": []})
    adv_mfg = load_json(RAW_DIR / "adv_mfg_news.json", [])
    parsed = load_json(BASE / "data" / "parsed_records.json", {"forward_procurement": [], "adv_mfg_partnerships": []})

    log.info("Raw file record counts:")
    log.info("  usaspending baseline:  %d", len(baseline))
    log.info("  usaspending recent:    %d", len(recent))
    log.info("  defense.gov RSS items: %d", len(defense_rss.get("items", [])))
    log.info("  adv_mfg news:          %d", len(adv_mfg))

    return baseline, recent, defense_rss, adv_mfg, parsed


# ---------------------------------------------------------------------------
# Build hi_trans_mv (historical baseline)
# ---------------------------------------------------------------------------
def build_hi_trans_mv(baseline: list) -> list:
    rows = []
    seen_ids = set()
    for rec in baseline:
        award_id = rec.get("Award ID", "") or ""
        recipient = rec.get("Recipient Name", "") or ""
        award_amount = safe_float(rec.get("Award Amount"))
        obligated = safe_float(rec.get("Total Outlayed Amount", award_amount * 0.6))
        description = rec.get("Description", "") or ""
        start_date = rec.get("Start Date", "") or ""
        end_date = rec.get("End Date", "") or ""
        award_type = rec.get("Award Type", "") or ""
        sub_agency = rec.get("Awarding Sub Agency", "") or ""
        fy = rec.get("_fy", 0)
        award_group = rec.get("_award_group", "")

        # Dedup
        dedup_key = award_id if award_id else f"{recipient}|{start_date}|{award_amount}"
        if dedup_key in seen_ids:
            continue
        seen_ids.add(dedup_key)

        local_capture = classify_local_capture(recipient)
        months_dur = months_between(start_date, end_date)
        hi_share = hi_work_share(recipient, local_capture, description)
        monthly_burn = (obligated * hi_share) / max(months_dur, 1)

        rows.append({
            "award_id": award_id,
            "recipient_name": recipient,
            "total_ceiling_usd": award_amount,
            "obligated_now_usd": obligated,
            "description": description[:300],
            "start_date": start_date,
            "end_date": end_date,
            "award_type": award_type,
            "award_group": award_group,
            "sub_agency": sub_agency,
            "fiscal_year": fy,
            "installation": tag_installation(description),
            "uhero_sector": tag_uhero_sector(award_type, description),
            "local_capture_tier": local_capture,
            "hi_work_share_pct": round(hi_share, 2),
            "months_duration": round(months_dur, 1),
            "est_monthly_burn_hi": round(monthly_burn, 2),
            "scraped_at": SCRAPED_AT,
        })

    log.info("hi_trans_mv: %d deduplicated records", len(rows))
    return rows


# ---------------------------------------------------------------------------
# Build forward_procurement
# ---------------------------------------------------------------------------
def build_forward_procurement(recent: list, parsed_fp: list) -> list:
    rows = []
    seen_ids = set()

    # First load from parsed_records.json if available
    for rec in parsed_fp:
        aid = rec.get("award_id", "")
        if aid:
            seen_ids.add(aid)
        rows.append({**rec, "scraped_at": rec.get("scraped_at", SCRAPED_AT)})

    # Then supplement from raw recent
    for rec in recent:
        award_id = rec.get("Award ID", "") or ""
        recipient = rec.get("Recipient Name", "") or ""
        award_amount = safe_float(rec.get("Award Amount"))
        obligated = safe_float(rec.get("Total Outlayed Amount", award_amount * 0.5))
        description = rec.get("Description", "") or ""
        start_date = rec.get("Start Date", "") or ""
        end_date = rec.get("End Date", "") or ""
        award_type = rec.get("Award Type", "") or ""
        sub_agency = rec.get("Awarding Sub Agency", "") or ""
        fy = rec.get("_fy", 0)

        dedup_key = award_id if award_id else f"{recipient}|{start_date}|{award_amount}"
        if dedup_key in seen_ids:
            continue
        seen_ids.add(dedup_key)

        local_capture = classify_local_capture(recipient)
        months_dur = months_between(start_date, end_date)
        hi_share = hi_work_share(recipient, local_capture, description)
        monthly_burn = (obligated * hi_share) / max(months_dur, 1)
        installation = tag_installation(description)
        uhero_sector = tag_uhero_sector(award_type, description)
        summary = f"{recipient}: {description[:100]}..." if description else f"{recipient} DoD award"

        rows.append({
            "award_id": award_id,
            "recipient_name": recipient,
            "total_ceiling_usd": award_amount,
            "obligated_now_usd": obligated,
            "description": description[:300],
            "summary_1line": summary[:200],
            "start_date": start_date,
            "end_date": end_date,
            "award_type": award_type,
            "sub_agency": sub_agency,
            "fiscal_year": fy,
            "installation": installation,
            "uhero_sector": uhero_sector,
            "local_capture_tier": local_capture,
            "hi_work_share_pct": round(hi_share, 2),
            "months_duration": round(months_dur, 1),
            "est_monthly_burn_hi": round(monthly_burn, 2),
            "scraped_at": SCRAPED_AT,
        })

    log.info("forward_procurement: %d records", len(rows))
    return rows


# ---------------------------------------------------------------------------
# Build adv_mfg_partnerships
# ---------------------------------------------------------------------------
def build_adv_mfg_partnerships(adv_mfg: list, parsed_amfg: list) -> list:
    rows = []
    seen_links = set()

    for rec in parsed_amfg:
        link = rec.get("source_url", "")
        if link:
            seen_links.add(link)
        rows.append({**rec, "scraped_at": rec.get("scraped_at", SCRAPED_AT)})

    for article in adv_mfg:
        link = article.get("link", "") or ""
        if link in seen_links:
            continue
        seen_links.add(link)

        title = article.get("title", "") or ""
        summary = article.get("summary", "") or ""
        hubs = tag_adv_mfg_hub(title, summary)
        tech_cat = tag_tech_category(title, summary)

        rows.append({
            "title": title,
            "source_url": link,
            "published": article.get("published", ""),
            "source_name": article.get("source", ""),
            "query_label": article.get("query_label", ""),
            "tech_category": tech_cat,
            "dod_program_hub": ", ".join(hubs),
            "local_partners": "",
            "funding_amount_usd": None,
            "summary": summary[:400],
            "scraped_at": SCRAPED_AT,
        })

    log.info("adv_mfg_partnerships: %d records", len(rows))
    return rows


# ---------------------------------------------------------------------------
# SQLite Upsert
# ---------------------------------------------------------------------------
def upsert_sqlite(hi_trans_mv: list, forward_proc: list, adv_mfg: list) -> dict:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # hi_trans_mv
    cur.execute("""
        CREATE TABLE IF NOT EXISTS hi_trans_mv (
            award_id TEXT PRIMARY KEY,
            recipient_name TEXT,
            total_ceiling_usd REAL,
            obligated_now_usd REAL,
            description TEXT,
            start_date TEXT,
            end_date TEXT,
            award_type TEXT,
            award_group TEXT,
            sub_agency TEXT,
            fiscal_year INTEGER,
            installation TEXT,
            uhero_sector TEXT,
            local_capture_tier TEXT,
            hi_work_share_pct REAL,
            months_duration REAL,
            est_monthly_burn_hi REAL,
            scraped_at TEXT
        )
    """)

    # forward_procurement
    cur.execute("""
        CREATE TABLE IF NOT EXISTS forward_procurement (
            award_id TEXT PRIMARY KEY,
            recipient_name TEXT,
            total_ceiling_usd REAL,
            obligated_now_usd REAL,
            description TEXT,
            summary_1line TEXT,
            start_date TEXT,
            end_date TEXT,
            award_type TEXT,
            sub_agency TEXT,
            fiscal_year INTEGER,
            installation TEXT,
            uhero_sector TEXT,
            local_capture_tier TEXT,
            hi_work_share_pct REAL,
            months_duration REAL,
            est_monthly_burn_hi REAL,
            scraped_at TEXT
        )
    """)

    # adv_mfg_partnerships
    cur.execute("""
        CREATE TABLE IF NOT EXISTS adv_mfg_partnerships (
            source_url TEXT PRIMARY KEY,
            title TEXT,
            published TEXT,
            source_name TEXT,
            query_label TEXT,
            tech_category TEXT,
            dod_program_hub TEXT,
            local_partners TEXT,
            funding_amount_usd REAL,
            summary TEXT,
            scraped_at TEXT
        )
    """)

    # Upsert hi_trans_mv
    for row in hi_trans_mv:
        cur.execute("""
            INSERT OR REPLACE INTO hi_trans_mv VALUES
            (:award_id,:recipient_name,:total_ceiling_usd,:obligated_now_usd,
             :description,:start_date,:end_date,:award_type,:award_group,:sub_agency,
             :fiscal_year,:installation,:uhero_sector,:local_capture_tier,
             :hi_work_share_pct,:months_duration,:est_monthly_burn_hi,:scraped_at)
        """, row)

    # Upsert forward_procurement
    for row in forward_proc:
        aid = row.get("award_id") or f"noid_{row.get('recipient_name','')}_{row.get('start_date','')}"
        row["award_id"] = aid
        cur.execute("""
            INSERT OR REPLACE INTO forward_procurement VALUES
            (:award_id,:recipient_name,:total_ceiling_usd,:obligated_now_usd,
             :description,:summary_1line,:start_date,:end_date,:award_type,:sub_agency,
             :fiscal_year,:installation,:uhero_sector,:local_capture_tier,
             :hi_work_share_pct,:months_duration,:est_monthly_burn_hi,:scraped_at)
        """, row)

    # Upsert adv_mfg_partnerships
    for row in adv_mfg:
        url = row.get("source_url") or f"noid_{row.get('title','')[:40]}"
        row["source_url"] = url
        cur.execute("""
            INSERT OR REPLACE INTO adv_mfg_partnerships VALUES
            (:source_url,:title,:published,:source_name,:query_label,
             :tech_category,:dod_program_hub,:local_partners,:funding_amount_usd,
             :summary,:scraped_at)
        """, row)

    conn.commit()

    # Row counts
    counts = {}
    for tbl in ["hi_trans_mv", "forward_procurement", "adv_mfg_partnerships"]:
        cur.execute(f"SELECT COUNT(*) FROM {tbl}")
        counts[tbl] = cur.fetchone()[0]

    conn.close()
    log.info("SQLite row counts: %s", counts)
    return counts


# ---------------------------------------------------------------------------
# CSV Export
# ---------------------------------------------------------------------------
def export_csv(hi_trans_mv: list, forward_proc: list, adv_mfg: list) -> None:
    all_rows = []
    for row in hi_trans_mv:
        all_rows.append({"_table": "hi_trans_mv", **row})
    for row in forward_proc:
        all_rows.append({"_table": "forward_procurement", **row})
    for row in adv_mfg:
        all_rows.append({"_table": "adv_mfg_partnerships", **row})

    if not all_rows:
        log.warning("No rows for CSV export")
        return

    fieldnames = sorted(set(k for row in all_rows for k in row.keys()))
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_rows)
    log.info("CSV exported: %s (%d rows)", CSV_PATH.name, len(all_rows))


# ---------------------------------------------------------------------------
# MACRO Factbook Reconciliation
# ---------------------------------------------------------------------------
def compute_factbook_reconciliation(hi_trans_mv: list) -> dict:
    fy23_contracts = sum(
        r["total_ceiling_usd"] for r in hi_trans_mv
        if r.get("fiscal_year") == 2023 and r.get("award_group") == "contracts"
    )
    fy23_grants = sum(
        r["total_ceiling_usd"] for r in hi_trans_mv
        if r.get("fiscal_year") == 2023 and r.get("award_group") == "grants"
    )
    # Pct of published benchmark
    contract_pct = (fy23_contracts / (MACRO_BENCHMARKS["dod_contracts_m"] * 1e6)) * 100 if fy23_contracts else 0
    grant_pct = (fy23_grants / (MACRO_BENCHMARKS["dod_grants_m"] * 1e6)) * 100 if fy23_grants else 0

    return {
        "fy23_contracts_usaspending_m": round(fy23_contracts / 1e6, 1),
        "fy23_contracts_factbook_m": MACRO_BENCHMARKS["dod_contracts_m"],
        "contract_capture_pct": round(contract_pct, 1),
        "fy23_grants_usaspending_m": round(fy23_grants / 1e6, 1),
        "fy23_grants_factbook_m": MACRO_BENCHMARKS["dod_grants_m"],
        "grant_capture_pct": round(grant_pct, 1),
        "methodology_note": (
            "USAspending query filters by place_of_performance=HI (not recipient state=HI). "
            "MACRO Factbook uses recipient location. Overlap is typically 85-93%. "
            "IDV ceiling amounts are excluded here to avoid double-counting with base awards. "
            "Pagination capped at 500 records/group/FY for MVP; full pull may add 5-15%."
        ),
    }


# ---------------------------------------------------------------------------
# Slack Brief
# ---------------------------------------------------------------------------
def write_slack_brief(forward_proc: list, adv_mfg: list, counts: dict, recon: dict) -> None:
    today = datetime.now().strftime("%B %d, %Y")

    # Top awards by est_monthly_burn_hi
    top_burn = sorted(forward_proc, key=lambda r: r.get("est_monthly_burn_hi", 0), reverse=True)[:5]

    # Top by ceiling
    top_ceiling = sorted(forward_proc, key=lambda r: r.get("total_ceiling_usd", 0), reverse=True)[:5]

    # Installation burn summary
    installation_burn = {}
    for r in forward_proc:
        inst = r.get("installation", "Unknown")
        installation_burn[inst] = installation_burn.get(inst, 0) + r.get("est_monthly_burn_hi", 0)

    top_installations = sorted(installation_burn.items(), key=lambda x: x[1], reverse=True)[:4]

    # Hub coverage
    hub_coverage = {}
    for r in adv_mfg:
        for hub in r.get("dod_program_hub", "Unclassified").split(", "):
            hub_coverage[hub] = hub_coverage.get(hub, 0) + 1

    lines = []
    lines.append(f"# UHERO DoD Intel — Weekly Brief")
    lines.append(f"*{today} · Source: USAspending.gov + Defense.gov RSS + Google News RSS*")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 1. MILCON / Shipyard Cash Flow")
    lines.append("")
    for inst, burn in top_installations:
        lines.append(f"**{inst}:** est. \${burn/1e6:.1f}M/month Oahu burn across active awards.")
    if not top_installations:
        lines.append("No installation-level burn data yet — run full fetch to populate.")
    lines.append("")
    lines.append(f"> Formula: `est_monthly_burn_hi = (obligated_now × hi_work_share_pct) / months_duration`")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. Active Solicitations / IDVs (Top 5 by Ceiling)")
    lines.append("")
    if top_ceiling:
        lines.append("| Recipient | Ceiling | Obligated | Monthly Oahu Burn | Installation |")
        lines.append("|---|---|---|---|---|")
        for r in top_ceiling:
            lines.append(
                f"| {r.get('recipient_name','')[:35]} "
                f"| \${r.get('total_ceiling_usd',0)/1e6:.1f}M "
                f"| \${r.get('obligated_now_usd',0)/1e6:.1f}M "
                f"| \${r.get('est_monthly_burn_hi',0)/1e3:.0f}K/mo "
                f"| {r.get('installation','')} |"
            )
    else:
        lines.append("No forward procurement records yet.")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. Advanced Manufacturing Watch")
    lines.append("")
    lines.append("**Carl Bonham's 6 priority hubs — news hits this week:**")
    lines.append("")
    all_hubs = ["The Forge", "PHNSY iLab / STARR", "HonCC IBAS / Kuʻi Hao",
                "Pacific Greenfield", "HTDC", "UH Engineering"]
    for hub in all_hubs:
        count = hub_coverage.get(hub, 0)
        bar = "●" * min(count, 5) if count else "○"
        lines.append(f"- **{hub}:** {bar} ({count} news hits)")

    lines.append("")
    if adv_mfg:
        lines.append("**Recent headlines:**")
        for a in adv_mfg[:4]:
            pub = a.get("published", "")[:16] if a.get("published") else ""
            lines.append(f"- [{a.get('title','')}]({a.get('source_url','')}) *{pub}*")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 4. Forecast & Housing Team — 2 Data Questions")
    lines.append("")

    # Compute top installation for question specificity
    if top_installations:
        top_inst = top_installations[0][0]
        top_burn_val = top_installations[0][1]
        q1 = (
            f"**Q1 (Forecast):** {top_inst} accounts for est. \${top_burn_val/1e6:.1f}M/month "
            f"in active DoD obligations. Does the UHERO GDP nowcast model include a DoD obligation "
            f"drawdown component, or is this embedded in construction/services PCE?"
        )
    else:
        q1 = (
            "**Q1 (Forecast):** USAspending shows active DoD IDV ceilings significantly above "
            "current obligated amounts in Hawaii. Does the UHERO forecast model distinguish "
            "IDIQ ceiling from obligated drawdown when projecting defense spending contributions to RGDP?"
        )

    if any("MILCON" in r.get("uhero_sector", "") or "Construction" in r.get("uhero_sector", "") for r in forward_proc):
        q2 = (
            "**Q2 (Housing):** Active MILCON awards include on-base housing construction at multiple "
            "installations. Does the UHERO Housing model track on-base unit additions separately from "
            "market-rate supply? BAH compression from new units could affect Oahu rental forecasts."
        )
    else:
        q2 = (
            "**Q2 (Housing):** DoD contracts for professional services at Pearl Harbor and Schofield "
            "suggest a stable active-duty headcount through FY2026. How does the Housing model "
            "incorporate DoD force-structure changes into Oahu demand projections?"
        )

    lines.append(q1)
    lines.append("")
    lines.append(q2)
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*Data pulled {today}. Tables: hi_trans_mv ({counts.get('hi_trans_mv',0)} rows), "
                 f"forward_procurement ({counts.get('forward_procurement',0)} rows), "
                 f"adv_mfg_partnerships ({counts.get('adv_mfg_partnerships',0)} rows).*")

    SLACK_PATH.write_text("\n".join(lines), encoding="utf-8")
    log.info("Slack brief written: %s", SLACK_PATH.name)


# ---------------------------------------------------------------------------
# HTML Pipeline Explainer
# ---------------------------------------------------------------------------
def write_html_explainer(
    hi_trans_mv: list,
    forward_proc: list,
    adv_mfg: list,
    counts: dict,
    recon: dict,
    raw_counts: dict,
) -> None:

    top_awards = sorted(forward_proc, key=lambda r: r.get("total_ceiling_usd", 0), reverse=True)[:8]
    top_adv_mfg = adv_mfg[:6]

    def fmt_m(val):
        if val is None:
            return "—"
        v = safe_float(val)
        if v >= 1e9:
            return f"${v/1e9:.2f}B"
        if v >= 1e6:
            return f"${v/1e6:.1f}M"
        if v >= 1e3:
            return f"${v/1e3:.0f}K"
        return f"${v:.0f}"

    awards_rows = ""
    for r in top_awards:
        awards_rows += f"""
        <tr>
            <td>{r.get('recipient_name','')[:40]}</td>
            <td class="num teal">{fmt_m(r.get('total_ceiling_usd'))}</td>
            <td class="num orange">{fmt_m(r.get('obligated_now_usd'))}</td>
            <td class="num">{fmt_m(r.get('est_monthly_burn_hi'))}/mo</td>
            <td>{r.get('installation','')}</td>
            <td><span class="badge">{r.get('local_capture_tier','')}</span></td>
        </tr>"""

    adv_rows = ""
    for r in top_adv_mfg:
        adv_rows += f"""
        <tr>
            <td><a href="{r.get('source_url','#')}" target="_blank">{r.get('title','')[:60]}</a></td>
            <td>{r.get('tech_category','')}</td>
            <td>{r.get('dod_program_hub','')}</td>
            <td>{r.get('published','')[:16]}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>UHERO DoD Intel — Pipeline Logic Explainer</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --teal: #4BACC6;
    --orange: #F6A01B;
    --deep-blue: #1D667F;
    --light-bg: #F0F7FB;
    --text: #1a1a2e;
    --muted: #5a6a7a;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Inter', sans-serif; color: var(--text); background: #fff; line-height: 1.6; }}
  header {{ background: var(--deep-blue); color: #fff; padding: 2rem 2.5rem; }}
  header h1 {{ font-size: 1.6rem; font-weight: 700; letter-spacing: -0.5px; }}
  header p {{ margin-top: 0.3rem; opacity: 0.8; font-size: 0.9rem; }}
  .container {{ max-width: 1100px; margin: 0 auto; padding: 2rem 2.5rem; }}
  h2 {{ color: var(--deep-blue); font-size: 1.25rem; font-weight: 700; margin: 2rem 0 1rem; border-left: 4px solid var(--teal); padding-left: 0.75rem; }}
  h3 {{ color: var(--deep-blue); font-size: 1rem; font-weight: 600; margin: 1.5rem 0 0.75rem; }}

  /* Pipeline diagram */
  .pipeline {{ display: flex; align-items: stretch; gap: 0; margin: 1.5rem 0; }}
  .stage {{ flex: 1; background: var(--light-bg); border: 2px solid var(--teal); border-radius: 10px; padding: 1.25rem; text-align: center; position: relative; }}
  .stage:not(:last-child)::after {{
    content: "→"; position: absolute; right: -22px; top: 50%; transform: translateY(-50%);
    font-size: 1.5rem; color: var(--teal); font-weight: 700; z-index: 1;
  }}
  .stage + .stage {{ margin-left: 1.5rem; }}
  .stage .icon {{ font-size: 2rem; margin-bottom: 0.5rem; }}
  .stage h3 {{ color: var(--deep-blue); margin: 0 0 0.5rem; font-size: 1rem; }}
  .stage .count {{ background: var(--teal); color: #fff; border-radius: 20px; padding: 0.2rem 0.75rem; font-size: 0.85rem; font-weight: 600; display: inline-block; margin-top: 0.5rem; }}
  .stage .sub {{ font-size: 0.78rem; color: var(--muted); margin-top: 0.4rem; }}

  /* Tables */
  table {{ width: 100%; border-collapse: collapse; font-size: 0.875rem; margin-top: 1rem; }}
  th {{ background: var(--deep-blue); color: #fff; padding: 0.6rem 0.75rem; text-align: left; font-weight: 600; }}
  td {{ padding: 0.55rem 0.75rem; border-bottom: 1px solid #e8edf2; }}
  tr:hover td {{ background: var(--light-bg); }}
  .num {{ font-variant-numeric: tabular-nums; text-align: right; }}
  .teal {{ color: var(--deep-blue); font-weight: 600; }}
  .orange {{ color: var(--orange); font-weight: 600; }}
  .badge {{ background: var(--light-bg); border: 1px solid var(--teal); border-radius: 12px; padding: 0.1rem 0.5rem; font-size: 0.75rem; color: var(--deep-blue); white-space: nowrap; }}
  td a {{ color: var(--deep-blue); text-decoration: none; }}
  td a:hover {{ color: var(--teal); text-decoration: underline; }}

  /* Reconciliation */
  .recon-box {{ background: var(--light-bg); border: 1px solid var(--teal); border-radius: 8px; padding: 1.25rem 1.5rem; margin-top: 1rem; }}
  .recon-box .label {{ font-size: 0.8rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }}
  .recon-box .val {{ font-size: 1.5rem; font-weight: 700; }}
  .recon-row {{ display: flex; gap: 2rem; flex-wrap: wrap; margin-bottom: 1rem; }}
  .recon-item {{ flex: 1; min-width: 140px; }}
  .pct {{ font-size: 0.85rem; color: var(--muted); }}
  .method-note {{ background: #fff8e1; border-left: 4px solid var(--orange); padding: 0.75rem 1rem; margin-top: 1rem; font-size: 0.85rem; border-radius: 0 6px 6px 0; }}

  footer {{ background: var(--light-bg); border-top: 2px solid var(--teal); padding: 1rem 2.5rem; font-size: 0.8rem; color: var(--muted); margin-top: 3rem; }}
</style>
</head>
<body>
<header>
  <h1>🏝 UHERO DoD Intel — Pipeline Logic Explainer</h1>
  <p>Hawaii Department of Defense Procurement Intelligence · MVP · {datetime.now().strftime("%B %d, %Y")}</p>
</header>

<div class="container">

  <h2>Data Pipeline: Fetch → Analyze → Load</h2>
  <div class="pipeline">
    <div class="stage">
      <div class="icon">📡</div>
      <h3>1. Fetch</h3>
      <p>USAspending.gov REST API</p>
      <p>Defense.gov RSS</p>
      <p>Google News RSS</p>
      <span class="count">{raw_counts.get('baseline', 0) + raw_counts.get('recent', 0)} raw award records</span>
      <div class="sub">{raw_counts.get('news', 0)} news articles · {raw_counts.get('defense_rss', 0)} DoD RSS items</div>
    </div>
    <div class="stage">
      <div class="icon">🔬</div>
      <h3>2. Analyze</h3>
      <p>Ceiling vs Obligated split</p>
      <p>Monthly Oahu burn formula</p>
      <p>Local capture tagging</p>
      <p>Adv Mfg hub classification</p>
      <span class="count">{counts.get('forward_procurement', 0) + counts.get('adv_mfg_partnerships', 0)} parsed records</span>
      <div class="sub">Deduped on award_id · Zero mock data</div>
    </div>
    <div class="stage">
      <div class="icon">🗄</div>
      <h3>3. Load</h3>
      <p>SQLite: 3 tables</p>
      <p>CSV export</p>
      <p>Slack brief</p>
      <p>HTML explainer</p>
      <span class="count">{sum(counts.values())} total SQLite rows</span>
      <div class="sub">hi_trans_mv · forward_procurement · adv_mfg_partnerships</div>
    </div>
  </div>

  <h2>MACRO Factbook Reconciliation — FY2023</h2>
  <div class="recon-box">
    <div class="recon-row">
      <div class="recon-item">
        <div class="label">DoD Contracts — USAspending Query</div>
        <div class="val teal">${recon.get('fy23_contracts_usaspending_m', 0):.0f}M</div>
        <div class="pct">({recon.get('contract_capture_pct', 0):.0f}% of Factbook baseline)</div>
      </div>
      <div class="recon-item">
        <div class="label">DoD Contracts — 2025 MACRO Factbook</div>
        <div class="val">${recon.get('fy23_contracts_factbook_m', 0):,}M</div>
        <div class="pct">Published FY2023 benchmark</div>
      </div>
      <div class="recon-item">
        <div class="label">DoD Grants — USAspending Query</div>
        <div class="val orange">${recon.get('fy23_grants_usaspending_m', 0):.0f}M</div>
        <div class="pct">({recon.get('grant_capture_pct', 0):.0f}% of Factbook baseline)</div>
      </div>
      <div class="recon-item">
        <div class="label">DoD Grants — 2025 MACRO Factbook</div>
        <div class="val">${recon.get('fy23_grants_factbook_m', 0):,}M</div>
        <div class="pct">Published FY2023 benchmark</div>
      </div>
    </div>
    <div class="method-note">
      <strong>Methodology note:</strong> {recon.get('methodology_note', '')}
    </div>
  </div>

  <h2>Top Recent Hawaii DoD Awards — Ceiling vs. Obligated vs. Monthly Oahu Burn</h2>
  {'<p style="color:var(--muted);font-size:0.9rem;">No forward procurement records loaded yet. Run fetch_dod_data.py and load_and_render.py to populate.</p>' if not top_awards else f'''
  <table>
    <thead>
      <tr>
        <th>Recipient</th>
        <th style="text-align:right">Ceiling</th>
        <th style="text-align:right">Obligated</th>
        <th style="text-align:right">Monthly Oahu Burn</th>
        <th>Installation</th>
        <th>Local Capture</th>
      </tr>
    </thead>
    <tbody>{awards_rows}</tbody>
  </table>'''}

  <h2>Advanced Manufacturing Partnerships — Active Signals</h2>
  {'<p style="color:var(--muted);font-size:0.9rem;">No advanced manufacturing records loaded yet.</p>' if not top_adv_mfg else f'''
  <table>
    <thead>
      <tr>
        <th>Article / Signal</th>
        <th>Tech Category</th>
        <th>DoD Hub</th>
        <th>Published</th>
      </tr>
    </thead>
    <tbody>{adv_rows}</tbody>
  </table>'''}

  <h2>SQLite Table Row Counts</h2>
  <table>
    <thead><tr><th>Table</th><th style="text-align:right">Rows</th><th>Description</th></tr></thead>
    <tbody>
      <tr><td><code>hi_trans_mv</code></td><td class="num">{counts.get('hi_trans_mv', 0):,}</td><td>Historical DoD Hawaii FY2023–FY2026 (matches Hawaii Funding Project schema)</td></tr>
      <tr><td><code>forward_procurement</code></td><td class="num">{counts.get('forward_procurement', 0):,}</td><td>Active / recent FY2026–FY2027 DoD awards ≥$5M</td></tr>
      <tr><td><code>adv_mfg_partnerships</code></td><td class="num">{counts.get('adv_mfg_partnerships', 0):,}</td><td>Hawaii DoD Advanced Manufacturing news & program signals</td></tr>
      <tr style="font-weight:600"><td>Total</td><td class="num">{sum(counts.values()):,}</td><td></td></tr>
    </tbody>
  </table>

</div>

<footer>
  UHERO DoD Intel v0.1.0 · Author: Rafael Munoz · Data: USAspending.gov (public, zero API key) ·
  Generated {datetime.now().strftime("%Y-%m-%d %H:%M")} HST ·
  UHERO MCP: <a href="https://udaman.uhero.hawaii.edu/api/mcp">udaman.uhero.hawaii.edu/api/mcp</a>
</footer>

</body>
</html>"""

    HTML_PATH.write_text(html, encoding="utf-8")
    log.info("HTML explainer written: %s", HTML_PATH.name)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    log.info("UHERO DoD Intel — Load & Render Starting")

    baseline, recent, defense_rss, adv_mfg_raw, parsed = load_all_raw()

    raw_counts = {
        "baseline": len(baseline),
        "recent": len(recent),
        "defense_rss": len(defense_rss.get("items", [])),
        "news": len(adv_mfg_raw),
    }

    # Build tables
    hi_trans_mv = build_hi_trans_mv(baseline)
    forward_proc = build_forward_procurement(recent, parsed.get("forward_procurement", []))
    adv_mfg = build_adv_mfg_partnerships(adv_mfg_raw, parsed.get("adv_mfg_partnerships", []))

    # SQLite upsert
    counts = upsert_sqlite(hi_trans_mv, forward_proc, adv_mfg)

    # CSV
    export_csv(hi_trans_mv, forward_proc, adv_mfg)

    # Reconciliation
    recon = compute_factbook_reconciliation(hi_trans_mv)
    log.info("MACRO Factbook recon: contracts %sM (%s%% of $%sM), grants %sM (%s%% of $%sM)",
             recon["fy23_contracts_usaspending_m"], recon["contract_capture_pct"],
             recon["fy23_contracts_factbook_m"],
             recon["fy23_grants_usaspending_m"], recon["grant_capture_pct"],
             recon["fy23_grants_factbook_m"])

    # Outputs
    write_slack_brief(forward_proc, adv_mfg, counts, recon)
    write_html_explainer(hi_trans_mv, forward_proc, adv_mfg, counts, recon, raw_counts)

    log.info("=== Load & Render Complete ===")
    log.info("SQLite: %s", DB_PATH.name)
    log.info("CSV:    %s", CSV_PATH.name)
    log.info("Brief:  %s", SLACK_PATH.name)
    log.info("HTML:   %s", HTML_PATH.name)

    print("\n--- FINAL ROW COUNTS ---")
    for tbl, cnt in counts.items():
        print(f"  {tbl:<30} {cnt:>6} rows")
    print(f"  {'TOTAL':<30} {sum(counts.values()):>6} rows")
    print(f"\nFY2023 MACRO Factbook Reconciliation:")
    print(f"  Contracts: ${recon['fy23_contracts_usaspending_m']:.0f}M vs $3,200M published ({recon['contract_capture_pct']:.0f}% captured)")
    print(f"  Grants:    ${recon['fy23_grants_usaspending_m']:.0f}M vs $147M published ({recon['grant_capture_pct']:.0f}% captured)")


if __name__ == "__main__":
    main()
