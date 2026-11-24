#!/usr/bin/env python3
"""
Generate a concise weekly Slack brief from tracked CSV datasets.

Supports:
- --mode delta (default): Flags newly observed awards, SAM.gov bids, and Adv Mfg news
  from the past 7 days alongside live active portfolio totals.
- --mode baseline: Renders full active portfolio overview.
"""

import argparse
import csv
from datetime import datetime, timedelta
from pathlib import Path

REPO_BLOB_BASE = "https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel/blob/main/data"
AWARDS_CSV_URL = f"{REPO_BLOB_BASE}/hawaii_dod_awards.csv"
SAM_CSV_URL = f"{REPO_BLOB_BASE}/hawaii_sam_opps.csv"
NEWS_CSV_URL = f"{REPO_BLOB_BASE}/hawaii_adv_mfg_news.csv"

HIGH_SIGNAL_KEYWORDS = (
    "macc", "milcon", "dry dock", "drydock", "waterfront", "munitions",
    "water", "construction", "dredg", "ota", "other transaction",
    "shipyard", "3d", "additive", "manufacturing", "robotics", "wharf", "pier",
)


def _load_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, "r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _fmt_millions(val_str: str) -> str:
    try:
        v = float(val_str)
        return f"${v / 1e6:.1f}M"
    except (ValueError, TypeError):
        return ""


def _fmt_burn(val_str: str) -> str:
    try:
        v = float(val_str)
        return f"${v / 1e6:.2f}M/mo"
    except (ValueError, TypeError):
        return ""


def _short_ym(date_str: str) -> str:
    if len(date_str) >= 7:
        y, m = date_str[:4], date_str[5:7]
        return f"{m}/{y}"
    return date_str


def _is_high_signal_sam(row: dict) -> bool:
    title = (row.get("title") or "").lower()
    naics = (row.get("naics_code") or "").strip()
    ntype = (row.get("notice_type") or "").lower()
    amt = row.get("award_amount") or ""
    if amt:
        try:
            if float(amt) >= 1_000_000:
                return True
        except ValueError:
            pass
    if naics.startswith("23") or naics == "541330":
        return True
    if "award" in ntype or "presolicitation" in ntype:
        return True
    return any(kw in title for kw in HIGH_SIGNAL_KEYWORDS)


