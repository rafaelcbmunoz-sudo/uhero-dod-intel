#!/usr/bin/env python3
"""
Generate a cumulative, dollar-focused weekly Slack brief for UHERO economists.

Issue #1 (Baseline): Full active prime portfolio (≥$10M listed + $1M–$10M rollup),
top local HI DoD sub-awards (≥$500K local retention), and high-signal SAM.gov bids.

Issue #2+ (Stacked Updates): Compares current CSV snapshots against
data/brief_state.json from the previous Issue, flagging only:
- 🆕 NEW prime awards (≥$1M), local sub-awards (≥$500K), and SAM.gov bids
- 📈 MODIFIED prime awards (changed obligated amount or end date)
- ⏹️ EXPIRED contracts that rolled off active monthly burn
- Week-over-week portfolio & burn-rate deltas
"""

import argparse
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

REPO_BLOB_BASE = "https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel/blob/main/data"
AWARDS_CSV_URL = f"{REPO_BLOB_BASE}/hawaii_dod_awards.csv"
SUBAWARDS_CSV_URL = f"{REPO_BLOB_BASE}/hawaii_dod_subawards.csv"
SAM_CSV_URL = f"{REPO_BLOB_BASE}/hawaii_sam_opps.csv"

HIGH_SIGNAL_KEYWORDS = (
    "macc", "milcon", "dry dock", "drydock", "waterfront", "munitions",
    "water", "construction", "dredg", "ota", "other transaction",
    "shipyard", "wharf", "pier", "egress", "flow meter",
)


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


def _fmt_millions(val: float | str) -> str:
    try:
        v = float(val)
        return f"${v / 1e6:.1f}M"
    except (ValueError, TypeError):
        return ""


def _fmt_signed_millions(delta: float) -> str:
    sign = "+" if delta >= 0 else "-"
    return f"{sign}${abs(delta) / 1e6:.1f}M"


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


def _clean_company(name: str) -> str:
    cleaned = (name or "").title()
    for suffix in (", Inc.", " Inc.", ", Inc", ", Llc.", ", Llc", " L.L.C.", " Llc", ", Corp.", " Corp.", ", Ltd.", " Ltd."):
        cleaned = cleaned.replace(suffix, "")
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


