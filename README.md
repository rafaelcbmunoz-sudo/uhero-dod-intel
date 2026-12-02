# UHERO DoD Intel (`uhero-dod-intel`)

> **Hawaiʻi Department of Defense Dollar Procurement & Forecasting Intelligence Tracker**  
> Built for the University of Hawaiʻi Economic Research Organization (UHERO). Streamlined to run locally on a weekly schedule via **Google Antigravity Automation** and compatible with **Claude Code**.

---

## 🎯 Project Mission

Department of Defense (DoD) spending is one of the three primary pillars of the Hawaiʻi state economy alongside tourism and local construction. However, federal procurement data is frequently misread in economic forecasting:
1. **IDIQ ceilings are confused with immediate stimulus**: Multi-year Indefinite Delivery/Indefinite Quantity (IDIQ) maximums represent ordering capacity across 5–10 years, not obligated cash flow.
2. **Closeout modifications distort active spending**: Expired contracts from prior years often reappear in federal feeds due to administrative closeouts or de-obligations, inflating apparent monthly run-rates if not filtered.
3. **Mainland prime awards mask local retention**: Large prime awards to mainland contractors overstate local GDP impact unless tracked alongside subcontracted dollars flowing directly to Hawaiʻi-based firms.

`uhero-dod-intel` delivers a concise weekly dollar-focused intelligence brief to UHERO's `#dod-intel` Slack channel covering:
- **Active DoD Prime Contracts & IDVs (≥ $1M)** in Hawaiʻi (`Major ≥$10M` + `Mid $1M–$10M`) with deterministic monthly burn pacing.
- **Local Hawaiʻi Sub-Awards (≥ $500K)** retained by Hawaiʻi-based companies (`recipient_locations = HI`).
- **Pre-Award DoD Solicitations & MILCON Awards** via the SAM.gov Opportunities v2 API, `defense.gov/News/Contracts/`, and USACE/NAVFAC Pacific releases.
- **Section 4: Advanced Manufacturing & Shipyard Partnerships** — separate qualitative feed (`data/hawaii_adv_mfg_signals.csv`) tracking non-dollar Hawaiʻi shipyard/defense pilots, MOUs, workforce/IBAS hubs, and industry days without altering the 4 deterministic dollar CSVs.

---

## 📁 Repository Structure

```text
uhero-dod-intel/
├── .agents/
│   └── skills/
│       └── dod-intel/
│           └── SKILL.md                 # Antigravity skill specification & stacked Issue rules
├── .claude-plugin/
│   └── plugin.json                      # Claude Code plugin manifest
├── skills/
│   └── dod-intel -> ../.agents/skills/dod-intel  # Symlink for Claude Code skill discovery
├── scripts/
│   ├── common.py                      # Shared HTTPS, retry/backoff, atomic I/O & Slack sanitization
│   ├── run_pipeline.py                # Concurrent pipeline orchestrator (fetchers -> brief -> Slack)
│   ├── fetch_monthly_series.py        # 5+ yr monthly DoD net obligations, TTM & OLDCC/DBEDT check
│   ├── fetch_usaspending.py             # USAspending.gov prime awards (≥ $1M), burn rate & local-prime flag
│   ├── fetch_subawards.py               # USAspending.gov HI sub-awards (≥ $500K local retention)
│   ├── fetch_sam_opportunities.py       # SAM.gov Opportunities v2 API extractor (HI DoD)
│   ├── generate_delta_brief.py          # Cumulative state-backed Issue #1 / Issue #2+ generator
│   └── post_to_slack.py                 # Slack Block Kit webhook poster
├── tests/
│   └── test_dod_intel.py              # Unit tests for common, fetchers, brief & Slack formatting
├── data/
│   ├── hawaii_dod_monthly_series.csv    # Monthly HI DoD net obligations, TTM & local-prime share
│   ├── hawaii_dod_awards.csv            # DoD prime awards (≥ $1M) with tier, status & local-prime flag
│   ├── hawaii_dod_subawards.csv         # DoD sub-awards (≥ $500K) paid to HI firms
│   ├── hawaii_sam_opps.csv              # Active HI DoD SAM.gov solicitations & notices
│   ├── hawaii_adv_mfg_signals.csv       # Qualitative Adv Mfg & shipyard partnership signals (Section 4)
│   ├── weekly_snapshots.csv             # Lightweight 1-row-per-week historical summary table
│   └── brief_state.json                 # Weekly snapshot state for stacked Issue #N comparisons
├── outputs/
│   └── weekly_slack_brief.md            # Concise weekly brief (Issue #1 baseline / Issue #2+ delta)
├── .env.example                         # Template for SLACK_WEBHOOK_URL & SAM_API_KEY (.env is gitignored)
├── .gitignore                           # Excludes .env, .venv, *.html, and OS files
└── README.md                            # Project documentation
```

