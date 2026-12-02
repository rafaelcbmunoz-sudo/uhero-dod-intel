#!/usr/bin/env python3
"""
Generate a cumulative, dollar-focused weekly Slack brief for UHERO economists.

Issue #1 (Baseline): Full active prime portfolio (≥$10M listed + $1M–$10M rollup)
with 2-word sector tags, top local HI DoD sub-awards (≥$500K), and signal-ranked
SAM.gov bids.

Issue #2+ (Stacked Updates): Compares current CSV snapshots against
data/brief_state.json from the previous Issue, flagging only changes.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

try:
    from scripts.common import (
        atomic_write_csv,
        atomic_write_text,
        award_dedup_key,
        load_csv_rows,
        load_env_var,
        sanitize_slack_text,
    )
    from scripts.fetch_usaspending import LOOKBACK_DAYS as PRIME_LOOKBACK_DAYS
except ImportError:
    from common import (
        atomic_write_csv,
        atomic_write_text,
        award_dedup_key,
        load_csv_rows,
        load_env_var,
        sanitize_slack_text,
    )
    try:
        from fetch_usaspending import LOOKBACK_DAYS as PRIME_LOOKBACK_DAYS
    except ImportError:
        PRIME_LOOKBACK_DAYS = 1095

DEFAULT_GITHUB_REPO_URL = "https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel"
MAX_DELTA_AWARDS = 15
SUBAWARD_LOOKBACK_DAYS = 180
STALE_CSV_HOURS = 24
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


def _fmt_signed_burn(delta: float) -> str:
    sign = "+" if delta >= 0 else "-"
    return f"{sign}${abs(delta) / 1e6:.2f}M/mo"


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

    # Check strict hardware/manufacturing/R&D terms first (prefix-aware for robotic*, prototyp*, etc.)
    if any(re.search(rf"\b{re.escape(k)}", blob) for k in STRICT_ADV_MFG_KEYWORDS):
        return " ⚙️ [Adv Mfg / Tech]"

    # Routine civil/MILCON construction (water, paving, taxiway, building) is NEVER tagged ⚙️
    is_routine_milcon = (
        naics.startswith("23")
        or any(k in blob for k in ROUTINE_MILCON_KEYWORDS)
    )
    if is_routine_milcon:
        return " [MILCON]" if include_milcon else ""

    # Non-MILCON OTA forecasts / acquisitions count as defense acquisition innovation
    if re.search(r"\bother transaction\b|\bota\b", blob):
        return " ⚙️ [Adv Mfg / Tech]"

    if any(re.search(rf"\b{re.escape(k)}", blob) for k in WORKFORCE_TECH_KEYWORDS):
        return " ⚙️ [Workforce / Tech]"

    return ""


def _sam_signal_score(row: dict) -> tuple[int, str]:
    """Rank MILCON / Construction / OTA / major RFPs high; push -Q- RFQs down."""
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

    # Penalize routine small-dollar quotes (-Q- / minor parts)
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
    """Return True if a SAM notice is open (response_deadline >= today_str or blank)."""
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
    url = (row.get("canonical_url") or "").strip() or csv_fallback_url
    src = sanitize_slack_text((row.get("source_org") or "Source").strip())
    return f"* {prefix}⚙️ **{title}**{domain_part}{dt_part}{partners_part}{summary_part}{val_part} · [{src}]({url})"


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


def build_brief(repo_root: Path, mode: str = "auto") -> tuple[str, dict]:
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    week_label = f"{(today - timedelta(days=6)).strftime('%b %d')}–{today.strftime('%b %d, %Y')}"
    AWARDS_CSV_URL, SUBAWARDS_CSV_URL, SAM_CSV_URL, MONTHLY_CSV_URL, ADV_MFG_CSV_URL = _get_csv_urls(repo_root)

    _warn_stale_csvs(repo_root)

    awards = load_csv_rows(repo_root / "data" / "hawaii_dod_awards.csv")
    all_subawards = load_csv_rows(repo_root / "data" / "hawaii_dod_subawards.csv")
    all_sam_opps = load_csv_rows(repo_root / "data" / "hawaii_sam_opps.csv")
    adv_mfg_signals = _load_adv_mfg_signals(repo_root)
    subaward_cutoff_str = (today - timedelta(days=SUBAWARD_LOOKBACK_DAYS)).strftime("%Y-%m-%d")
    subawards = [r for r in all_subawards if _is_recent_subaward(r, subaward_cutoff_str)]
    sam_opps = [r for r in all_sam_opps if _is_open_sam_notice(r, today_str)]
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

    active_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract"
        and r.get("status") == "Active"
        and not _is_non_hi_aor(r)
    ]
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

    ttm_usd_str = _fmt_usd(ttm_info["ttm_net_usd"]) if ttm_info["ttm_net_usd"] else "N/A"
    yoy_val = ttm_info["ttm_yoy_pct"]
    yoy_str = f"{'+' if yoy_val >= 0 else ''}{yoy_val:.1f}% YoY"
    ttm_month = ttm_info["month"] or "N/A"
    local_share_str = f"{ttm_info['ttm_local_share_pct']:.1f}%"

    issue_num = 1 if is_baseline else prev_state["issue_number"] + 1
    lines: list[str] = []

    if is_baseline:
        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num} (Baseline)")
        lines.append(
            f"**Week of {week_label}** · "
            f"**TTM Net Obligations: {ttm_usd_str}** (mature thru {ttm_month}) · "
            f"**Local-Prime Share: {local_share_str}** · "
            f"**{len(active_contracts)} Active Primes** ({_fmt_usd(active_backlog)} active multi-year backlog) · "
            f"[Primes CSV]({AWARDS_CSV_URL}) · [Subs CSV]({SUBAWARDS_CSV_URL}) · "
            f"[SAM CSV]({SAM_CSV_URL}) · [Monthly Series CSV]({MONTHLY_CSV_URL}) · "
            f"[Adv Mfg CSV]({ADV_MFG_CSV_URL})"
        )
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "prior run")
        d_count = len(active_contracts) - int(prev_state.get("active_contracts", 0))
        prev_backlog = float(prev_state.get("active_backlog_usd", prev_state.get("active_obligated_usd", 0)))
        d_obl = active_backlog - prev_backlog
        cnt_delta = f" ({'+' if d_count >= 0 else ''}{d_count})" if d_count != 0 else ""

        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num} (Update vs. Issue #{prev_num})")
        lines.append(
            f"**Week of {week_label}** · "
            f"**TTM Net Obligations: {ttm_usd_str}** (mature thru {ttm_month}) · "
            f"**Local-Prime Share: {local_share_str}** · "
            f"vs. Issue #{prev_num} ({prev_date}): "
            f"**{len(active_contracts)} Active Primes{cnt_delta}** ({_fmt_usd(active_backlog)} active multi-year backlog, {_fmt_signed_usd(d_obl)})"
        )

    lines.append("")
    lines.append("---")
    lines.append("")

    known_manual_ids = set(prev_state.get("manual_award_ids", [])) if prev_state else set()
    reported_manual_ids = set(known_manual_ids)

    # Section 1: Prime DoD Awards (>= $1M)
    if is_baseline:
        lines.append("### 1. Active DoD Prime Contracts (≥ $1M)")
        major_active = [r for r in active_contracts if float(r.get("award_amount") or 0) >= 10_000_000]
        mid_active = [r for r in active_contracts if float(r.get("award_amount") or 0) < 10_000_000]
        shown_major = major_active[:15]
        rest_major = major_active[15:]

        for r in shown_major:
            rec = _clean_company(r.get("recipient_name", ""))
            tag = r.get("sector_tag") or "[Base Ops]"
            amt = _fmt_usd(r.get("award_amount", ""))
            burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
            burn_part = f" ({burn})" if burn else ""
            pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
            tech = _tech_flag(r.get("description", ""), r.get("recipient_name", ""), include_milcon=False)
            lines.append(f"* **{rec}** {tag} — {amt}{burn_part} · {pop} · [USAspending]({r.get('usaspending_url')}){tech}")

        if rest_major or mid_active:
            rest_parts = []
            if rest_major:
                rest_obl = sum(float(r.get("award_amount") or 0) for r in rest_major)
                rest_parts.append(f"**{len(rest_major)} more ≥$10M primes** ({_fmt_usd(rest_obl)})")
            if mid_active:
                mid_obl = sum(float(r.get("award_amount") or 0) for r in mid_active)
                mid_burn = sum(float(r.get("est_monthly_burn_usd") or 0) for r in mid_active)
                rest_parts.append(f"**{len(mid_active)} mid-tier $1M–$10M primes** ({_fmt_usd(mid_obl)}, {_fmt_burn(mid_burn)})")
            lines.append(f"* _Plus {' and '.join(rest_parts)} in_ [Primes CSV]({AWARDS_CSV_URL})")
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "last issue")
        prev_awards = prev_state.get("awards", {})
        lines.append(f"### 1. Prime Contract Changes (≥ $1M, Since Issue #{prev_num})")

        award_deltas: list[str] = []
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

            # Support both award_dedup_key and legacy Issue #3 award_id keys
            old = prev_awards.get(dedup_key) or prev_awards.get(aid)
            if old is None:
                if r.get("status") == "Active" or r.get("award_category") == "IDV":
                    burn_part = f" ({burn})" if burn else f" ({r.get('award_category', 'Award')})"
                    award_deltas.append(
                        f"* 🆕 **{rec}** {tag} — {_fmt_usd(amt)}{burn_part} · {pop} · [USAspending]({url}){tech}"
                    )
            else:
                old_amt = float(old.get("award_amount") or 0)
                old_status = old.get("status", "")
                new_status = r.get("status", "")
                if old_status == "Active" and new_status != "Active":
                    award_deltas.append(
                        f"* ⏹️ **{rec}** {tag} — Expired ({pop}, removed from active burn) · [USAspending]({url})"
                    )
                elif abs(amt - old_amt) >= 1000 or r.get("end_date", "") != old.get("end_date", ""):
                    diff_m = _fmt_signed_usd(amt - old_amt)
                    award_deltas.append(
                        f"* 📈 **{rec}** {tag} — Modified ({diff_m} → {_fmt_usd(amt)}, {pop}) · [USAspending]({url}){tech}"
                    )

        manual_awards = _load_manual_awards(repo_root)
        for m in manual_awards:
            m_key = _manual_award_key(m)
            if m_key and m_key in known_manual_ids:
                continue
            if m_key:
                reported_manual_ids.add(m_key)
            rec = sanitize_slack_text(str(m.get("recipient") or ""))
            amt_str = _fmt_usd(m.get("amount_usd", ""))
            aid = sanitize_slack_text(str(m.get("award_id") or ""))
            desc = sanitize_slack_text(str(m.get("summary") or ""))
            url = str(m.get("url") or "").strip()
            src_label = sanitize_slack_text(str(m.get("source_label") or "DoD"))
            link_part = f" · [{src_label}]({url})" if url.startswith("https://") else ""
            id_part = f" (`{aid}`)" if aid else ""
            award_deltas.append(f"* 🆕 **{rec}**{id_part} — {amt_str} · {desc}{link_part}")

        if award_deltas:
            lines.extend(award_deltas[:MAX_DELTA_AWARDS])
            if len(award_deltas) > MAX_DELTA_AWARDS:
                lines.append(
                    f"* _Plus {len(award_deltas) - MAX_DELTA_AWARDS} more prime changes in_ [Primes CSV]({AWARDS_CSV_URL})"
                )
        else:
            lines.append(f"* No new ≥ $1M awards, modifications, or expirations since Issue #{prev_num} ({prev_date}).")

    lines.append("")

    # Section 2: Local HI Sub-Awards (>= $500K, Qualitative Local-Capture Signal)
    if is_baseline:
        lines.append("### 2. Local HI Sub-Awards (≥ $500K Qualitative Local-Capture Signal)")
        for r in subawards[:6]:
            sub_name = _clean_company(r.get("sub_awardee_name", ""))
            prime_name = _clean_company(r.get("prime_recipient_name", ""))
            amt = _fmt_usd(r.get("sub_award_amount", ""))
            dt = _short_ym(r.get("sub_award_date", ""))
            url = r.get("prime_usaspending_url") or SUBAWARDS_CSV_URL
            tech = _tech_flag(r.get("sub_awardee_name", ""), r.get("description", ""))
            lines.append(f"* **{sub_name}** — {amt} from _{prime_name}_ ({dt}) · [Prime Award]({url}){tech}")
        if len(subawards) > 6:
            lines.append(
                f"* _Plus {len(subawards) - 6} more HI sub-awards ({len(subawards)} total = {_fmt_usd(sub_total)}) in_ [Subs CSV]({SUBAWARDS_CSV_URL})"
            )
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "last issue")
        known_subs = set(prev_state.get("subaward_keys", []))
        lines.append(f"### 2. New Local HI Sub-Awards (≥ $500K, Since Issue #{prev_num})")
        new_subs = [r for r in subawards if r.get("subaward_key") not in known_subs]
        if new_subs:
            for r in new_subs[:6]:
                sub_name = _clean_company(r.get("sub_awardee_name", ""))
                prime_name = _clean_company(r.get("prime_recipient_name", ""))
                amt = _fmt_usd(r.get("sub_award_amount", ""))
                dt = _short_ym(r.get("sub_award_date", ""))
                url = r.get("prime_usaspending_url") or SUBAWARDS_CSV_URL
                tech = _tech_flag(r.get("sub_awardee_name", ""), r.get("description", ""))
                lines.append(f"* 🆕 **{sub_name}** — {amt} from _{prime_name}_ ({dt}) · [Prime Award]({url}){tech}")
        else:
            lines.append(f"* No new ≥ $500K local sub-awards since Issue #{prev_num} ({prev_date}). ([Subs CSV]({SUBAWARDS_CSV_URL}))")

    lines.append("")

    # Section 3: SAM.gov Solicitations & Awards (Signal-Ranked)
    if is_baseline:
        lines.append("### 3. Active DoD Pipeline (SAM.gov High-Signal Bids & Notices)")
        sam_ranked = sorted(sam_opps, key=_sam_signal_score, reverse=True)
        shown = sam_ranked[:6]
        for r in shown:
            sol = f" (`{r['solicitation_number']}`)" if r.get("solicitation_number") else ""
            title = _truncate_clean(r.get("title") or "", 82)
            ntype = r.get("notice_type") or "Notice"
            amt = f" · **{_fmt_usd(r['award_amount'])}**" if r.get("award_amount") else ""
            tech = _tech_flag(r.get("title", ""), naics=r.get("naics_code", ""))
            lines.append(f"* **{title}**{sol} — {ntype}{amt} · [SAM.gov]({r.get('sam_url')}){tech}")
        remaining = max(len(sam_opps) - len(shown), 0)
        if remaining:
            lines.append(f"* _Plus {remaining} more active HI DoD notices in_ [SAM CSV]({SAM_CSV_URL})")
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "last issue")
        known_sam = set(prev_state.get("sam_ids", []))
        lines.append(f"### 3. New SAM.gov Bids & Award Notices (Since Issue #{prev_num})")
        new_sam = [r for r in sam_opps if r.get("notice_id") not in known_sam]
        sam_ranked = sorted(new_sam, key=_sam_signal_score, reverse=True)
        if sam_ranked:
            for r in sam_ranked[:6]:
                sol = f" (`{r['solicitation_number']}`)" if r.get("solicitation_number") else ""
                title = _truncate_clean(r.get("title") or "", 82)
                ntype = r.get("notice_type") or "Notice"
                amt = f" · **{_fmt_usd(r['award_amount'])}**" if r.get("award_amount") else ""
                tech = _tech_flag(r.get("title", ""), naics=r.get("naics_code", ""))
                lines.append(f"* 🆕 **{title}**{sol} — {ntype}{amt} · [SAM.gov]({r.get('sam_url')}){tech}")
            if len(new_sam) > 6:
                lines.append(f"* _Plus {len(new_sam) - 6} more new notices in_ [SAM CSV]({SAM_CSV_URL})")
        else:
            lines.append(f"* No new Hawaiʻi DoD notices on SAM.gov since Issue #{prev_num} ({prev_date}). ([SAM CSV]({SAM_CSV_URL}))")

    # Section 4: Advanced Manufacturing & Shipyard Partnerships (Non-Dollar Signals & Pilots)
    if adv_mfg_signals:
        lines.append("")
        if is_baseline:
            lines.append("### 4. Advanced Manufacturing & Shipyard Partnerships (Non-Dollar Signals & Pilots)")
            for r in adv_mfg_signals[:6]:
                lines.append(_format_adv_mfg_bullet(r, ADV_MFG_CSV_URL, is_new=False))
            if len(adv_mfg_signals) > 6:
                lines.append(f"* _Plus {len(adv_mfg_signals) - 6} more signals in_ [Adv Mfg CSV]({ADV_MFG_CSV_URL})")
        else:
            prev_num = prev_state["issue_number"]
            prev_date = prev_state.get("last_run_date", "last issue")
            known_adv_mfg = set(prev_state.get("adv_mfg_signal_ids", []))
            lines.append(f"### 4. Advanced Manufacturing & Shipyard Partnerships (Non-Dollar Signals & Pilots, Since Issue #{prev_num})")
            new_adv_mfg = [r for r in adv_mfg_signals if _adv_mfg_key(r) not in known_adv_mfg]
            if new_adv_mfg:
                for r in new_adv_mfg[:6]:
                    lines.append(_format_adv_mfg_bullet(r, ADV_MFG_CSV_URL, is_new=True))
                if len(new_adv_mfg) > 6:
                    lines.append(f"* _Plus {len(new_adv_mfg) - 6} more new signals in_ [Adv Mfg CSV]({ADV_MFG_CSV_URL})")
            else:
                lines.append(
                    f"* No new advanced manufacturing or shipyard partnership signals since Issue #{prev_num} ({prev_date}). ([Adv Mfg CSV]({ADV_MFG_CSV_URL}))"
                )

    lines.append("")
    lines.append("---")
    lines.append("")
    fy23_str = _fmt_usd(ttm_info["fy23_usd"]) if ttm_info.get("fy23_usd") else "$4.03B"
    fy24_str = _fmt_usd(ttm_info["fy24_usd"]) if ttm_info.get("fy24_usd") else "$5.76B"
    aor_note = (
        f"; {len(non_hi_aor_active)} off-island Pacific AOR/CONUS contracts ({_fmt_usd(non_hi_aor_total)}) excluded from HI backlog"
        if non_hi_aor_active else ""
    )
    lines.append(
        f"*Data: USAspending funding-agency DoD TTM mature thru {ttm_month} (110-day lag window; captures GSA 47QF; runs 10–15% above awarding-agency; "
        f"aggregate monthly TTM series cannot text-filter descriptions, ~3.5% Pacific AOR ceiling; "
        f"{len(expired_contracts)} expired closeouts filtered{aor_note}; monthly burn is an indicative run-rate, not cash outlay), "
        f"Sub-Awards (180d FSRS qualitative local-capture signal, not a macro total), SAM.gov API · "
        f"Benchmarks: OLDCC/DBEDT FY22 $3.24B & FY23 $3.63B (awarding-agency ties FY23 at $3.62B; FY21–FY22 awarding run 11–13% below OLDCC; "
        f"funding-agency FY23 {fy23_str} & FY24 {fy24_str}); "
        f"DBEDT local-prime range 44–55% (current TTM: {local_share_str}) · {today_str} · "
        f"[Primes CSV]({AWARDS_CSV_URL}) · [Subs CSV]({SUBAWARDS_CSV_URL}) · "
        f"[SAM CSV]({SAM_CSV_URL}) · [Monthly Series CSV]({MONTHLY_CSV_URL}) · "
        f"[Adv Mfg CSV]({ADV_MFG_CSV_URL})*"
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
    return "\n".join(lines) + "\n", new_state


def main():
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Generate cumulative dollar-first Slack brief.")
    parser.add_argument("--mode", choices=["auto", "delta", "baseline"], default="auto")
    parser.add_argument(
        "--out",
        default=str(repo_root / "outputs" / "weekly_slack_brief.md"),
        help="Output markdown path",
    )
    parser.add_argument(
        "--save-state",
        action="store_true",
        help="Save Issue snapshot to data/brief_state.json for next week's delta comparison",
    )
    args = parser.parse_args()

    brief_md, new_state = build_brief(repo_root, mode=args.mode)
    out_path = Path(args.out)
    atomic_write_text(out_path, brief_md)
    print(f"Generated Issue #{new_state['issue_number']} brief at {out_path}")

    if args.save_state:
        state_path = repo_root / "data" / "brief_state.json"
        atomic_write_text(state_path, json.dumps(new_state, indent=2) + "\n")
        print(f"Saved Issue #{new_state['issue_number']} state snapshot to {state_path}")
        snap_path = upsert_weekly_snapshot(repo_root, new_state)
        print(f"Upserted weekly snapshot row to {snap_path}")


if __name__ == "__main__":
    main()
