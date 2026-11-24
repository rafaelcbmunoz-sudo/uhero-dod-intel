---
name: dod-intel
description: >
  Track Hawaiʻi Department of Defense procurement (≥ $10 M) and
  Hawaiʻi DoD Advanced Manufacturing / 3D-printing / robotics partnerships.
  Produces a weekly Slack digest for UHERO economists.
---

# DoD Intel — Hawaiʻi Procurement & Advanced Manufacturing Tracker

## Scope

This skill covers **two domains only**:

1. **Hawaiʻi DoD Contract Awards ≥ $10 M** — contracts, IDVs (IDIQ/BPA/BOA),
   and task orders placed in or benefiting Hawaiʻi.
2. **Hawaiʻi DoD Advanced Manufacturing Partnerships** — 3D printing, robotics,
   digital manufacturing, and related university/industry collaborations
   (e.g., The Forge, Pacific Greenfield, PHNSY iLab/STARR, HonCC IBAS).

Everything outside these two lanes is out of scope.

## Data Lag & Coverage Rule

- **USAspending.gov Statutory Delay**: USAspending.gov carries up to a **90-day statutory DoD reporting delay** for procurement actions. It serves as our clean, auditable accounting backbone (matching the Hawaiʻi Funding Project `usa_spending.hi`), but it cannot reflect same-day transactions.
- **Closing the 90-Day Blind Spot**: To bridge this reporting gap and capture active pre-award bids, **always pair the CSV pull with targeted queries** on:
  - **[defense.gov/News/Contracts/](https://www.defense.gov/News/Contracts/)**: Same-day official announcements for defense awards exceeding $7.5M.
  - **[sam.gov](https://sam.gov)**: Active solicitations, RFPs, pre-solicitation notices, and sources sought.
- **SAM.gov Search Constraint & v0.2 Roadmap**: Note that SAM.gov is heavily JavaScript-rendered and dynamic, making raw web search challenging. A free script using the official **SAM.gov Opportunities API** is planned as our **v0.2 upgrade** for deterministic, automated pre-award tracking.

## Weekly Workflow (2 Steps)

### Step 1 — Pull Official Award Data

```bash
python3 scripts/fetch_usaspending.py
```

This queries the **USAspending.gov** public REST API for recent DoD contracts
and IDVs with place of performance = Hawaiʻi, award ≥ $10 M.
Output: `data/hawaii_dod_awards.csv`.

### Step 2 — Search 5 Primary Sources (Past 30 Days)

Search **only** these official sites for new bids and Advanced Manufacturing
partnership news relevant to Hawaiʻi:

| # | Source | What to look for |
|---|--------|------------------|
| 1 | [sam.gov](https://sam.gov) | Active solicitations, pre-sols, RFIs for Hawaiʻi DoD work |
| 2 | [defense.gov/News/Contracts/](https://www.defense.gov/News/Contracts/) | Daily contract announcements mentioning Hawaiʻi |
| 3 | [dvidshub.net](https://www.dvidshub.net) | INDOPACOM / Pacific Fleet advanced-manufacturing stories |
| 4 | [hawaii.edu/news](https://www.hawaii.edu/news/) | UH partnerships with DoD on manufacturing, robotics, STEM |
| 5 | [htdc.org](https://www.htdc.org) | HTDC programs: The Forge, tech accelerators, defense-tech |

Combine the CSV data with search results to produce
`outputs/weekly_slack_brief.md`.

## Economic Rules

- **Always separate IDIQ max ceiling from actual obligated dollars.**
  An IDIQ ceiling is a potential upper bound, not money spent. Tag `award_category` explicitly (`Contract` vs. `IDV`).
- **Compute Estimated Monthly Burn Only for Contracts**: Calculate `est_monthly_burn_usd` strictly for firm contracts (`round(award_amount / max(months_between(start_date, end_date), 1), 2)`). Leave blank for IDVs.
- **Note the period of performance** (start date → end date) for every award.
- **Include a direct clickable link** (USAspending, SAM.gov, or source URL)
  for every item cited.

## Issue #1 Overview vs. Weekly Delta Rule

- **Issue #1 (Week 1 Baseline):** Provide a complete baseline overview of active Hawaiʻi DoD awards (≥ $10M), active solicitations, and advanced manufacturing initiatives.
- **Issue #2+ (Subsequent Weeks — Delta Only):** Show **only what is new** since the previous brief and flag new items (`🆕 NEW`):
  - **Awards:** Report only rows in `data/hawaii_dod_awards.csv` where `first_observed` is from the current 7-day cycle (or where `award_amount`/`end_date` changed). If none, state `No new ≥ $10M awards this week` in one line alongside the current active total and monthly burn.
  - **Solicitations & Adv. Mfg:** Report only new bids or releases from the past 7 days.

## Tone & Format

- Keep the Slack message simple, scannable, and easy to read at first glance (1-line **At a Glance** headline at the top, tight bullets/table, direct links).
- Plain, concise economist prose suitable for a Slack channel.
- No hype, no AI clichés, no generic questions.
- Deliver verified data, burn rates, and timeline facts directly; let the economists draw their own analytical conclusions.