---

## ⚙️ How the Streamlined Pipeline Works

```mermaid
flowchart LR
    A[USAspending Primes ≥$1M] -->|fetch_usaspending.py| D[(hawaii_dod_awards.csv)]
    B[USAspending HI Subs ≥$500K] -->|fetch_subawards.py| E[(hawaii_dod_subawards.csv)]
    C[SAM.gov v2 API] -->|fetch_sam_opportunities.py| F[(hawaii_sam_opps.csv)]
    D --> G[generate_delta_brief.py]
    E --> G
    F --> G
    S[(brief_state.json)] <--> G
    H[Antigravity Web Search\ndefense.gov, USACE, NAVFAC] --> G
    G --> I[outputs/weekly_slack_brief.md]
    I -->|post_to_slack.py| J[UHERO Slack #dod-intel]
```

### Stage 1: Dollar-First Ingestion & Deduplication
- **`scripts/fetch_monthly_series.py`**: Queries USAspending `spending_over_time` from FY2021 (`2020-10-01`) through today (no \$1M floor) across funding, local-prime, and awarding DoD filters. Writes `data/hawaii_dod_monthly_series.csv` with rolling TTM net obligations, TTM local-prime share, and **110-day calendar lag-window** flags (masking any month whose calendar month-end is fewer than 110 days before today), and prints an OLDCC/MACRO & DBEDT reconciliation table.
- **`scripts/fetch_usaspending.py`**: Queries `Contract` (`A–D`) and `IDV` (`IDV_A–E`) groups separately for DoD funding in Hawaiʻi (`HI`) ≥ $1M over a **3-year (`1095`-day) lookback window** (capturing delayed direct Navy/Army/MILCON awards alongside real-time GSA `47QF` task orders). Tags `tier` (`Major ≥$10M` vs. `Mid $1M–$10M`), `sector_tag`, `status` (`Active` vs. `Expired/Closeout Mod`), `recipient_state`, `is_local_prime`, and computes `est_monthly_burn_usd` strictly on `Active` contracts with valid start/end dates.
- **`scripts/fetch_subawards.py`**: Queries USAspending sub-awards ≥ $500K where the sub-recipient is located in Hawaiʻi (`recipient_locations = HI`), capturing local economic retention from mainland or local primes.
- **`scripts/fetch_sam_opportunities.py`**: Queries `api.sam.gov/opportunities/v2/search` (`state=HI`, past 30 days, `limit=100`, capped at `MAX_PAGES = 3`) for `DEPT OF DEFENSE` notices with canonical `https://sam.gov/opp/{noticeId}/view` links.

### Stage 2: Stacked Issue Generation (`Issue #1` → `Issue #2+`)
- **`scripts/generate_delta_brief.py`**: Leads with mature TTM net obligations and local-prime share from `data/hawaii_dod_monthly_series.csv`, pairs them with active multi-year backlog and sub-award retention (Sections 1–3), and appends **Section 4: Advanced Manufacturing & Shipyard Partnerships** from `data/hawaii_adv_mfg_signals.csv` (`adv_mfg_signal_ids` tracked in `data/brief_state.json`, keeping the 4 deterministic dollar CSVs untouched). Uses `data/brief_state.json` so **Issue #1** provides the baseline while **Issue #2+** stacks cleanly (`Update vs. Issue #N-1`). When run with `--save-state`, upserts a 1-row summary into `data/weekly_snapshots.csv`.
- **Antigravity Agent OSINT**:
  - **Section 1 (Dollar Awards Only)**: Checks `defense.gov/News/Contracts/` ($7.5M+ daily awards), `poh.usace.army.mil`, and `pacific.navfac.navy.mil` for past-7-day dollar-quantified Hawaiʻi MILCON releases.
  - **Section 4 (Qualitative Adv Mfg & Shipyard Signals)**: Checks `navsea.navy.mil`, `dvidshub.net`, `diu.mil`, `blueforgealliance.com`, `hawaii.edu/news`, `cochawaii.org`, `kuihao.org`, and SAM.gov Special Notices/RFIs for pilots, MOUs, IBAS hubs, and industry days, appending deduplicated canonical-URL rows to `data/hawaii_adv_mfg_signals.csv`.

