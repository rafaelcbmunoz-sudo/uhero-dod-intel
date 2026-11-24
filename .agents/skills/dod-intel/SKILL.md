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
  An IDIQ ceiling is a potential upper bound, not money spent.
- **Note the period of performance** (start date → end date) for every award.
- **Include a direct clickable link** (USAspending, SAM.gov, or source URL)
  for every item cited.

## Tone & Format

- Plain, concise economist prose suitable for a Slack channel.
- No hype, no AI clichés, no marketing language.
- End every digest with **2 quick questions** aimed at UHERO's
  Forecast team and Housing team.
