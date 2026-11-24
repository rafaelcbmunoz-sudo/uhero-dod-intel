---
name: dod-intel
description: >
  Track Hawaiʻi Department of Defense procurement (≥ $10 M), SAM.gov bids,
  and Hawaiʻi DoD Advanced Manufacturing / 3D-printing / robotics partnerships.
  Produces a concise weekly Slack Block Kit digest for UHERO economists.
---

# DoD Intel — Hawaiʻi Procurement & Advanced Manufacturing Tracker

## Scope

This skill covers **two domains only**:

1. **Hawaiʻi DoD Contract Awards & Solicitations** — active DoD contracts and IDVs (≥ $10 M) placed in or benefiting Hawaiʻi, plus active SAM.gov pre-award solicitations.
2. **Hawaiʻi DoD Advanced Manufacturing Partnerships** — 3D printing, robotics, digital manufacturing, and workforce/university collaborations (e.g., *The Forge*, PHNSY iLab/STARR, HonCC IBAS, UH Mānoa).

Everything outside these two lanes is out of scope.

## Data Lag & Coverage Rule

- **USAspending.gov Reporting Dynamics**: Direct military branch commands (Army, Navy, Air Force) carry up to a **90-day statutory reporting delay** on USAspending.gov, whereas GSA-awarded (`47QF`) DoD-funded contracts appear via near-real-time commercial FPDS feeds.
- **Closing the 90-Day Blind Spot**: Always pair the USAspending pull with `scripts/fetch_sam_opportunities.py` (SAM.gov Opportunities v2 API, single call `limit=100`), `scripts/fetch_adv_mfg_feeds.py` (UH News WP JSON + DVIDS RSS), and targeted searches on `defense.gov/News/Contracts/` and `htdc.org` (which block automated scripts with `403`).

## Weekly Workflow (3 Steps)

### Step 1 — Run Deterministic Data Fetchers

```bash
python3 scripts/fetch_usaspending.py
python3 scripts/fetch_sam_opportunities.py
python3 scripts/fetch_adv_mfg_feeds.py
python3 scripts/generate_delta_brief.py --mode delta --days 7
```

- `data/hawaii_dod_awards.csv`: Tags `status` (`Active` vs. `Expired/Closeout Mod`), separates `Contract` vs. `IDV`, computes `est_monthly_burn_usd` strictly on `Active` contracts, and preserves `first_observed` / `last_observed`.
- `data/hawaii_sam_opps.csv`: Active HI DoD opportunities from SAM.gov (`https://sam.gov/opp/{noticeId}/view`).
- `data/hawaii_adv_mfg_news.csv`: Hawaiʻi DoD + advanced manufacturing releases from UH News & DVIDS.

### Step 2 — Check Firewall-Protected Official Sources (Past 7 Days)

Use web search to check the two official primary sources that block automated scripts (`403`), and merge any relevant past-7-day Hawaiʻi items into `outputs/weekly_slack_brief.md` (with `🆕` flags and verified canonical URLs):

| # | Source | What to look for |
|---|--------|------------------|
| 1 | [defense.gov/News/Contracts/](https://www.defense.gov/News/Contracts/) | Daily contract announcements mentioning Hawaiʻi ($7.5M+) |
| 2 | [htdc.org](https://www.htdc.org) | HTDC programs: *The Forge*, Innovate Hawaiʻi, defense-tech |

### Step 3 — Post Concise Digest to Slack

```bash
python3 scripts/post_to_slack.py
```

- Converts `outputs/weekly_slack_brief.md` into Slack Block Kit sections with direct links to all 3 GitHub CSVs (`hawaii_dod_awards.csv`, `hawaii_sam_opps.csv`, `hawaii_adv_mfg_news.csv`).

## Economic Rules

- **Always separate IDIQ max ceiling from actual obligated dollars.** Tag `award_category` explicitly (`Contract` vs. `IDV`), leaving `est_monthly_burn_usd` blank for IDVs.
- **Filter Expired/Closeout Mods from Active Burn:** Only `Active` contracts (`end_date >= today`) appear in active monthly burn totals and Issue #1's active table.
- **Include a direct clickable canonical link** (`200 OK`, never generic homepages or `/opp/search` SPA errors) for every item cited.

## Issue #1 Overview vs. Weekly Delta Rule

- **Issue #1 (Week 1 Baseline):** Complete baseline overview of active Hawaiʻi DoD awards (≥ $10M), active solicitations, and advanced manufacturing initiatives.
- **Issue #2+ (Subsequent Weeks — Delta Only):** Show **only what is new** since the previous brief and flag new items (`🆕`):
  - **Awards:** Report only `Active` / `IDV` rows where `first_observed` is from the past 7 days (or where `award_amount`/`end_date` changed). If none, state `No new ≥ $10M awards observed` in one line alongside the current active count, obligated total, and monthly burn.
  - **Solicitations & Adv. Mfg:** Report only new past-7-day items, linking to the full CSVs on GitHub.

## Tone & Format

- Keep the Slack message ultra-concise and scannable at first glance (1-line summary header with CSV links, short 1-line bullets, muted footer).
- Plain, concise economist prose—no hype, no AI clichés, no unsolicited questions.
