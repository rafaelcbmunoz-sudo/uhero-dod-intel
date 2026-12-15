#!/usr/bin/env python3
"""
Generate the concise weekly Slack brief (outputs/weekly_slack_brief.md) and
the detailed weekly data findings report (outputs/weekly_findings/YYYY-MM-DD_findings.md).

Static methodology, caveats, and benchmarks live in METHODOLOGY.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from scripts.common import (
        atomic_write_csv,
        atomic_write_text,
        award_dedup_key,
        is_pacific_aor_non_hi,
        load_csv_rows,
        load_env_var,
        sanitize_slack_text,
    )
    from scripts.fetch_sam_opportunities import dedup_sam_notices, is_major_signal
    from scripts.fetch_usaspending import LOOKBACK_DAYS as PRIME_LOOKBACK_DAYS
except ImportError:
    from common import (
        atomic_write_csv,
        atomic_write_text,
        award_dedup_key,
        is_pacific_aor_non_hi,
        load_csv_rows,
        load_env_var,
        sanitize_slack_text,
    )
    from fetch_sam_opportunities import dedup_sam_notices, is_major_signal
    try:
        from fetch_usaspending import LOOKBACK_DAYS as PRIME_LOOKBACK_DAYS
    except ImportError:
        PRIME_LOOKBACK_DAYS = 1095

DEFAULT_GITHUB_REPO_URL = "https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel"
MAX_SLACK_BULLETS = 5
SUBAWARD_LOOKBACK_DAYS = 180
STALE_CSV_HOURS = 24
HST_TZ = ZoneInfo("Pacific/Honolulu")
INPUT_CSVS = (
    "hawaii_dod_awards.csv",
    "hawaii_dod_subawards.csv",
    "hawaii_sam_opps.csv",
    "hawaii_dod_monthly_series.csv",
)

HIGH_SIGNAL_KEYWORDS = (
    "macc", "milcon", "dry dock", "drydock", "waterfront", "munitions",
    "water", "construction", "construct", "dredg", "ota", "other transaction",
    "shipyard", "wharf", "pier", "egress", "design-build", "taxiway",
)
ROUTINE_QUOTE_KEYWORDS = (
    "flow meter", "rfid", "thermal", "fast clad", "insulation",
    "insert nph", "dining", "software support",
)
ROUTINE_MILCON_KEYWORDS = (
    "water project", "various water", "paving", "taxiway", "egress",
    "munitions", "dining", "building", "roof", "hvac", "dredg",
    "design-build", "mca ", "milcon",
)
WORKFORCE_TECH_KEYWORDS = (
    "workforce", "chamber of commerce", "honcc", "ku'i hao", "labor support",
)
STRICT_ADV_MFG_KEYWORDS = (
    "additive", "3d print", "robotic", "autonomous", "uncrewed", "unmanned",
    "sbir", "sttr", "the forge", "ilab", "starr", "ibas", "icam",
    "pacific greenfield", "advanced manufacturing", "prototyp", "r&d",
    "experimentation", "iteams",
)


def _get_csv_urls(repo_root: Path) -> tuple[str, str, str, str, str]:
    repo_url = load_env_var(repo_root, "GITHUB_REPO_URL", DEFAULT_GITHUB_REPO_URL).rstrip("/")
    base = f"{repo_url}/blob/main/data"
    return (
        f"{base}/hawaii_dod_awards.csv",
        f"{base}/hawaii_dod_subawards.csv",
        f"{base}/hawaii_sam_opps.csv",
        f"{base}/hawaii_dod_monthly_series.csv",
        f"{base}/hawaii_adv_mfg_signals.csv",
    )


def _get_doc_urls(repo_root: Path, today_str: str) -> tuple[str, str]:
    repo_url = load_env_var(repo_root, "GITHUB_REPO_URL", DEFAULT_GITHUB_REPO_URL).rstrip("/")
    return (
        f"{repo_url}/blob/main/METHODOLOGY.md",
        f"{repo_url}/blob/main/outputs/weekly_findings/{today_str}_findings.md",
    )


def _get_data_dir_url(repo_root: Path) -> str:
    repo_url = load_env_var(repo_root, "GITHUB_REPO_URL", DEFAULT_GITHUB_REPO_URL).rstrip("/")
    return f"{repo_url}/tree/main/data"


def _load_manual_awards(repo_root: Path) -> list[dict]:
    """Load optional verified past-7-day awards from data/manual_awards.json."""
    manual_path = repo_root / "data" / "manual_awards.json"
    if not manual_path.exists():
        return []
    try:
        data = json.loads(manual_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _load_latest_mature_ttm(repo_root: Path) -> dict:
    """Read latest mature (non-lag-window) TTM row and FY23/FY24 totals from monthly series CSV."""
    rows = load_csv_rows(repo_root / "data" / "hawaii_dod_monthly_series.csv")
    mature = [
        r for r in rows
        if str(r.get("is_lag_window", "")).lower() == "false"
        and r.get("ttm_net_obligations_usd")
    ]
    latest = mature[-1] if mature else (rows[-1] if rows else {})
    fy23_total = sum(float(r.get("net_obligations_usd") or 0) for r in rows if str(r.get("fiscal_year")) == "2023")
    fy24_total = sum(float(r.get("net_obligations_usd") or 0) for r in rows if str(r.get("fiscal_year")) == "2024")
    return {
        "month": latest.get("month", ""),
        "ttm_net_usd": float(latest.get("ttm_net_obligations_usd") or 0),
        "ttm_yoy_pct": float(latest.get("ttm_yoy_pct") or 0),
        "ttm_local_share_pct": float(latest.get("ttm_local_prime_share_pct") or 0),
        "fy23_usd": fy23_total,
        "fy24_usd": fy24_total,
    }


def _load_state(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _fmt_usd(val: float | str) -> str:
    """Format >= $1B as $X.XXB and < $1B as $X.XM."""
    try:
        v = float(val)
        if abs(v) >= 1_000_000_000:
            return f"${v / 1e9:.2f}B"
        return f"${v / 1e6:.1f}M"
    except (ValueError, TypeError):
        return ""


def _fmt_signed_usd(delta: float) -> str:
    sign = "+" if delta >= 0 else "-"
    v = abs(delta)
    if v >= 1_000_000_000:
        return f"{sign}${v / 1e9:.2f}B"
    return f"{sign}${v / 1e6:.1f}M"


def _fmt_burn(val: float | str) -> str:
    try:
        v = float(val)
        return f"${v / 1e6:.2f}M/mo"
    except (ValueError, TypeError):
        return ""


def _short_ym(date_str: str) -> str:
    if len(date_str) >= 7:
        return f"{date_str[5:7]}/{date_str[:4]}"
    return date_str


def _truncate_clean(text: str, max_len: int = 85) -> str:
    """Truncate cleanly at word boundary with ellipsis; strip trailing whitespace."""
    clean = " ".join((text or "").split()).strip()
    if len(clean) <= max_len:
        return clean
    cut = clean[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…"


def _clean_company(name: str) -> str:
    raw = " ".join((name or "").split()).strip()
    if re.fullmatch(r"nan,?\s+(?:inc|incorporated)\.?", raw, flags=re.IGNORECASE):
        return "Nan, Inc."
    cleaned = (name or "").title()
    cleaned = re.sub(
        r",?\s+(?:incorporated|inc|l\.l\.c\.|llc|corporation|corp|ltd|llp)\.?$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    for old, new in (
        ("Caci, - Federal", "CACI Federal"),
        ("Caci - Federal", "CACI Federal"),
        ("Mi Technical", "MI Technical"),
        ("Hii ", "HII "),
        ("Aecom ", "AECOM "),
        ("Hdr ", "HDR "),
        ("Mk Engineers", "MK Engineers"),
        ("Yk Drilling", "YK Drilling"),
        ("The Chamber Of Commerce Of Hawaii", "Chamber of Commerce HI"),
    ):
        cleaned = cleaned.replace(old, new)
    return " ".join(cleaned.split()).strip(" ,")


def _tech_flag(*texts: str, naics: str = "", include_milcon: bool = True) -> str:
    """Tag true Adv Mfg/Tech or Workforce innovation items; label routine civil/MILCON cleanly."""
    blob = " ".join(texts).lower()

    if any(re.search(rf"\b{re.escape(k)}", blob) for k in STRICT_ADV_MFG_KEYWORDS):
        return " ⚙️ [Adv Mfg / Tech]"

    is_routine_milcon = (
        naics.startswith("23")
        or any(k in blob for k in ROUTINE_MILCON_KEYWORDS)
    )
    if is_routine_milcon:
        return " [MILCON]" if include_milcon else ""

    if re.search(r"\bother transaction\b|\bota\b", blob):
        return " ⚙️ [Adv Mfg / Tech]"

    if any(re.search(rf"\b{re.escape(k)}", blob) for k in WORKFORCE_TECH_KEYWORDS):
        return " ⚙️ [Workforce / Tech]"

    return ""


def _sam_signal_score(row: dict) -> tuple[int, str]:
    """Rank MILCON / Construction / OTA / major RFPs high."""
    title = (row.get("title") or "").lower()
    sol = (row.get("solicitation_number") or "").upper()
    naics = (row.get("naics_code") or "").strip()
    ntype = (row.get("notice_type") or "").lower()
    amt = row.get("award_amount") or ""

    score = 0
    if amt:
        try:
            if float(amt) >= 1_000_000:
                score += 100
        except ValueError:
            pass
    if any(k in title for k in HIGH_SIGNAL_KEYWORDS):
        score += 50
    if naics.startswith("23") or naics == "541330":
        score += 35
    if "award" in ntype or "presolicitation" in ntype:
        score += 20
    if "-R-" in sol or "RA" in sol:
        score += 15

    if "-Q-" in sol or re.search(r"27Q\d", sol):
        score -= 60
    if any(k in title for k in ROUTINE_QUOTE_KEYWORDS):
        score -= 40

    return (score, row.get("posted_date") or "")


def _manual_award_key(item: dict) -> str:
    """Return a stable dedup key for a manual OSINT award entry."""
    aid = str(item.get("award_id") or "").strip()
    if aid:
        return aid
    rec = str(item.get("recipient") or "").strip()
    amt = str(item.get("amount_usd") or "").strip()
    return f"{rec}::{amt}" if rec else ""


def _is_non_hi_aor(row: dict) -> bool:
    """Return True if a row is flagged as off-island Pacific AOR / non-HI work."""
    return str(row.get("is_pacific_aor_non_hi", "")).strip().lower() == "true"


def _is_open_sam_notice(row: dict, today_str: str) -> bool:
    """Return True if a SAM notice is an open pre-award HI notice (not Award/Cancelled/off-island, deadline >= today or blank)."""
    ntype = str(row.get("notice_type") or "").strip().lower()
    if "award" in ntype or "cancel" in ntype:
        return False
    geo_blob = " ".join(
        str(row.get(k) or "") for k in ("title", "solicitation_number", "pop_state", "pop_city")
    )
    if is_pacific_aor_non_hi(geo_blob):
        return False
    deadline = str(row.get("response_deadline") or "").strip()[:10]
    if not deadline:
        return True
    try:
        datetime.strptime(deadline, "%Y-%m-%d")
    except ValueError:
        return True
    return deadline >= today_str


def _is_recent_subaward(row: dict, cutoff_str: str) -> bool:
    """Return True if sub_award_date is within the trailing 180-day window (>= cutoff_str)."""
    dt = str(row.get("sub_award_date") or "").strip()[:10]
    if len(dt) != 10:
        return False
    try:
        datetime.strptime(dt, "%Y-%m-%d")
    except ValueError:
        return False
    return dt >= cutoff_str


def _warn_stale_csvs(repo_root: Path, max_age_hours: float = STALE_CSV_HOURS) -> list[str]:
    """Log a stderr warning if any existing input CSV is older than max_age_hours."""
    now_ts = time.time()
    stale: list[str] = []
    for name in INPUT_CSVS:
        p = repo_root / "data" / name
        if not p.exists():
            continue
        age_hours = (now_ts - p.stat().st_mtime) / 3600.0
        if age_hours > max_age_hours:
            stale.append(name)
            print(
                f"Warning: {name} is {age_hours:.1f}h old (> {max_age_hours:.0f}h); run fetchers to refresh.",
                file=sys.stderr,
            )
    return stale


def _adv_mfg_key(row: dict) -> str:
    """Return stable deduplication key for a qualitative advanced manufacturing signal."""
    return (row.get("signal_id") or "").strip() or (row.get("canonical_url") or "").strip()


def _load_adv_mfg_signals(repo_root: Path) -> list[dict]:
    """Load and deduplicate qualitative Adv Mfg & Shipyard signals sorted newest first."""
    rows = load_csv_rows(repo_root / "data" / "hawaii_adv_mfg_signals.csv")
    deduped: dict[str, dict] = {}
    for r in rows:
        key = _adv_mfg_key(r)
        if not key or not (r.get("title") or "").strip():
            continue
        deduped[key] = r
    return sorted(
        deduped.values(),
        key=lambda r: (str(r.get("published_date") or "").strip(), _adv_mfg_key(r)),
        reverse=True,
    )


def _format_adv_mfg_bullet(row: dict, csv_fallback_url: str, *, is_new: bool = False) -> str:
    """Render one concise Section 4 bullet for Markdown and Slack Block Kit."""
    prefix = "🆕 " if is_new else ""
    title = sanitize_slack_text(_truncate_clean(row.get("title") or "", 78))
    domain = sanitize_slack_text((row.get("tech_domain") or "").strip())
    domain_part = f" [{domain}]" if domain else ""
    dt = (row.get("published_date") or "").strip()
    dt_part = f" ({_short_ym(dt)})" if dt else ""
    partners = sanitize_slack_text((row.get("partners") or "").strip())
    partners_part = f" — _{partners}_" if partners else ""
    summary = sanitize_slack_text(_truncate_clean(row.get("summary") or "", 115))
    summary_part = f": {summary}" if (partners_part and summary) else (f" — {summary}" if summary else "")
    opt_val = sanitize_slack_text((row.get("dollar_value_optional") or "").strip())
    val_part = f" ({opt_val})" if opt_val else ""
    url = (row.get("canonical_url") or "").strip()
    src = sanitize_slack_text((row.get("source_org") or "Source").strip())
    link_part = f" · [{src}]({url})" if url else ""
    return f"* {prefix}⚙️ **{title}**{domain_part}{dt_part}{partners_part}{summary_part}{val_part}{link_part}"


def build_state_snapshot(
    issue_num: int,
    today_str: str,
    awards: list[dict],
    subawards: list[dict],
    sam_opps: list[dict],
    ttm_info: dict,
    manual_award_ids: list[str] | None = None,
    lookback_days: int = PRIME_LOOKBACK_DAYS,
    adv_mfg_signals: list[dict] | None = None,
) -> dict:
    active_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract"
        and r.get("status") == "Active"
        and not _is_non_hi_aor(r)
    ]
    active_backlog = round(sum(float(r.get("award_amount") or 0) for r in active_contracts), 2)
    awards_state: dict[str, dict] = {}
    for r in awards:
        key = award_dedup_key(r)
        if key:
            awards_state[key] = {
                "status": r.get("status", ""),
                "award_amount": float(r.get("award_amount") or 0),
                "end_date": r.get("end_date", ""),
            }
    return {
        "issue_number": issue_num,
        "last_run_date": today_str,
        "lookback_days": lookback_days,
        "ttm_mature_end_month": ttm_info.get("month", ""),
        "ttm_net_obligations_usd": round(ttm_info.get("ttm_net_usd", 0.0), 2),
        "ttm_local_prime_share_pct": round(ttm_info.get("ttm_local_share_pct", 0.0), 2),
        "active_contracts": len(active_contracts),
        "active_backlog_usd": active_backlog,
        "active_obligated_usd": active_backlog,
        "subawards_total_usd": round(sum(float(r.get("sub_award_amount") or 0) for r in subawards), 2),
        "sam_opps_count": len(sam_opps),
        "awards": awards_state,
        "subaward_keys": [r["subaward_key"] for r in subawards if r.get("subaward_key")],
        "sam_ids": [r["notice_id"] for r in sam_opps if r.get("notice_id")],
        "manual_award_ids": sorted(set(manual_award_ids or [])),
        "adv_mfg_signal_ids": [k for r in (adv_mfg_signals or []) if (k := _adv_mfg_key(r))],
    }


SNAPSHOT_COLUMNS = [
    "issue_num",
    "run_date",
    "ttm_mature_end_month",
    "ttm_net_obligations_usd",
    "ttm_local_prime_share_pct",
    "active_primes_count",
    "active_backlog_usd",
    "hi_subawards_usd",
    "sam_opps_count",
]


def upsert_weekly_snapshot(repo_root: Path, state: dict) -> Path:
    """Append or upsert a 1-row weekly snapshot into data/weekly_snapshots.csv by run_date."""
    snap_path = repo_root / "data" / "weekly_snapshots.csv"
    existing = load_csv_rows(snap_path)
    by_date: dict[str, dict] = {r["run_date"]: r for r in existing if r.get("run_date")}

    run_date = state["last_run_date"]
    by_date[run_date] = {
        "issue_num": state["issue_number"],
        "run_date": run_date,
        "ttm_mature_end_month": state.get("ttm_mature_end_month", ""),
        "ttm_net_obligations_usd": state.get("ttm_net_obligations_usd", 0.0),
        "ttm_local_prime_share_pct": state.get("ttm_local_prime_share_pct", 0.0),
        "active_primes_count": state.get("active_contracts", 0),
        "active_backlog_usd": state.get("active_backlog_usd", 0.0),
        "hi_subawards_usd": state.get("subawards_total_usd", 0.0),
        "sam_opps_count": state.get("sam_opps_count", 0),
    }

    sorted_rows = sorted(by_date.values(), key=lambda r: r["run_date"])
    atomic_write_csv(snap_path, SNAPSHOT_COLUMNS, sorted_rows)
    return snap_path


def _is_manual_idiq_ceiling(item: dict) -> bool:
    """Return True if a manual OSINT entry represents an IDIQ/IDV ceiling rather than obligated dollars."""
    if str(item.get("award_category") or "").strip().upper() == "IDV":
        return True
    if bool(item.get("is_idiq_ceiling")):
        return True
    text = " ".join(str(item.get(k) or "") for k in ("summary", "description", "notes")).lower()
    return "idiq" in text or "ceiling" in text


def _collect_prime_deltas(
    awards: list[dict],
    manual_awards: list[dict],
    prev_awards: dict,
    known_manual_ids: set[str],
) -> tuple[list[dict], list[dict], int, int, set[str]]:
    """Classify prime deltas into active (new/mod/manual) and expired items."""
    active_deltas: list[dict] = []
    expired_deltas: list[dict] = []
    new_cnt = 0
    mod_cnt = 0
    reported_manual_ids = set(known_manual_ids)

    for r in awards:
        if _is_non_hi_aor(r):
            continue
        aid = r.get("award_id", "")
        dedup_key = award_dedup_key(r)
        rec = _clean_company(r.get("recipient_name", ""))
        tag = r.get("sector_tag") or "[Base Ops]"
        amt = float(r.get("award_amount") or 0)
        burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
        pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
        url = r.get("usaspending_url", "")
        tech = _tech_flag(r.get("description", ""), r.get("recipient_name", ""), include_milcon=False)

        old = prev_awards.get(dedup_key) or prev_awards.get(aid)
        if old is None:
            if r.get("status") == "Active" or r.get("award_category") == "IDV":
                burn_part = f" ({burn})" if burn else f" ({r.get('award_category', 'Award')})"
                bullet = f"* 🆕 **{rec}** {tag} — {_fmt_usd(amt)}{burn_part} · {pop} · [USAspending]({url}){tech}"
                active_deltas.append({
                    "impact_usd": amt,
                    "signed_delta": amt,
                    "sort_amt": amt,
                    "bullet": bullet,
                    "kind": "new",
                    "rec": rec,
                    "row": r,
                })
                new_cnt += 1
        else:
            old_amt = float(old.get("award_amount") or 0)
            old_status = old.get("status", "")
            new_status = r.get("status", "")
            if old_status == "Active" and new_status != "Active":
                expired_deltas.append({"award_amount": amt, "rec": rec, "tag": tag, "pop": pop, "url": url})
            elif new_status == "Active" and (abs(amt - old_amt) >= 1000 or r.get("end_date", "") != old.get("end_date", "")):
                delta_usd = amt - old_amt
                diff_m = _fmt_signed_usd(delta_usd)
                bullet = f"* 📈 **{rec}** {tag} — Modified ({diff_m} → {_fmt_usd(amt)}, {pop}) · [USAspending]({url}){tech}"
                active_deltas.append({
                    "impact_usd": abs(delta_usd),
                    "signed_delta": delta_usd,
                    "sort_amt": amt,
                    "bullet": bullet,
                    "kind": "mod",
                    "rec": rec,
                    "row": r,
                    "diff": delta_usd,
                })
                mod_cnt += 1

    for m in manual_awards:
        m_key = _manual_award_key(m)
        if m_key and m_key in known_manual_ids:
            continue
        if m_key:
            reported_manual_ids.add(m_key)
        rec = sanitize_slack_text(str(m.get("recipient") or ""))
        amt = float(m.get("amount_usd") or 0)
        amt_str = _fmt_usd(amt)
        aid = sanitize_slack_text(str(m.get("award_id") or ""))
        desc = sanitize_slack_text(str(m.get("summary") or ""))
        url = str(m.get("url") or "").strip()
        src_label = sanitize_slack_text(str(m.get("source_label") or "DoD"))
        link_part = f" · [{src_label}]({url})" if url.startswith("https://") else ""
        id_part = f" (`{aid}`)" if aid else ""
        is_idiq = _is_manual_idiq_ceiling(m)
        bullet = f"* 🆕 **{rec}**{id_part} — {amt_str} · {desc}{link_part}"
        active_deltas.append({
            "impact_usd": amt,
            "signed_delta": 0.0 if is_idiq else amt,
            "sort_amt": amt,
            "bullet": bullet,
            "kind": "manual",
            "is_idiq_ceiling": is_idiq,
            "rec": rec,
            "row": m,
        })
        new_cnt += 1

    active_deltas.sort(key=lambda x: (x["impact_usd"], x["sort_amt"]), reverse=True)
    return active_deltas, expired_deltas, new_cnt, mod_cnt, reported_manual_ids


def _format_prime_bullet(r: dict) -> str:
    rec = _clean_company(r.get("recipient_name", ""))
    tag = r.get("sector_tag") or "[Base Ops]"
    amt = _fmt_usd(r.get("award_amount", ""))
    burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
    burn_part = f" ({burn})" if burn else ""
    pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
    tech = _tech_flag(r.get("description", ""), r.get("recipient_name", ""), include_milcon=False)
    return f"* **{rec}** {tag} — {amt}{burn_part} · {pop} · [USAspending]({r.get('usaspending_url')}){tech}"


def _format_sub_bullet(r: dict, fallback_url: str, *, is_new: bool = False) -> str:
    prefix = "🆕 " if is_new else ""
    sub_name = _clean_company(r.get("sub_awardee_name", ""))
    prime_name = _clean_company(r.get("prime_recipient_name", ""))
    amt = _fmt_usd(r.get("sub_award_amount", ""))
    dt = _short_ym(r.get("sub_award_date", ""))
    url = (r.get("prime_usaspending_url") or "").strip()
    tech = _tech_flag(r.get("sub_awardee_name", ""), r.get("description", ""))
    link_part = f" · [Prime Award]({url})" if url else ""
    return f"* {prefix}**{sub_name}** — {amt} from _{prime_name}_ ({dt}){link_part}{tech}"


def _format_sam_bullet(r: dict, *, is_new: bool = False) -> str:
    prefix = "🆕 " if is_new else ""
    sol = f" (`{r['solicitation_number']}`)" if r.get("solicitation_number") else ""
    title = _truncate_clean(r.get("title") or "", 82)
    ntype = r.get("notice_type") or "Notice"
    amt = f" · **{_fmt_usd(r['award_amount'])}**" if r.get("award_amount") else ""
    est_mag = sanitize_slack_text((r.get("est_magnitude") or "").strip())
    mag_part = f" · est. {est_mag}" if est_mag else ""
    tech = _tech_flag(r.get("title", ""), naics=r.get("naics_code", ""))
    return f"* {prefix}**{title}**{sol} — {ntype}{amt}{mag_part} · [SAM.gov]({r.get('sam_url')}){tech}"


def _build_key_takeaways(
    *,
    is_baseline: bool,
    ttm_usd_str: str,
    ttm_month: str,
    yoy_str: str,
    local_share_str: str,
    active_contracts: list[dict],
    active_backlog: float,
    active_burn_total: float,
    sector_stats: dict[str, dict[str, float | int]],
    active_prime_deltas: list[dict],
    expired_prime_deltas: list[dict],
    subawards: list[dict],
    sub_total: float,
    new_subs: list[dict],
    sam_opps: list[dict],
    new_sam: list[dict],
    adv_mfg_signals: list[dict],
    known_adv_mfg: set[str],
) -> list[str]:
    """Build 4 concise, economist-ready bullets summarizing macro TTM, prime movers, local capture, and pipeline."""
    bullets: list[str] = []

    if ttm_usd_str != "N/A":
        bullets.append(
            f"- **Macro Trajectory:** Mature TTM DoD obligations through {ttm_month} total **{ttm_usd_str} ({yoy_str})** "
            f"with a **{local_share_str} local-prime share**; active HI-sited prime backlog stands at "
            f"**{_fmt_usd(active_backlog) or '$0.0M'}** across **{len(active_contracts)}** contracts "
            f"(~**{_fmt_burn(active_burn_total) or '$0.00M/mo'}** indicative burn)."
        )
    else:
        bullets.append(
            f"- **Active Backlog:** **{len(active_contracts)}** active HI-sited prime contracts represent "
            f"**{_fmt_usd(active_backlog) or '$0.0M'}** in multi-year backlog (~**{_fmt_burn(active_burn_total) or '$0.00M/mo'}** indicative burn)."
        )

    if is_baseline:
        if sector_stats:
            top_tag, top_st = max(sector_stats.items(), key=lambda kv: kv[1]["amt"])
            top_share = (top_st["amt"] / active_backlog * 100.0) if active_backlog else 0.0
            bullets.append(
                f"- **Sector Concentration:** **{top_tag}** accounts for **{top_share:.1f}%** ({_fmt_usd(top_st['amt'])}) "
                f"of active HI backlog across {top_st['count']} contracts."
            )
    else:
        new_or_manual = sum(1 for x in active_prime_deltas if x["kind"] in ("new", "manual"))
        mod_only = sum(1 for x in active_prime_deltas if x["kind"] == "mod")
        exp_cnt = len(expired_prime_deltas)
        exp_usd = sum(float(x.get("award_amount") or 0) for x in expired_prime_deltas)
        driver_parts: list[str] = []
        for item in active_prime_deltas[:2]:
            if item["kind"] in ("new", "manual"):
                driver_parts.append(f"{item['rec']} ({_fmt_usd(item['impact_usd'])} new)")
            else:
                driver_parts.append(f"{item['rec']} ({_fmt_signed_usd(item['diff'])} mod)")
        driver_str = f"; top movers: {', '.join(driver_parts)}" if driver_parts else ""
        bullets.append(
            f"- **Prime Portfolio Activity:** {len(active_prime_deltas)} active prime changes "
            f"({new_or_manual} new, {mod_only} mods) and {exp_cnt} expirations ({_fmt_usd(exp_usd) or '$0.0M'}){driver_str}."
        )

    if subawards:
        sorted_subs = sorted(subawards, key=lambda r: float(r.get("sub_award_amount") or 0), reverse=True)
        lead_sub = new_subs[0] if (not is_baseline and new_subs) else sorted_subs[0]
        lead_lbl = "latest new award: " if (not is_baseline and new_subs) else "largest: "
        bullets.append(
            f"- **Local Sub-Award Capture:** Trailing 180-day HI sub-awards (≥ $500K) total **{_fmt_usd(sub_total)}** "
            f"across **{len(subawards)}** awards ({lead_lbl}{_clean_company(lead_sub.get('sub_awardee_name', ''))} at "
            f"{_fmt_usd(lead_sub.get('sub_award_amount', ''))})."
        )
    else:
        bullets.append("- **Local Sub-Award Capture:** No trailing 180-day HI sub-awards ≥ $500K recorded.")

    ranked_sam = sorted(sam_opps, key=_sam_signal_score, reverse=True)
    sam_names = ", ".join(_truncate_clean(r.get("title") or "", 48) for r in ranked_sam[:2])
    sam_detail = f" (led by {sam_names})" if sam_names else ""
    new_adv_cnt = len(adv_mfg_signals) if is_baseline else sum(1 for r in adv_mfg_signals if _adv_mfg_key(r) not in known_adv_mfg)
    bullets.append(
        f"- **Pipeline & Industrial Base:** **{len(sam_opps)}** open major SAM.gov notices{sam_detail}; "
        f"**{len(adv_mfg_signals)}** shipyard/advanced-manufacturing partnership signals tracked ({new_adv_cnt} new this run)."
    )
    return bullets


def _build_findings_md(
    *,
    issue_num: int,
    today_str: str,
    week_label: str,
    is_baseline: bool,
    prev_state: dict | None,
    ttm_info: dict,
    active_contracts: list[dict],
    non_hi_aor_active: list[dict],
    expired_contracts: list[dict],
    active_backlog: float,
    non_hi_aor_total: float,
    subawards: list[dict],
    sub_total: float,
    sam_opps: list[dict],
    open_sam_total: int,
    adv_mfg_signals: list[dict],
    active_prime_deltas: list[dict],
    expired_prime_deltas: list[dict],
    new_subs: list[dict],
    new_sam: list[dict],
    known_adv_mfg: set[str],
    csv_urls: tuple[str, str, str, str, str],
) -> str:
    """Build pure weekly data & narrative markdown for outputs/weekly_findings/YYYY-MM-DD_findings.md."""
    AWARDS_CSV_URL, SUBAWARDS_CSV_URL, SAM_CSV_URL, _, ADV_MFG_CSV_URL = csv_urls
    ttm_usd_str = _fmt_usd(ttm_info["ttm_net_usd"]) if ttm_info.get("ttm_net_usd") else "N/A"
    yoy_val = float(ttm_info.get("ttm_yoy_pct") or 0)
    yoy_str = f"{'+' if yoy_val >= 0 else ''}{yoy_val:.1f}% YoY"
    ttm_month = ttm_info.get("month") or "N/A"
    local_share_str = f"{float(ttm_info.get('ttm_local_share_pct') or 0):.1f}%"
    active_burn_total = sum(float(r.get("est_monthly_burn_usd") or 0) for r in active_contracts)

    sector_stats: dict[str, dict[str, float | int]] = {}
    for r in active_contracts:
        tag = r.get("sector_tag") or "[Base Ops]"
        bucket = sector_stats.setdefault(tag, {"count": 0, "amt": 0.0, "burn": 0.0})
        bucket["count"] += 1
        bucket["amt"] += float(r.get("award_amount") or 0)
        bucket["burn"] += float(r.get("est_monthly_burn_usd") or 0)

    takeaways = _build_key_takeaways(
        is_baseline=is_baseline,
        ttm_usd_str=ttm_usd_str,
        ttm_month=ttm_month,
        yoy_str=yoy_str,
        local_share_str=local_share_str,
        active_contracts=active_contracts,
        active_backlog=active_backlog,
        active_burn_total=active_burn_total,
        sector_stats=sector_stats,
        active_prime_deltas=active_prime_deltas,
        expired_prime_deltas=expired_prime_deltas,
        subawards=subawards,
        sub_total=sub_total,
        new_subs=new_subs,
        sam_opps=sam_opps,
        new_sam=new_sam,
        adv_mfg_signals=adv_mfg_signals,
        known_adv_mfg=known_adv_mfg,
    )

    lines: list[str] = [
        f"# UHERO DoD Intel — Weekly Findings ({today_str}, Issue #{issue_num})",
        "",
        f"**Coverage Window:** Week of {week_label}",
        "",
        "## Key Takeaways",
        "",
        *takeaways,
        "",
        "## Executive Summary",
        "",
        f"- **Mature TTM Net Obligations (thru {ttm_month}):** {ttm_usd_str} ({yoy_str})",
        f"- **TTM Local-Prime Share:** {local_share_str}",
    ]
    if is_baseline or not prev_state:
        lines.append(
            f"- **Active Hawaiʻi Prime Portfolio:** {len(active_contracts)} active contracts "
            f"({_fmt_usd(active_backlog)} active backlog; {_fmt_burn(active_burn_total) or '$0.00M/mo'} indicative burn)"
        )
    else:
        prev_cnt = int(prev_state.get("active_contracts", 0))
        prev_backlog = float(prev_state.get("active_backlog_usd", prev_state.get("active_obligated_usd", 0)))
        d_cnt = len(active_contracts) - prev_cnt
        d_obl = active_backlog - prev_backlog
        cnt_delta = f" ({'+' if d_cnt >= 0 else ''}{d_cnt} vs. {prev_state.get('last_run_date', 'prior')})" if d_cnt != 0 else ""
        lines.append(
            f"- **Active Hawaiʻi Prime Portfolio:** {len(active_contracts)} active contracts{cnt_delta} · "
            f"{_fmt_usd(active_backlog)} active backlog ({_fmt_signed_usd(d_obl)}) · "
            f"{_fmt_burn(active_burn_total) or '$0.00M/mo'} indicative burn"
        )
    lines.extend([
        f"- **Filtered Non-HI / Closeout Rows:** {len(non_hi_aor_active)} off-island Pacific AOR contracts "
        f"({_fmt_usd(non_hi_aor_total) or '$0.0M'}) excluded from HI backlog; {len(expired_contracts)} expired closeout mods filtered",
        f"- **Trailing 180-Day Local Sub-Awards (≥ $500K):** {len(subawards)} sub-awards totaling {_fmt_usd(sub_total) or '$0.0M'}",
        f"- **Open Major SAM.gov Notices:** {len(sam_opps)} major signals (out of {open_sam_total} open HI DoD notices)",
        f"- **Advanced Manufacturing & Shipyard Signals:** {len(adv_mfg_signals)} tracked signals",
        "",
        "## Sector Breakdown (Active Hawaiʻi Prime Contracts)",
        "",
        "| Sector | Active Contracts | Total Obligated | Share of Backlog | Est. Monthly Burn |",
        "|---|---:|---:|---:|---:|",
    ])

    for tag, st in sorted(sector_stats.items(), key=lambda kv: kv[1]["amt"], reverse=True):
        share = (st["amt"] / active_backlog * 100.0) if active_backlog else 0.0
        lines.append(
            f"| {tag} | {st['count']} | {_fmt_usd(st['amt'])} | {share:.1f}% | {_fmt_burn(st['burn']) or '$0.00M/mo'} |"
        )
    lines.append(
        f"| **Total** | **{len(active_contracts)}** | **{_fmt_usd(active_backlog) or '$0.0M'}** | **100.0%** | **{_fmt_burn(active_burn_total) or '$0.00M/mo'}** |"
    )

    top10_hdr = (
        f"## [Top 10 Active Hawaiʻi Prime Contracts]({AWARDS_CSV_URL})"
        if is_baseline
        else "## Top 10 Active Hawaiʻi Prime Contracts"
    )
    lines.extend(["", top10_hdr, ""])
    sorted_active = sorted(active_contracts, key=lambda r: float(r.get("award_amount") or 0), reverse=True)
    if sorted_active:
        for idx, r in enumerate(sorted_active[:10], start=1):
            local_flag = "HI Prime" if str(r.get("is_local_prime", "")).lower() == "true" else "Non-HI Prime"
            lines.append(f"{idx}. {_format_prime_bullet(r)[2:]} · {local_flag}")
    else:
        lines.append("_No active Hawaiʻi prime contracts found._")

    if not is_baseline:
        lines.extend(["", f"## [Week-over-Week Prime Contract Changes]({AWARDS_CSV_URL})", ""])
        if active_prime_deltas or expired_prime_deltas:
            for item in active_prime_deltas:
                lines.append(item["bullet"])
            for exp in expired_prime_deltas:
                lines.append(
                    f"* ⏹️ **{exp['rec']}** {exp['tag']} — Expired ({_fmt_usd(exp['award_amount'])}, {exp['pop']}) · [USAspending]({exp['url']})"
                )
        else:
            lines.append("_No prime contract changes since prior snapshot._")

    lines.extend(["", f"## [Local Hawaiʻi Sub-Awards (Trailing 180 Days, ≥ $500K)]({SUBAWARDS_CSV_URL})", ""])
    sorted_subs = sorted(subawards, key=lambda r: float(r.get("sub_award_amount") or 0), reverse=True)
    new_sub_keys = {r.get("subaward_key") for r in new_subs}
    if sorted_subs:
        for r in sorted_subs:
            lines.append(_format_sub_bullet(r, SUBAWARDS_CSV_URL, is_new=(not is_baseline and r.get("subaward_key") in new_sub_keys)))
    else:
        lines.append("_No trailing 180-day local sub-awards ≥ $500K._")

    lines.extend(["", f"## [Open Major SAM.gov Pipeline]({SAM_CSV_URL})", ""])
    ranked_sam = sorted(sam_opps, key=_sam_signal_score, reverse=True)
    new_sam_ids = {r.get("notice_id") for r in new_sam}
    if ranked_sam:
        for r in ranked_sam:
            lines.append(_format_sam_bullet(r, is_new=(not is_baseline and r.get("notice_id") in new_sam_ids)))
    else:
        lines.append("_No open major SAM.gov notices._")

    lines.extend(["", f"## [Advanced Manufacturing & Shipyard Partnerships]({ADV_MFG_CSV_URL})", ""])
    if adv_mfg_signals:
        for r in adv_mfg_signals:
            is_new_sig = (not is_baseline) and (_adv_mfg_key(r) not in known_adv_mfg)
            lines.append(_format_adv_mfg_bullet(r, ADV_MFG_CSV_URL, is_new=is_new_sig))
    else:
        lines.append("_No qualitative advanced manufacturing signals logged._")

    lines.append("")
    return "\n".join(lines)


def generate_brief_bundle(repo_root: Path, mode: str = "auto") -> tuple[str, str, dict]:
    """Generate (slack_brief_md, weekly_findings_md, new_state) from current CSVs."""
    today = datetime.now(HST_TZ)
    today_str = today.strftime("%Y-%m-%d")
    week_label = f"{(today - timedelta(days=6)).strftime('%b %d')}–{today.strftime('%b %d, %Y')}"
    csv_urls = _get_csv_urls(repo_root)
    AWARDS_CSV_URL, SUBAWARDS_CSV_URL, SAM_CSV_URL, _, ADV_MFG_CSV_URL = csv_urls
    METHODOLOGY_URL, FINDINGS_URL = _get_doc_urls(repo_root, today_str)
    DATA_DIR_URL = _get_data_dir_url(repo_root)

    _warn_stale_csvs(repo_root)

    awards = load_csv_rows(repo_root / "data" / "hawaii_dod_awards.csv")
    all_subawards = load_csv_rows(repo_root / "data" / "hawaii_dod_subawards.csv")
    all_sam_opps = load_csv_rows(repo_root / "data" / "hawaii_sam_opps.csv")
    adv_mfg_signals = _load_adv_mfg_signals(repo_root)

    subaward_cutoff_str = (today - timedelta(days=SUBAWARD_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    subawards = [r for r in all_subawards if _is_recent_subaward(r, subaward_cutoff_str)]
    open_sam_opps = dedup_sam_notices([r for r in all_sam_opps if _is_open_sam_notice(r, today_str)])
    sam_opps = [r for r in open_sam_opps if is_major_signal(r)]
    ttm_info = _load_latest_mature_ttm(repo_root)

    state_path = repo_root / "data" / "brief_state.json"
    prev_state = None if mode == "baseline" else _load_state(state_path)
    is_baseline = prev_state is None or mode == "baseline"

    prev_lookback = prev_state.get("lookback_days") if prev_state else None
    if prev_lookback is not None and int(prev_lookback) != PRIME_LOOKBACK_DAYS:
        print(
            f"Note: lookback_days changed from {prev_lookback} to {PRIME_LOOKBACK_DAYS} "
            f"(prime scope comparison vs. Issue #{prev_state.get('issue_number')} may reflect window change)."
        )

    active_contracts = sorted(
        [
            r for r in awards
            if r.get("award_category") == "Contract"
            and r.get("status") == "Active"
            and not _is_non_hi_aor(r)
        ],
        key=lambda r: float(r.get("award_amount") or 0),
        reverse=True,
    )
    non_hi_aor_active = [
        r for r in awards
        if r.get("award_category") == "Contract"
        and r.get("status") == "Active"
        and _is_non_hi_aor(r)
    ]
    expired_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") != "Active"
    ]
    active_backlog = sum(float(r.get("award_amount") or 0) for r in active_contracts)
    non_hi_aor_total = sum(float(r.get("award_amount") or 0) for r in non_hi_aor_active)
    sub_total = sum(float(r.get("sub_award_amount") or 0) for r in subawards)

    issue_num = 1 if is_baseline else prev_state["issue_number"] + 1
    known_manual_ids = set(prev_state.get("manual_award_ids", [])) if prev_state else set()
    known_subs = set(prev_state.get("subaward_keys", [])) if prev_state else set()
    known_sam = set(prev_state.get("sam_ids", [])) if prev_state else set()
    known_adv_mfg = set(prev_state.get("adv_mfg_signal_ids", [])) if prev_state else set()

    if is_baseline:
        active_prime_deltas: list[dict] = []
        expired_prime_deltas: list[dict] = []
        new_cnt = 0
        mod_cnt = 0
        reported_manual_ids = set(known_manual_ids)
        new_subs = list(subawards)
        new_sam = list(sam_opps)
        new_adv_mfg = list(adv_mfg_signals)
    else:
        active_prime_deltas, expired_prime_deltas, new_cnt, mod_cnt, reported_manual_ids = _collect_prime_deltas(
            awards,
            _load_manual_awards(repo_root),
            prev_state.get("awards", {}),
            known_manual_ids,
        )
        new_subs = [r for r in subawards if r.get("subaward_key") not in known_subs]
        new_sam = [r for r in sam_opps if r.get("notice_id") not in known_sam]
        new_adv_mfg = [r for r in adv_mfg_signals if _adv_mfg_key(r) not in known_adv_mfg]

    new_subs.sort(key=lambda r: float(r.get("sub_award_amount") or 0), reverse=True)
    new_sam.sort(key=_sam_signal_score, reverse=True)

    # Build concise Slack brief
    lines: list[str] = []
    if is_baseline:
        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num} (Baseline)")
        lines.append(
            f"**Week of {week_label}:** {len(active_contracts)} active primes · "
            f"{len(subawards)} local sub-awards · {len(sam_opps)} major SAM.gov bids · "
            f"{len(adv_mfg_signals)} adv-mfg signals · [Detailed Breakdown]({FINDINGS_URL})"
        )
    else:
        prime_change_cnt = len(active_prime_deltas) + len(expired_prime_deltas)
        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num}")
        lines.append(
            f"**Week of {week_label}:** {prime_change_cnt} significant prime changes · "
            f"{len(new_subs)} local sub-awards · {len(new_sam)} major SAM.gov bids · "
            f"{len(new_adv_mfg)} adv-mfg signals · [Detailed Breakdown]({FINDINGS_URL})"
        )

    lines.extend(["", "---", ""])
    empty_sections: list[str] = []

    # Section 1: Primes
    if is_baseline:
        if active_contracts:
            lines.append(f"### 1. [Primes]({AWARDS_CSV_URL}) ({len(active_contracts)} active, {_fmt_usd(active_backlog)})")
            for r in active_contracts[:MAX_SLACK_BULLETS]:
                lines.append(_format_prime_bullet(r))
            if len(active_contracts) > MAX_SLACK_BULLETS:
                rest_obl = sum(float(r.get("award_amount") or 0) for r in active_contracts[MAX_SLACK_BULLETS:])
                lines.append(
                    f"* _+{len(active_contracts) - MAX_SLACK_BULLETS} more totaling {_fmt_usd(rest_obl)}_"
                )
            lines.append("")
        else:
            empty_sections.append("Primes")
    else:
        if active_prime_deltas or expired_prime_deltas:
            delta_parts: list[str] = []
            if new_cnt:
                delta_parts.append(f"+{new_cnt} new")
            if mod_cnt:
                delta_parts.append(f"{mod_cnt} mod")
            if expired_prime_deltas:
                delta_parts.append(f"-{len(expired_prime_deltas)} exp")
            idiq_cnt = sum(1 for item in active_prime_deltas if item.get("is_idiq_ceiling"))
            obligated_items = [item for item in active_prime_deltas if not item.get("is_idiq_ceiling")]
            if obligated_items and idiq_cnt:
                net_active_delta = sum(item["signed_delta"] for item in obligated_items)
                idiq_word = "OSINT IDIQ" if idiq_cnt == 1 else "OSINT IDIQs"
                hdr_detail = f"{_fmt_signed_usd(net_active_delta)} obligated · {idiq_cnt} {idiq_word}: {', '.join(delta_parts)}"
            elif obligated_items:
                net_active_delta = sum(item["signed_delta"] for item in obligated_items)
                hdr_detail = f"{_fmt_signed_usd(net_active_delta)} active: {', '.join(delta_parts)}"
            elif idiq_cnt:
                idiq_word = "OSINT IDIQ" if idiq_cnt == 1 else "OSINT IDIQs"
                hdr_detail = f"{idiq_cnt} {idiq_word}: {', '.join(delta_parts)}"
            else:
                hdr_detail = ", ".join(delta_parts)
            lines.append(f"### 1. [Primes]({AWARDS_CSV_URL}) ({hdr_detail})")
            for item in active_prime_deltas[:MAX_SLACK_BULLETS]:
                lines.append(item["bullet"])
            if len(active_prime_deltas) > MAX_SLACK_BULLETS:
                rest_impact = sum(item["impact_usd"] for item in active_prime_deltas[MAX_SLACK_BULLETS:])
                if rest_impact > 0:
                    lines.append(
                        f"* _+{len(active_prime_deltas) - MAX_SLACK_BULLETS} more totaling {_fmt_usd(rest_impact)}_"
                    )
                else:
                    lines.append(
                        f"* _+{len(active_prime_deltas) - MAX_SLACK_BULLETS} more_"
                    )
            if expired_prime_deltas:
                exp_total = sum(float(x.get("award_amount") or 0) for x in expired_prime_deltas)
                exp_word = "contract" if len(expired_prime_deltas) == 1 else "contracts"
                lines.append(
                    f"* {len(expired_prime_deltas)} {exp_word} expired ({_fmt_usd(exp_total)} removed from active burn)"
                )
            lines.append("")
        else:
            empty_sections.append("Primes")

    # Section 2: Subs
    if new_subs:
        if is_baseline:
            lines.append(f"### 2. [Subs]({SUBAWARDS_CSV_URL}) ({len(new_subs)} recent, {_fmt_usd(sub_total)})")
        else:
            new_sub_total = sum(float(r.get("sub_award_amount") or 0) for r in new_subs)
            lines.append(f"### 2. [Subs]({SUBAWARDS_CSV_URL}) (+{len(new_subs)} new · {_fmt_usd(new_sub_total)})")
        for r in new_subs[:MAX_SLACK_BULLETS]:
            lines.append(_format_sub_bullet(r, SUBAWARDS_CSV_URL, is_new=not is_baseline))
        if len(new_subs) > MAX_SLACK_BULLETS:
            rest_sub = sum(float(r.get("sub_award_amount") or 0) for r in new_subs[MAX_SLACK_BULLETS:])
            lines.append(
                f"* _+{len(new_subs) - MAX_SLACK_BULLETS} more totaling {_fmt_usd(rest_sub)}_"
            )
        lines.append("")
    else:
        empty_sections.append("Subs")

    # Section 3: SAM (major signals only)
    if new_sam:
        if is_baseline:
            lines.append(f"### 3. [SAM]({SAM_CSV_URL}) ({len(new_sam)} major open)")
        else:
            lines.append(f"### 3. [SAM]({SAM_CSV_URL}) (+{len(new_sam)} major)")
        for r in new_sam[:MAX_SLACK_BULLETS]:
            lines.append(_format_sam_bullet(r, is_new=not is_baseline))
        if len(new_sam) > MAX_SLACK_BULLETS:
            rest_sam_amt = sum(
                float(r.get("award_amount") or 0)
                for r in new_sam[MAX_SLACK_BULLETS:]
                if r.get("award_amount")
            )
            if rest_sam_amt > 0:
                lines.append(
                    f"* _+{len(new_sam) - MAX_SLACK_BULLETS} more totaling {_fmt_usd(rest_sam_amt)}_"
                )
            else:
                lines.append(f"* _+{len(new_sam) - MAX_SLACK_BULLETS} more major notices_")
        lines.append("")
    else:
        empty_sections.append("SAM")

    # Section 4: Adv Mfg
    if adv_mfg_signals:
        if new_adv_mfg:
            if is_baseline:
                lines.append(f"### 4. [Adv Mfg]({ADV_MFG_CSV_URL}) ({len(new_adv_mfg)} signals)")
            else:
                lines.append(f"### 4. [Adv Mfg]({ADV_MFG_CSV_URL}) (+{len(new_adv_mfg)} new)")
            for r in new_adv_mfg[:MAX_SLACK_BULLETS]:
                lines.append(_format_adv_mfg_bullet(r, ADV_MFG_CSV_URL, is_new=not is_baseline))
            if len(new_adv_mfg) > MAX_SLACK_BULLETS:
                lines.append(f"* _+{len(new_adv_mfg) - MAX_SLACK_BULLETS} more_")
            lines.append("")
        else:
            empty_sections.append("Adv Mfg")

    if empty_sections:
        lines.append(f"_No major updates in {' / '.join(empty_sections)} this week._")
        lines.append("")

    lines.extend([
        "---",
        "",
        f"*[Methodology]({METHODOLOGY_URL}) · [Data Folder]({DATA_DIR_URL})*",
    ])

    findings_md = _build_findings_md(
        issue_num=issue_num,
        today_str=today_str,
        week_label=week_label,
        is_baseline=is_baseline,
        prev_state=prev_state,
        ttm_info=ttm_info,
        active_contracts=active_contracts,
        non_hi_aor_active=non_hi_aor_active,
        expired_contracts=expired_contracts,
        active_backlog=active_backlog,
        non_hi_aor_total=non_hi_aor_total,
        subawards=subawards,
        sub_total=sub_total,
        sam_opps=sam_opps,
        open_sam_total=len(open_sam_opps),
        adv_mfg_signals=adv_mfg_signals,
        active_prime_deltas=active_prime_deltas,
        expired_prime_deltas=expired_prime_deltas,
        new_subs=new_subs,
        new_sam=new_sam,
        known_adv_mfg=known_adv_mfg,
        csv_urls=csv_urls,
    )

    new_state = build_state_snapshot(
        issue_num,
        today_str,
        awards,
        subawards,
        sam_opps,
        ttm_info,
        manual_award_ids=sorted(reported_manual_ids),
        lookback_days=PRIME_LOOKBACK_DAYS,
        adv_mfg_signals=adv_mfg_signals,
    )
    return "\n".join(lines) + "\n", findings_md, new_state


def build_brief(repo_root: Path, mode: str = "auto") -> tuple[str, dict]:
    """Generate concise Slack brief markdown and state snapshot dict."""
    brief_md, _, new_state = generate_brief_bundle(repo_root, mode=mode)
    return brief_md, new_state


def build_findings_report(repo_root: Path, mode: str = "auto") -> str:
    """Generate detailed weekly findings markdown."""
    _, findings_md, _ = generate_brief_bundle(repo_root, mode=mode)
    return findings_md


def main():
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Generate concise Slack brief and detailed weekly findings report.")
    parser.add_argument("--mode", choices=["auto", "delta", "baseline"], default="auto")
    parser.add_argument(
        "--out",
        default=str(repo_root / "outputs" / "weekly_slack_brief.md"),
        help="Output Slack markdown path",
    )
    parser.add_argument(
        "--findings-out",
        default="",
        help="Optional override path for YYYY-MM-DD_findings.md",
    )
    parser.add_argument(
        "--save-state",
        action="store_true",
        help="Save Issue snapshot to data/brief_state.json for next week's delta comparison",
    )
    args = parser.parse_args()

    brief_md, findings_md, new_state = generate_brief_bundle(repo_root, mode=args.mode)
    out_path = Path(args.out)
    atomic_write_text(out_path, brief_md)
    print(f"Generated Issue #{new_state['issue_number']} brief at {out_path}")

    findings_path = (
        Path(args.findings_out)
        if args.findings_out
        else repo_root / "outputs" / "weekly_findings" / f"{new_state['last_run_date']}_findings.md"
    )
    atomic_write_text(findings_path, findings_md)
    print(f"Generated Issue #{new_state['issue_number']} findings report at {findings_path}")

    if args.save_state:
        state_path = repo_root / "data" / "brief_state.json"
        atomic_write_text(state_path, json.dumps(new_state, indent=2) + "\n")
        print(f"Saved Issue #{new_state['issue_number']} state snapshot to {state_path}")
        snap_path = upsert_weekly_snapshot(repo_root, new_state)
        print(f"Upserted weekly snapshot row to {snap_path}")


if __name__ == "__main__":
    main()
