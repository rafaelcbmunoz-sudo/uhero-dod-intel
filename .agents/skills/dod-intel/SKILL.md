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

### Step 1 — Run Dollar-First Data Fetchers & Build Brief + Findings

```bash
python3 scripts/run_pipeline.py                # Safe dry-run by default (no Slack post, no state/archive write)
python3 scripts/run_pipeline.py --save-state   # Live Monday step: fetch, generate brief+findings, save state & data/archive/
```

*(Runs `fetch_monthly_series.py`, `fetch_usaspending.py`, `fetch_subawards.py`, and `fetch_sam_opportunities.py` concurrently, then runs `generate_delta_brief.py`. Individual scripts can still be run standalone.)*

- `METHODOLOGY.md`: Static rules, caveats, 110-day calendar lag, `PSC Z1`/`Z2` sectoring, SAM `is_major_signal` filter, and OLDCC/DBEDT benchmarks.
- `data/hawaii_dod_monthly_series.csv`: 5+ year monthly HI DoD net obligations, rolling TTM, local-prime share, and 110-day calendar lag-window flag.
- `data/hawaii_dod_awards.csv`: Primes ≥ $1M tagged by `tier` (`Major ≥$10M` vs. `Mid $1M–$10M`), `status` (`Active` vs. `Expired/Closeout Mod`), `recipient_state`, and `is_local_prime`.
- `data/hawaii_dod_subawards.csv`: DoD sub-awards ≥ $500K paid to Hawaiʻi-based subcontractors.
- `data/hawaii_sam_opps.csv`: Open HI DoD opportunities from SAM.gov (`https://sam.gov/opp/{noticeId}/view`); gated by `is_major_signal` for Slack Section 3.
- `data/hawaii_adv_mfg_signals.csv`: Qualitative Hawaiʻi shipyard & advanced manufacturing signals (pilots, MOUs, workforce/IBAS hubs, industry days) for Section 4—kept strictly separate from the 4 deterministic dollar CSVs.
- `data/archive/{primes,subs,sam,monthly,adv_mfg}/`: 52-week rolling uncompressed CSV snapshots written ONLY when `save_state=True`.
- `data/weekly_snapshots.csv`: 1-row-per-week historical summary table upserted on `--save-state`.
- `data/brief_state.json`: Persistent Issue counter & snapshot for stacked delta comparisons.
- `outputs/weekly_slack_brief.md`: Condensed Slack alert (1-line executive pulse, direct CSV headers, 5-bullet cap + rollup, 1-line expired summary, collapsed empty sections, slim footer).
- `outputs/weekly_findings/YYYY-MM-DD_findings.md`: Full weekly data & narrative breakdown (mature TTM, sector table, top 10 active primes, full deltas, sub-awards, open major SAM notices, Section 4 signals).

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
| 7 | `htdc.org` | HTDC / Innovate Hawaiʻi (Hawaiʻi's NIST Manufacturing Extension Partnership center) |

- **Relevance Gate (`htdc.org` & Section 4 Broadly):** Only log items that connect **local Hawaiʻi firms/manufacturers** to **DoD / Navy / PHNSY / shipyard / defense** pilots, MOUs, or supply-chain partnerships involving **advanced manufacturing, 3D printing/additive, robotics, or prototyping**—skip general small-business grants or non-defense manufacturing news.
- Valid `tech_domain` values: `Additive/3D Printing`, `Robotics/Autonomous`, `Shipyard Modernization`, `Workforce/IBAS`, `Industrial Base/R&D`.

#### Section 3 MILCON Magnitude Check (FAR 36.204 Brackets)
For any newly flagged open `[MILCON]` (`NAICS 23*`) solicitation in `data/hawaii_sam_opps.csv` whose `est_magnitude` is blank, inspect its public `https://sam.gov/opp/{notice_id}/view` page (or web-search the `solicitation_number`; do **not** make extra `api.sam.gov` quota calls) to extract the official FAR 36.204 magnitude bracket (e.g., `$10M–$25M`) and record it in `est_magnitude`. Leave blank if not explicitly stated—never estimate or guess.

### Step 3 — Commit & Push to GitHub, Then Post Concise Digest to Slack

On live Monday runs, always persist state/archives and push updated files to `origin/main` **before** posting to Slack so `[Detailed Breakdown]`, `[Methodology]`, and all CSV links resolve with `200 OK` (never 404):

```bash
# 1. Generate brief + findings + persist brief_state.json / data/archive/ (without posting yet)
python3 scripts/run_pipeline.py --save-state               # Or --skip-fetch --save-state after Step 2 OSINT updates

# 2. Verify/refine ## Key Takeaways in outputs/weekly_findings/YYYY-MM-DD_findings.md

# 3. Commit and push to origin/main BEFORE posting to Slack
git add data/ outputs/
git commit -m "chore: weekly DoD intel snapshot ($(date +%Y-%m-%d))"
git push origin main

# 4. Post to Slack (enforces Monday HST guardrail)
python3 scripts/post_to_slack.py                           # Mondays (HST)
python3 scripts/post_to_slack.py --force-post              # Non-Monday override
```

- `post_to_slack.py` converts `outputs/weekly_slack_brief.md` into Slack Block Kit blocks, linking to `[Detailed Breakdown]` (`outputs/weekly_findings/YYYY-MM-DD_findings.md`), section CSVs, and `METHODOLOGY.md`.
- **Refresh `## Key Takeaways`:** After merging any Step 2 OSINT additions (Section 1 `manual_awards.json` or Section 4 `hawaii_adv_mfg_signals.csv`) and regenerating via `generate_delta_brief.py`, verify/refine the 3–5 bullet `## Key Takeaways` block at the top of `outputs/weekly_findings/YYYY-MM-DD_findings.md` before committing so it cleanly synthesizes TTM direction, top weekly prime movers, local sub-award capture, and SAM/Adv Mfg signals alongside the deterministic tables.

## Economic Rules

- **Always separate IDIQ max ceiling from actual obligated dollars.** Tag `award_category` explicitly (`Contract` vs. `IDV`), leaving `est_monthly_burn_usd` blank for IDVs.
- **Filter Expired/Closeout Mods from Active Burn:** Only `Active` contracts (`end_date >= today`) appear in active monthly burn totals.
- **Track Local Retention via Sub-Awards:** Always distinguish prime obligations (which may go to mainland firms) from sub-awards retained by Hawaiʻi-based entities.
- **Include a direct clickable canonical link** (`200 OK`) for every item cited.

## Concise Slack Alert vs. Weekly Findings Report

- **Slack Alert (`outputs/weekly_slack_brief.md`):** 1-line executive pulse linking to `outputs/weekly_findings/YYYY-MM-DD_findings.md`, section headers linked once directly to GitHub CSVs (`Primes`, `Subs`, `SAM`, `Adv Mfg`) with inline deltas, **5-bullet cap + rollup** (Section 1 ranked by weekly dollar impact with `Expired/Closeout Mod` rows excluded from active bullets), 1-line expired summary (no individual `⏹️` bullets), empty sections collapsed into a single plain muted line, and a slim footer (`[Methodology]` + `[Data Folder]`). No `"Update vs. Issue #N"` or `"Since Issue #N"` boilerplate.
- **Findings Report (`outputs/weekly_findings/YYYY-MM-DD_findings.md`):** Starts with `## Key Takeaways` (3–5 economist-ready bullets summarizing TTM trajectory, biggest prime movers, local sub-awards, and SAM/Adv Mfg signals), followed by pure weekly data tables (TTM summary, sector breakdown table, top 10 active primes, full deltas, sub-awards, deduplicated open major SAM notices, Section 4 signals), with static rules separated into `METHODOLOGY.md`.

## Tone & Format

- Keep the Slack message ultra-concise and scannable at first glance (1-line header with portfolio totals & CSV links, short 1-line bullets, muted footer).
- Plain, concise economist prose—no hype, no AI clichés, no unsolicited questions.
