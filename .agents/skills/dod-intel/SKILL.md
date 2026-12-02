---
name: dod-intel
description: >
  Track Hawaiʻi Department of Defense dollar contract obligations (≥ $1M primes,
  ≥ $500K local HI sub-awards), active monthly burn rates, and SAM.gov pre-award
  solicitations for UHERO macroeconomic forecasting.
---

# DoD Intel — Hawaiʻi Dollar-First Defense Forecasting Tracker

## Scope

This skill prioritizes **quantifiable dollar flows and economic impact** for UHERO forecasting:

1. **Hawaiʻi DoD Prime Contracts & IDVs (≥ $1M)** — separated into `Major (≥$10M)` and `Mid ($1M–$10M)`, with active monthly burn pacing (`est_monthly_burn_usd`).
2. **Local Hawaiʻi Sub-Awards (≥ $500K)** — tracks subcontracted dollars retained by Hawaiʻi-based firms (`recipient_locations = HI`), separating local economic impact from mainland prime leakage.
3. **Pre-Award & Same-Day Pipeline** — SAM.gov solicitations/award notices, Pentagon `defense.gov/News/Contracts/` releases (≥ $7.5M), and local MILCON dollar announcements (`poh.usace.army.mil`, `pacific.navfac.navy.mil`).
4. **Advanced Manufacturing & Shipyard Partnerships (Qualitative Signals)** — non-dollar / pilot / MOU / industry-day signals tracked in `data/hawaii_adv_mfg_signals.csv` (`Additive/3D Printing`, `Robotics/Autonomous`, `Shipyard Modernization`, `Workforce/IBAS`, `Industrial Base/R&D`), surfaced in **Section 4** without altering the 4 deterministic dollar CSVs or econometric metrics.

## Data Lag & Coverage Rule

- **USAspending.gov Reporting Dynamics**: Direct military branch commands (Army, Navy, Air Force) carry up to a **90-day statutory reporting delay** on USAspending.gov, whereas GSA-awarded (`47QF`) DoD-funded contracts appear via near-real-time commercial FPDS feeds.
- **Closing the 90-Day Blind Spot**: Always pair USAspending primes and sub-awards with `scripts/fetch_sam_opportunities.py` (SAM.gov Opportunities v2 API) and targeted searches on `defense.gov/News/Contracts/` and local USACE/NAVFAC MILCON releases.

## Weekly Workflow (3 Steps)

### Step 1 — Run Dollar-First Data Fetchers & Build Stacked Issue

```bash
python3 scripts/run_pipeline.py
```

*(Runs `fetch_monthly_series.py`, `fetch_usaspending.py`, `fetch_subawards.py`, and `fetch_sam_opportunities.py` concurrently, then runs `generate_delta_brief.py --mode auto --save-state`. Individual scripts can still be run standalone.)*

- `data/hawaii_dod_monthly_series.csv`: 5+ year monthly HI DoD net obligations, rolling TTM, local-prime share, and 110-day calendar lag-window flag.
- `data/hawaii_dod_awards.csv`: Primes ≥ $1M tagged by `tier` (`Major ≥$10M` vs. `Mid $1M–$10M`), `status` (`Active` vs. `Expired/Closeout Mod`), `recipient_state`, and `is_local_prime`.
- `data/hawaii_dod_subawards.csv`: DoD sub-awards ≥ $500K paid to Hawaiʻi-based subcontractors.
- `data/hawaii_sam_opps.csv`: Active HI DoD opportunities from SAM.gov (`https://sam.gov/opp/{noticeId}/view`).
- `data/hawaii_adv_mfg_signals.csv`: Qualitative Hawaiʻi shipyard & advanced manufacturing signals (pilots, MOUs, workforce/IBAS hubs, industry days) for Section 4—kept strictly separate from the 4 deterministic dollar CSVs.
- `data/weekly_snapshots.csv`: 1-row-per-week historical summary table upserted on `--save-state`.
- `data/brief_state.json`: Persistent Issue counter & snapshot so **Issue #1** gives the full baseline and **Issue #2+** stacks cleanly on top of the previous Issue (`vs. Issue #N-1`).

### Step 2 — Check Firewall-Protected & OSINT Sources

