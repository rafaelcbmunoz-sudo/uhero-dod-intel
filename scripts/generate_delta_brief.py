#!/usr/bin/env python3
"""
Generate a cumulative, dollar-focused weekly Slack brief for UHERO economists.

Issue #1 (Baseline): Full active prime portfolio (≥$10M listed + $1M–$10M rollup)
with 2-word sector tags, top local HI DoD sub-awards (≥$500K), and signal-ranked
SAM.gov bids.

Issue #2+ (Stacked Updates): Compares current CSV snapshots against
data/brief_state.json from the previous Issue, flagging only changes.
"""

import argparse
import csv
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_GITHUB_REPO_URL = "https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel"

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


def _load_env_var(repo_root: Path, key: str, default: str = "") -> str:
    val = os.environ.get(key, "").strip()
    if val:
        return val
    env_path = repo_root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return default


def _get_csv_urls(repo_root: Path) -> tuple[str, str, str, str]:
    repo_url = _load_env_var(repo_root, "GITHUB_REPO_URL", DEFAULT_GITHUB_REPO_URL).rstrip("/")
    base = f"{repo_url}/blob/main/data"
    return (
        f"{base}/hawaii_dod_awards.csv",
        f"{base}/hawaii_dod_subawards.csv",
        f"{base}/hawaii_sam_opps.csv",
        f"{base}/hawaii_dod_monthly_series.csv",
    )


def _load_latest_mature_ttm(repo_root: Path) -> dict:
    """Read latest mature (non-lag-window) TTM row and FY23/FY24 totals from monthly series CSV."""
    rows = _load_csv(repo_root / "data" / "hawaii_dod_monthly_series.csv")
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


def _load_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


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