### Stage 3: Slack Block Kit Delivery
- **`scripts/post_to_slack.py`**: Formats `outputs/weekly_slack_brief.md` into clean Slack Block Kit sections (header, dividers, compact 1-line bullets, muted footer, `unfurl_links: false`) with direct links to all 5 GitHub CSVs (`Primes CSV`, `Subs CSV`, `SAM CSV`, `Monthly Series CSV`, `Adv Mfg CSV`).

---

## 🤖 Antigravity Automation & Claude Code

### Automated Weekly Runs (Google Antigravity)
- Configured as a scheduled local Antigravity Automation (**`UHERO DoD Intel Weekly Brief`**, Mondays at 11:00 AM HST) driven by `.agents/skills/dod-intel/SKILL.md`.
- Interactive runs can be triggered anytime in Antigravity by prompting:
  > *"Run our weekly Hawaiʻi DoD intel brief"*

### Claude Code
Uses `.claude-plugin/plugin.json` and the `skills/dod-intel` symlink. Load locally with:
```bash
claude --plugin-dir .
```

---

## ⚠️ Known Data Caveats

- **110-Day Calendar Lag Rule vs. Real-Time GSA Feeds**: Direct military branch commands (Army, Navy, Air Force) carry up to a 90-day statutory reporting delay on USAspending.gov, whereas GSA-awarded (`47QF`) DoD-funded contracts appear via near-real-time commercial FPDS feeds. `fetch_monthly_series.py` masks any month whose calendar month-end is fewer than `110` days before today (`is_lag_window = True`), while `fetch_sam_opportunities.py` and `defense.gov/News/Contracts/` bridge the reporting lag.
- **Active vs. Closeout Filtering & IDV Separation**: Historical contracts (`end_date < today`) reappearing due to administrative closeouts or de-obligations are tagged `Expired/Closeout Mod` with blank monthly burn (`est_monthly_burn_usd`). IDIQ master ordering ceilings are separated under `award_category: "IDV"` with blank monthly burn.
- **Sub-Award Reporting Lag**: Prime contractors report sub-awards ≥ $30K to FSRS (fed into USAspending) on a monthly cycle, so brief sub-award counts and totals reflect a trailing 180-day local retention window (`sub_award_date >= today - 180d`) while retaining full CSV history.
- **SAM.gov Quota & Local Schedule Dependency**: Basic SAM.gov public API keys are capped at 10 requests/day (`fetch_sam_opportunities.py` is capped at `MAX_PAGES = 3`, typically 1 request per run). Because the Antigravity Scheduled Automation runs on your Mac, your device must be powered on and awake Mondays at 11:00 AM HST.

---

## 🚀 Quickstart

```bash
git clone https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel.git
cd uhero-dod-intel
python3 -m venv .venv
source .venv/bin/activate
pip install certifi
cp .env.example .env
# Add your SLACK_WEBHOOK_URL and SAM_API_KEY to .env
```

### Run Manually
```bash
# Recommended: run all 4 fetchers concurrently + generate brief + preview Slack JSON
python3 scripts/run_pipeline.py --dry-run
python3 scripts/run_pipeline.py --post       # Post live to Slack

# Or run stages individually:
python3 scripts/fetch_monthly_series.py
python3 scripts/fetch_usaspending.py
python3 scripts/fetch_subawards.py
python3 scripts/fetch_sam_opportunities.py
python3 scripts/generate_delta_brief.py --mode auto --save-state
python3 scripts/post_to_slack.py --dry-run   # Preview Slack Block Kit JSON
python3 scripts/post_to_slack.py             # Post live to Slack
```

---

## 📄 Proprietary Notice & Authorship
Created and maintained by **Rafael Munoz** for internal use by the **University of Hawaiʻi Economic Research Organization (UHERO)**.  
© 2026 Rafael Munoz / UHERO. All rights reserved. Proprietary — intended exclusively for internal UHERO use; not licensed for public distribution or external reuse.