#### Section 1 OSINT (Dollar Awards Only)
Use web search to check for any **past-7-day Hawaiʻi dollar contract awards (≥ $1M)** not yet reflected in USAspending, and stage verified canonical links in `data/manual_awards.json` (rendered with `🆕` in Section 1):

| # | Source | What to extract (Dollar-Focused Only for Section 1) |
|---|---|---|
| 1 | [defense.gov/News/Contracts/](https://www.defense.gov/News/Contracts/) | Daily Pentagon contract announcements mentioning Hawaiʻi ($7.5M+) with contract ceiling/amount and completion date |
| 2 | [poh.usace.army.mil](https://www.poh.usace.army.mil) & [pacific.navfac.navy.mil](https://pacific.navfac.navy.mil) | Local MILCON / infrastructure contract award values and timelines |

*(Exclude qualitative news or unquantified PR stories from **Section 1** and from the 4 dollar CSVs.)*

#### Section 4 OSINT Checklist (Qualitative Adv Mfg & Shipyard Partnerships)
Check past-7-day Hawaiʻi advanced manufacturing, robotics, shipyard modernization, and workforce/IBAS announcements (press releases, MOUs, pilots, industry days) and append deduplicated rows (`signal_id` or `canonical_url`) with verified `200 OK` links to `data/hawaii_adv_mfg_signals.csv`:

| # | Source | Focus Areas |
|---|---|---|
| 1 | `navsea.navy.mil` | PHNSY & IMF, SIOP, The Forge, shipyard additive/modernization |
| 2 | `dvidshub.net` | JBPHH, PHNSY, USINDOPACOM advanced manufacturing & autonomous demos |
| 3 | `diu.mil` & `blueforgealliance.com` | Hawaiʻi additive manufacturing, robotics, and maritime industrial-base pilots |
| 4 | `hawaii.edu/news` | UH Mānoa engineering, HonCC IBAS training hub, ARL-UH defense tech |
| 5 | `cochawaii.org` & `kuihao.org` | Chamber of Commerce Hawaiʻi, MACRO, Kuʻi Hao shipyard workforce pipelines |
| 6 | SAM.gov Special Notices / RFIs | Non-award market research & industry days (e.g., Pacific Greenfield Initiative) |

Valid `tech_domain` values: `Additive/3D Printing`, `Robotics/Autonomous`, `Shipyard Modernization`, `Workforce/IBAS`, `Industrial Base/R&D`.

### Step 3 — Post Concise Digest to Slack

```bash
python3 scripts/post_to_slack.py
```

- Converts `outputs/weekly_slack_brief.md` into Slack Block Kit sections with direct links to `hawaii_dod_awards.csv`, `hawaii_dod_subawards.csv`, and `hawaii_sam_opps.csv`.

## Economic Rules

- **Always separate IDIQ max ceiling from actual obligated dollars.** Tag `award_category` explicitly (`Contract` vs. `IDV`), leaving `est_monthly_burn_usd` blank for IDVs.
- **Filter Expired/Closeout Mods from Active Burn:** Only `Active` contracts (`end_date >= today`) appear in active monthly burn totals.
- **Track Local Retention via Sub-Awards:** Always distinguish prime obligations (which may go to mainland firms) from sub-awards retained by Hawaiʻi-based entities.
- **Include a direct clickable canonical link** (`200 OK`) for every item cited.

## Issue #1 Overview vs. Stacked Weekly Updates

- **Issue #1 (Baseline):** Full active overview of Hawaiʻi DoD prime contracts, local sub-awards, active SAM.gov solicitations, and top 6 qualitative Advanced Manufacturing & Shipyard Partnership signals (Section 4).
- **Issue #2+ (Stacked Updates):** Compares directly against `data/brief_state.json` from the prior Issue (`Update vs. Issue #N-1`), reporting portfolio deltas (`Active`, `Obligated`, `Burn/mo`, `Subs`), flagging `🆕`/`📈`/`⏹️` changes in Sections 1–3, and surfacing newly observed Section 4 qualitative signals (`🆕`).

## Tone & Format

- Keep the Slack message ultra-concise and scannable at first glance (1-line header with portfolio totals & CSV links, short 1-line bullets, muted footer).
- Plain, concise economist prose—no hype, no AI clichés, no unsolicited questions.