def build_state_snapshot(
    issue_num: int,
    today_str: str,
    awards: list[dict],
    subawards: list[dict],
    sam_opps: list[dict],
    ttm_info: dict,
) -> dict:
    active_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") == "Active"
    ]
    active_backlog = round(sum(float(r.get("award_amount") or 0) for r in active_contracts), 2)
    return {
        "issue_number": issue_num,
        "last_run_date": today_str,
        "ttm_mature_end_month": ttm_info.get("month", ""),
        "ttm_net_obligations_usd": round(ttm_info.get("ttm_net_usd", 0.0), 2),
        "ttm_local_prime_share_pct": round(ttm_info.get("ttm_local_share_pct", 0.0), 2),
        "active_contracts": len(active_contracts),
        "active_backlog_usd": active_backlog,
        "active_obligated_usd": active_backlog,
        "subawards_total_usd": round(sum(float(r.get("sub_award_amount") or 0) for r in subawards), 2),
        "sam_opps_count": len(sam_opps),
        "awards": {
            r["award_id"]: {
                "status": r.get("status", ""),
                "award_amount": float(r.get("award_amount") or 0),
                "end_date": r.get("end_date", ""),
            }
            for r in awards if r.get("award_id")
        },
        "subaward_keys": [r["subaward_key"] for r in subawards if r.get("subaward_key")],
        "sam_ids": [r["notice_id"] for r in sam_opps if r.get("notice_id")],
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
    existing = _load_csv(snap_path)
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
    with open(snap_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=SNAPSHOT_COLUMNS)
        writer.writeheader()
        for r in sorted_rows:
            writer.writerow({col: r.get(col, "") for col in SNAPSHOT_COLUMNS})
    return snap_path


def build_brief(repo_root: Path, mode: str = "auto") -> tuple[str, dict]:
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    week_label = f"{(today - timedelta(days=6)).strftime('%b %d')}–{today.strftime('%b %d, %Y')}"
    AWARDS_CSV_URL, SUBAWARDS_CSV_URL, SAM_CSV_URL, MONTHLY_CSV_URL = _get_csv_urls(repo_root)

    awards = _load_csv(repo_root / "data" / "hawaii_dod_awards.csv")
    subawards = _load_csv(repo_root / "data" / "hawaii_dod_subawards.csv")
    sam_opps = _load_csv(repo_root / "data" / "hawaii_sam_opps.csv")
    ttm_info = _load_latest_mature_ttm(repo_root)

    state_path = repo_root / "data" / "brief_state.json"
    prev_state = None if mode == "baseline" else _load_state(state_path)
    is_baseline = prev_state is None or mode == "baseline"

    active_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") == "Active"
    ]
    expired_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") != "Active"
    ]
    active_backlog = sum(float(r.get("award_amount") or 0) for r in active_contracts)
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
            f"**TTM Net Obligations: {ttm_usd_str}** ({yoy_str}, mature thru {ttm_month}) · "
            f"**Local-Prime Share: {local_share_str}** · "
            f"**{len(active_contracts)} Active Primes** ({_fmt_usd(active_backlog)} active multi-year backlog) · "
            f"**{len(subawards)} HI Sub-Awards** ({_fmt_usd(sub_total)}) · "
            f"[Primes CSV]({AWARDS_CSV_URL}) · [Subs CSV]({SUBAWARDS_CSV_URL}) · "
            f"[SAM CSV]({SAM_CSV_URL}) · [Monthly Series CSV]({MONTHLY_CSV_URL})"
        )
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "prior run")
        d_count = len(active_contracts) - int(prev_state.get("active_contracts", 0))
        prev_backlog = float(prev_state.get("active_backlog_usd", prev_state.get("active_obligated_usd", 0)))
        d_obl = active_backlog - prev_backlog
        d_sub = sub_total - float(prev_state.get("subawards_total_usd", 0))
        cnt_delta = f" ({'+' if d_count >= 0 else ''}{d_count})" if d_count != 0 else ""

        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num} (Update vs. Issue #{prev_num})")
        lines.append(
            f"**Week of {week_label}** · "
            f"**TTM Net Obligations: {ttm_usd_str}** ({yoy_str}, mature thru {ttm_month}) · "
            f"**Local-Prime Share: {local_share_str}** · "
            f"vs. Issue #{prev_num} ({prev_date}): "
            f"**{len(active_contracts)} Active Primes{cnt_delta}** ({_fmt_usd(active_backlog)} active multi-year backlog, {_fmt_signed_usd(d_obl)}) · "
            f"Subs **{_fmt_usd(sub_total)}** ({_fmt_signed_usd(d_sub)})"
        )

    lines.append("")
    lines.append("---")
    lines.append("")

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
            pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
            tech = _tech_flag(r.get("description", ""), r.get("recipient_name", ""), include_milcon=False)
            lines.append(f"* **{rec}** {tag} — {amt} ({burn}) · {pop} · [USAspending]({r.get('usaspending_url')}){tech}")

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
            aid = r.get("award_id", "")
            rec = _clean_company(r.get("recipient_name", ""))
            tag = r.get("sector_tag") or "[Base Ops]"
            amt = float(r.get("award_amount") or 0)
            burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
            pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
            url = r.get("usaspending_url", "")
            tech = _tech_flag(r.get("description", ""), r.get("recipient_name", ""), include_milcon=False)

            if aid not in prev_awards:
                if r.get("status") == "Active" or r.get("award_category") == "IDV":
                    burn_part = f" ({burn})" if burn else f" ({r.get('award_category', 'Award')})"
                    award_deltas.append(
                        f"* 🆕 **{rec}** {tag} — {_fmt_usd(amt)}{burn_part} · {pop} · [USAspending]({url}){tech}"
                    )
            else:
                old = prev_awards[aid]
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

        if award_deltas:
            lines.extend(award_deltas)
        else:
            lines.append(f"* No new ≥ $1M awards, modifications, or expirations since Issue #{prev_num} ({prev_date}).")

    lines.append("")

    # Section 2: Local HI Sub-Awards (>= $500K, Local Retention)
    if is_baseline:
        lines.append("### 2. Local HI Sub-Awards (≥ $500K Retained In-State)")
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

    lines.append("")
    lines.append("### 4. Forecast & Housing Watch")
    lines.append(
        "* **Construction Labor & Housing Pressure:** How much of the active MILCON/Ship Repair backlog "
        "(led by Dry Dock 3 at $3.07B) is drawing mainland specialty labor into Oʻahu rental/housing markets vs. local trades?"
    )
    lines.append(
        f"* **Obligation Pacing vs. Macroeconomic Cycle:** With mature TTM net obligations at {ttm_usd_str} ({yoy_str}), "
        "does the pullback from FY24–FY25 peaks signal slower DoD contract outlays in 2027, or merely timing lumpiness ahead of new MCON awards?"
    )
    lines.append("")
    lines.append("---")
    lines.append("")
    fy23_str = _fmt_usd(ttm_info["fy23_usd"]) if ttm_info.get("fy23_usd") else "$4.03B"
    fy24_str = _fmt_usd(ttm_info["fy24_usd"]) if ttm_info.get("fy24_usd") else "$5.76B"
    lines.append(
        f"*Data: USAspending TTM mature thru {ttm_month} (90-day direct DoD lag vs. real-time 47QF GSA; "
        f"{len(expired_contracts)} expired closeouts filtered), Sub-Awards (180d), SAM.gov API · "
        f"Benchmarks: OLDCC/MACRO FY23 ({fy23_str} funding vs. ~$3.2B awarding benchmark) & FY24 ({fy24_str} funding); "
        f"DBEDT local-prime range 44–55% (current TTM: {local_share_str}) · {today_str} · "
        f"[Primes CSV]({AWARDS_CSV_URL}) · [Subs CSV]({SUBAWARDS_CSV_URL}) · "
        f"[SAM CSV]({SAM_CSV_URL}) · [Monthly Series CSV]({MONTHLY_CSV_URL})*"
    )

    new_state = build_state_snapshot(issue_num, today_str, awards, subawards, sam_opps, ttm_info)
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
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(brief_md, encoding="utf-8")
    print(f"Generated Issue #{new_state['issue_number']} brief at {out_path}")

    if args.save_state:
        state_path = repo_root / "data" / "brief_state.json"
        state_path.write_text(json.dumps(new_state, indent=2) + "\n", encoding="utf-8")
        print(f"Saved Issue #{new_state['issue_number']} state snapshot to {state_path}")
        snap_path = upsert_weekly_snapshot(repo_root, new_state)
        print(f"Upserted weekly snapshot row to {snap_path}")


if __name__ == "__main__":
    main()