def build_state_snapshot(
    issue_num: int,
    today_str: str,
    awards: list[dict],
    subawards: list[dict],
    sam_opps: list[dict],
) -> dict:
    active_contracts = [
        r for r in awards
        if r.get("award_category") == "Contract" and r.get("status") == "Active"
    ]
    return {
        "issue_number": issue_num,
        "last_run_date": today_str,
        "active_contracts": len(active_contracts),
        "active_obligated_usd": round(sum(float(r.get("award_amount") or 0) for r in active_contracts), 2),
        "active_burn_usd": round(sum(float(r.get("est_monthly_burn_usd") or 0) for r in active_contracts), 2),
        "subawards_total_usd": round(sum(float(r.get("sub_award_amount") or 0) for r in subawards), 2),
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


def build_brief(repo_root: Path, mode: str = "auto") -> tuple[str, dict]:
    today = datetime.now()
    today_str = today.strftime("%Y-%m-%d")
    week_label = f"{(today - timedelta(days=6)).strftime('%b %d')}–{today.strftime('%b %d, %Y')}"

    awards = _load_csv(repo_root / "data" / "hawaii_dod_awards.csv")
    subawards = _load_csv(repo_root / "data" / "hawaii_dod_subawards.csv")
    sam_opps = _load_csv(repo_root / "data" / "hawaii_sam_opps.csv")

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
    active_obligated = sum(float(r.get("award_amount") or 0) for r in active_contracts)
    active_burn = sum(float(r.get("est_monthly_burn_usd") or 0) for r in active_contracts)
    sub_total = sum(float(r.get("sub_award_amount") or 0) for r in subawards)

    issue_num = 1 if is_baseline else prev_state["issue_number"] + 1
    lines: list[str] = []

    if is_baseline:
        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num} (Baseline)")
        lines.append(
            f"**Week of {week_label}** · **{len(active_contracts)} Active Primes** "
            f"({_fmt_millions(active_obligated)} obligated | ~{_fmt_burn(active_burn)} burn) · "
            f"**{len(subawards)} HI Sub-Awards** ({_fmt_millions(sub_total)}) · "
            f"[Primes CSV]({AWARDS_CSV_URL}) · [Subs CSV]({SUBAWARDS_CSV_URL}) · [SAM CSV]({SAM_CSV_URL})"
        )
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "prior run")
        d_count = len(active_contracts) - int(prev_state.get("active_contracts", 0))
        d_obl = active_obligated - float(prev_state.get("active_obligated_usd", 0))
        d_burn = active_burn - float(prev_state.get("active_burn_usd", 0))
        d_sub = sub_total - float(prev_state.get("subawards_total_usd", 0))
        cnt_delta = f" ({'+' if d_count >= 0 else ''}{d_count})" if d_count != 0 else ""

        lines.append(f"# 🏝️ UHERO DoD Intel — Issue #{issue_num} (Update vs. Issue #{prev_num})")
        lines.append(
            f"**Week of {week_label}** · vs. Issue #{prev_num} ({prev_date}): "
            f"**{len(active_contracts)} Active Primes{cnt_delta}** · "
            f"**{_fmt_millions(active_obligated)}** ({_fmt_signed_millions(d_obl)}) · "
            f"**~{_fmt_burn(active_burn)}** ({_fmt_signed_burn(d_burn)}) · "
            f"Subs **{_fmt_millions(sub_total)}** ({_fmt_signed_millions(d_sub)})"
        )

    lines.append("")
    lines.append("---")
    lines.append("")

    # Section 1: Prime DoD Awards (>= $1M)
    if is_baseline:
        lines.append("### 1. Active DoD Prime Contracts (≥ $1M)")
        major_active = [r for r in active_contracts if float(r.get("award_amount") or 0) >= 10_000_000]
        mid_active = [r for r in active_contracts if float(r.get("award_amount") or 0) < 10_000_000]

        for r in major_active:
            rec = _clean_company(r.get("recipient_name", ""))
            amt = _fmt_millions(r.get("award_amount", ""))
            burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
            pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
            lines.append(f"* **{rec}** — {amt} ({burn}) · {pop} · [USAspending]({r.get('usaspending_url')})")

        if mid_active:
            mid_obl = sum(float(r.get("award_amount") or 0) for r in mid_active)
            mid_burn = sum(float(r.get("est_monthly_burn_usd") or 0) for r in mid_active)
            lines.append(
                f"* _Plus **{len(mid_active)} active mid-tier contracts ($1M–$10M)** totaling **{_fmt_millions(mid_obl)}** "
                f"(**{_fmt_burn(mid_burn)}**) in_ [Primes CSV]({AWARDS_CSV_URL})"
            )
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "last issue")
        prev_awards = prev_state.get("awards", {})
        lines.append(f"### 1. Prime Contract Changes (≥ $1M, Since Issue #{prev_num})")

        award_deltas: list[str] = []
        for r in awards:
            aid = r.get("award_id", "")
            rec = _clean_company(r.get("recipient_name", ""))
            amt = float(r.get("award_amount") or 0)
            burn = _fmt_burn(r.get("est_monthly_burn_usd", ""))
            pop = f"thru {_short_ym(r.get('end_date', ''))}" if r.get("end_date") else ""
            url = r.get("usaspending_url", "")

            if aid not in prev_awards:
                if r.get("status") == "Active" or r.get("award_category") == "IDV":
                    burn_part = f" ({burn})" if burn else f" ({r.get('award_category', 'Award')})"
                    award_deltas.append(
                        f"* 🆕 **{rec}** — {_fmt_millions(amt)}{burn_part} · {pop} · [USAspending]({url})"
                    )
            else:
                old = prev_awards[aid]
                old_amt = float(old.get("award_amount") or 0)
                old_status = old.get("status", "")
                new_status = r.get("status", "")
                if old_status == "Active" and new_status != "Active":
                    award_deltas.append(
                        f"* ⏹️ **{rec}** — Expired ({pop}, removed from active burn) · [USAspending]({url})"
                    )
                elif abs(amt - old_amt) >= 1000 or r.get("end_date", "") != old.get("end_date", ""):
                    diff_m = _fmt_signed_millions(amt - old_amt)
                    award_deltas.append(
                        f"* 📈 **{rec}** — Modified ({diff_m} → {_fmt_millions(amt)}, {pop}) · [USAspending]({url})"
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
            amt = _fmt_millions(r.get("sub_award_amount", ""))
            dt = _short_ym(r.get("sub_award_date", ""))
            url = r.get("prime_usaspending_url") or AWARDS_CSV_URL
            lines.append(f"* **{sub_name}** — {amt} from _{prime_name}_ ({dt}) · [Prime Award]({url})")
        if len(subawards) > 6:
            lines.append(
                f"* _Plus {len(subawards) - 6} more HI sub-awards ({len(subawards)} total = {_fmt_millions(sub_total)}) in_ [Subs CSV]({SUBAWARDS_CSV_URL})"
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
                amt = _fmt_millions(r.get("sub_award_amount", ""))
                dt = _short_ym(r.get("sub_award_date", ""))
                url = r.get("prime_usaspending_url") or SUBAWARDS_CSV_URL
                lines.append(f"* 🆕 **{sub_name}** — {amt} from _{prime_name}_ ({dt}) · [Prime Award]({url})")
        else:
            lines.append(f"* No new ≥ $500K local sub-awards since Issue #{prev_num} ({prev_date}). ([Subs CSV]({SUBAWARDS_CSV_URL}))")

    lines.append("")

    # Section 3: SAM.gov Solicitations & Awards
    if is_baseline:
        lines.append("### 3. Active DoD Pipeline (SAM.gov Bids & Notices)")
        sam_pool = [r for r in sam_opps if _is_high_signal_sam(r)] or sam_opps
        shown = sam_pool[:6]
        for r in shown:
            sol = f" (`{r['solicitation_number']}`)" if r.get("solicitation_number") else ""
            title = (r.get("title") or "")[:85]
            ntype = r.get("notice_type") or "Notice"
            amt = f" · **{_fmt_millions(r['award_amount'])}**" if r.get("award_amount") else ""
            lines.append(f"* **{title}**{sol} — {ntype}{amt} · [SAM.gov]({r.get('sam_url')})")
        remaining = max(len(sam_opps) - len(shown), 0)
        if remaining:
            lines.append(f"* _Plus {remaining} more active HI DoD notices in_ [SAM CSV]({SAM_CSV_URL})")
    else:
        prev_num = prev_state["issue_number"]
        prev_date = prev_state.get("last_run_date", "last issue")
        known_sam = set(prev_state.get("sam_ids", []))
        lines.append(f"### 3. New SAM.gov Bids & Award Notices (Since Issue #{prev_num})")
        new_sam = [r for r in sam_opps if r.get("notice_id") not in known_sam]
        prioritized = [r for r in new_sam if _is_high_signal_sam(r)] or new_sam
        if prioritized:
            for r in prioritized[:6]:
                sol = f" (`{r['solicitation_number']}`)" if r.get("solicitation_number") else ""
                title = (r.get("title") or "")[:85]
                ntype = r.get("notice_type") or "Notice"
                amt = f" · **{_fmt_millions(r['award_amount'])}**" if r.get("award_amount") else ""
                lines.append(f"* 🆕 **{title}**{sol} — {ntype}{amt} · [SAM.gov]({r.get('sam_url')})")
            if len(new_sam) > 6:
                lines.append(f"* _Plus {len(new_sam) - 6} more new notices in_ [SAM CSV]({SAM_CSV_URL})")
        else:
            lines.append(f"* No new Hawaiʻi DoD notices on SAM.gov since Issue #{prev_num} ({prev_date}). ([SAM CSV]({SAM_CSV_URL}))")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        f"*Data: USAspending ({len(expired_contracts)} expired closeouts filtered; 90-day direct DoD lag vs. real-time 47QF GSA), "
        f"Sub-Awards (180d), SAM.gov API · {today_str} · "
        f"[Primes CSV]({AWARDS_CSV_URL}) · [Subs CSV]({SUBAWARDS_CSV_URL}) · [SAM CSV]({SAM_CSV_URL})*"
    )

    new_state = build_state_snapshot(issue_num, today_str, awards, subawards, sam_opps)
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


if __name__ == "__main__":
    main()