def build_brief(repo_root: Path, mode: str = "delta", days: int = 7) -> str:
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    cutoff_str = (today - timedelta(days=days)).strftime("%Y-%m-%d")
    week_label = f"{(today - timedelta(days=6)).strftime('%b %d')}–{today.strftime('%b %d, %Y')}"

    awards = _load_csv(repo_root / "data" / "hawaii_dod_awards.csv")
    sam_opps = _load_csv(repo_root / "data" / "hawaii_sam_opps.csv")
    adv_news = _load_csv(repo_root / "data" / "hawaii_adv_mfg_news.csv")

    active_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") == "Active"
    ]
    expired_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") != "Active"
    ]
    active_obligated = sum(float(r.get("award_amount") or 0) for r in active_contracts)
    active_burn = sum(float(r.get("est_monthly_burn_usd") or 0) for r in active_contracts)

    lines: list[str] = []
    if mode == "baseline":
        lines.append("# 🏝️ UHERO DoD Intel — Weekly Baseline")
    else:
        lines.append("# 🏝️ UHERO DoD Intel — Weekly Update")

    lines.append(
        f"**Week of {week_label}** · **{len(active_contracts)} Active Contracts** "
        f"(${active_obligated / 1e6:.1f}M obligated | ~${active_burn / 1e6:.1f}M/mo burn) · "
        f"[Awards CSV]({AWARDS_CSV_URL}) · [SAM CSV]({SAM_CSV_URL})"
    )
    lines.append("")
    lines.append("---")
    lines.append("")

    # Section 1: Awards
    if mode == "baseline":
        lines.append("### 1. Active Awards (≥ $10M)")
        target_awards = active_contracts
    else:
        lines.append("### 1. New DoD Awards (≥ $10M, Past 7 Days)")
        target_awards = [
            r for r in awards
            if (r.get("first_observed") or "") >= cutoff_str
            and (r.get("status") == "Active" or r.get("award_category") == "IDV")
        ]

    if target_awards:
        for r in target_awards:
            rec = (r.get("recipient_name") or "").title().replace(", Inc.", "").replace(" Llc", "")
            amt = _fmt_millions(r.get("award_amount", ""))
            burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
            burn_part = f" ({burn})" if burn else f" ({r.get('award_category', 'Award')})"
            pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
            prefix = "🆕 " if mode == "delta" else ""
            lines.append(f"* {prefix}**{rec}** — {amt}{burn_part} · {pop} · [USAspending]({r.get('usaspending_url')})")
    else:
        lines.append(
            f"* No new ≥ $10M Hawaiʻi DoD awards observed since {cutoff_str}. "
            f"Active portfolio: **{len(active_contracts)} contracts** (${active_obligated / 1e6:.1f}M obligated, ~${active_burn / 1e6:.1f}M/mo burn)."
        )

    lines.append("")

    # Section 2: SAM.gov Solicitations
    if mode == "baseline":
        lines.append("### 2. Active DoD Solicitations (SAM.gov)")
        sam_pool = [r for r in sam_opps if _is_high_signal_sam(r)]
    else:
        lines.append(f"### 2. New DoD Bids & Notices (SAM.gov, Past {days} Days)")
        recent_sam = [
            r for r in sam_opps
            if (r.get("posted_date") or "") >= cutoff_str
        ]
        sam_pool = [r for r in recent_sam if _is_high_signal_sam(r)] or recent_sam

    if sam_pool:
        for r in sam_pool[:6]:
            sol = f" (`{r['solicitation_number']}`)" if r.get("solicitation_number") else ""
            title = (r.get("title") or "")[:95]
            ntype = r.get("notice_type") or "Notice"
            is_new = (r.get("posted_date") or "") >= cutoff_str and mode == "delta"
            prefix = "🆕 " if is_new else ""
            amt = f" · {_fmt_millions(r['award_amount'])}" if r.get("award_amount") else ""
            lines.append(f"* {prefix}**{title}**{sol} — {ntype}{amt} · [SAM.gov]({r.get('sam_url')})")
        if len(sam_opps) > 6:
            lines.append(f"* _Plus {len(sam_opps) - 6} additional active HI DoD notices in_ [SAM.gov CSV]({SAM_CSV_URL})")
    else:
        lines.append(f"* No new high-signal SAM.gov DoD notices since {cutoff_str}. ([SAM.gov CSV]({SAM_CSV_URL}))")

    lines.append("")

    # Section 3: Adv. Manufacturing & Robotics
    lines.append("### 3. Adv. Manufacturing & Robotics Watch")
    if mode == "baseline":
        news_pool = adv_news[:5]
    else:
        news_pool = [
            r for r in adv_news
            if (r.get("published_date") or "") >= cutoff_str
        ][:5]

    if news_pool:
        for r in news_pool:
            prefix = "🆕 " if mode == "delta" else ""
            lines.append(
                f"* {prefix}**{r.get('title')}** ({r.get('published_date')}) · [{r.get('source')}]({r.get('url')})"
            )
    else:
        lines.append(f"* No new Adv. Mfg / robotics releases on UH News or DVIDS since {cutoff_str}. ([News CSV]({NEWS_CSV_URL}))")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        f"*Data: USAspending (90-day DoD lag; 47QF GSA real-time; {len(expired_contracts)} expired closeouts filtered), "
        f"SAM.gov API, UH News & DVIDS · Updated {today_str} · "
        f"[Awards CSV]({AWARDS_CSV_URL}) · [SAM CSV]({SAM_CSV_URL}) · [News CSV]({NEWS_CSV_URL})*"
    )
    return "\n".join(lines) + "\n"


def main():
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Generate concise weekly Slack brief.")
    parser.add_argument("--mode", choices=["delta", "baseline"], default="delta")
    parser.add_argument("--days", type=int, default=7, help="Delta lookback days (default: 7)")
    parser.add_argument(
        "--out",
        default=str(repo_root / "outputs" / "weekly_slack_brief.md"),
        help="Output markdown path",
    )
    args = parser.parse_args()

    brief_md = build_brief(repo_root, mode=args.mode, days=args.days)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(brief_md, encoding="utf-8")
    print(f"Generated {args.mode} brief at {out_path}")


if __name__ == "__main__":
    main()
