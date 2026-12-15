# UHERO DoD Intel — Methodology, Caveats & Data Rules

This document centralizes the static economic rules, data caveats, classification logic, and external benchmarks for `uhero-dod-intel`, keeping weekly Slack alerts and `outputs/weekly_findings/` focused strictly on current data and weekly changes.

---

## 1. Data Sources & Portfolio Scope

- **Prime Contracts & IDVs (`data/hawaii_dod_awards.csv`):** Queries USAspending.gov (`spending_by_award`) for **Department of Defense (funding top-tier)** awards with `place_of_performance = HI` over a **3-year (`1095`-day) lookback window**:
  - **Contracts (`A`, `B`, `C`, `D`):** Filtered to `>= $1,000,000` (`Major >= $10M`, `Mid $1M–$10M`).
  - **IDVs (`IDV_A`–`IDV_E`):** Tracked separately under `award_category = "IDV"` with blank monthly burn (`est_monthly_burn_usd`), preventing multi-year IDIQ ordering ceilings from inflating obligated cash-flow estimates.
  - **Active vs. Closeout Filtering:** Awards with `end_date >= today` are tagged `Active`; historical contracts (`end_date < today`) reappearing due to closeout modifications or de-obligations are tagged `Expired/Closeout Mod` with blank monthly burn.
  - **3-Year Lookback Truncation:** `spending_by_award` filters by action/transaction date (`LOOKBACK_DAYS = 1095`), so a 5-year contract fully obligated before the 3-year window with no recent modifications will not enter `hawaii_dod_awards.csv` (though once observed, CSV merging preserves active rows).
  - **No Double-Counting Rule:** **Sub-awards must never be added to prime totals** (a Hawaiʻi prime subcontracting to a Hawaiʻi sub is already counted in the prime portfolio), and **IDV ceilings are never summed with Delivery Orders (`C`/`D`)** issued under them. Manual OSINT IDIQ/IDV ceilings displayed in Section 1 bullets are likewise excluded from Section 1 obligated dollar totals and active backlog.
  - **Scope Continuity:** `lookback_days` (`1095`) is persisted in `data/brief_state.json`, and `generate_delta_brief.py` logs a note if the lookback window changes between runs.

- **Monthly Time Series (`data/hawaii_dod_monthly_series.csv`):** Queries USAspending `spending_over_time` from FY2021 (`2020-10-01`) through today with **no $1M floor**, computing rolling 12-month (TTM) net obligations, YoY %, and local-prime share (`recipient_locations = HI`).

- **Local Hawaiʻi Sub-Awards (`data/hawaii_dod_subawards.csv`):** Queries USAspending FSRS sub-awards `>= $500,000` where the sub-recipient is located in Hawaiʻi (`recipient_locations = HI`).
  - **FSRS Reporting Caveats:** Prime contractors report sub-awards `>= $30K` to FSRS on a monthly cycle. Brief counts and totals filter to a **trailing 180-day window** (`sub_award_date >= today - 180d`) while retaining full history in the CSV. Sub-award totals represent a **qualitative local-capture signal**, not a comprehensive macroeconomic total.

- **SAM.gov Pre-Award Pipeline (`data/hawaii_sam_opps.csv`):** Queries `api.sam.gov/opportunities/v2/search` (`state=HI`, past 30 days, `limit=100`, capped at `MAX_PAGES = 3` to protect the 10 req/day basic quota) for `DEPT OF DEFENSE` notices. All historical rows remain in the CSV; brief counts and displays filter to **open notices** (`response_deadline >= today` or blank).

- **Advanced Manufacturing & Shipyard Partnerships (`data/hawaii_adv_mfg_signals.csv`):** Separate qualitative OSINT feed tracking non-dollar pilots, MOUs, workforce/IBAS hubs, and industry days (`Additive/3D Printing`, `Robotics/Autonomous`, `Shipyard Modernization`, `Workforce/IBAS`, `Industrial Base/R&D`). Kept strictly separate from the 4 deterministic dollar CSVs.

---

## 2. Reporting Lags & Benchmarks

### 110-Day Calendar Lag Rule
- Direct military branch commands (Army, Navy, Air Force) carry up to a **90-day statutory reporting delay** on USAspending.gov, whereas GSA-assisted (`47QF`) DoD-funded contracts appear via near-real-time FPDS feeds.
- `fetch_monthly_series.py` applies a **calendar-day lag rule** (`LAG_DAYS = 110`): any month whose calendar month-end is fewer than `110` days before `today` is flagged `is_lag_window = True`. Unlike a fixed month-index count, partial current months do not prematurely flip a lagging month to mature (e.g., on Dec 1, Aug–Dec remain masked and mature TTM holds thru July).

### Funding vs. Awarding Agency Spread & OLDCC/DBEDT Benchmarks
- The headline monthly series uses **Funding-agency DoD** to capture GSA `47QF` assisted-acquisition task orders. Funding-agency obligations run **~10–15% above Awarding-agency** totals.
- **OLDCC / DBEDT Reconciliation Benchmarks:**
  - **FY2021:** OLDCC/DBEDT `$2.61B` (Awarding-agency runs `-10.8%`).
  - **FY2022:** OLDCC/DBEDT `$3.24B` (Awarding-agency runs `-12.8%`).
  - **FY2023:** OLDCC/DBEDT `$3.63B` (Awarding-agency ties at `$3.62B`; Funding-agency `$4.03B`).
  - *Note:* The FY2021–FY2022 gap (`-10.8%` / `-12.8%`) versus the FY2023 tie reflects OLDCC's historical reporting scope and late-FY2023 revision alignment rather than a pipeline break.
- **DBEDT Local-Prime Share Range:** Historically **44–55%** of Hawaiʻi DoD prime obligations go to Hawaiʻi-headquartered primes.

---

## 3. Classification, Exclusions & Burn-Rate Rules

### Sector Classification (`classify_sector`)
1. **Explicit Utilities / Base Ops Override:** `PSC S201/S205/S208/S216` and utility/custodial/waste/commissary keywords route to `[Base Ops]`.
2. **Deterministic NAICS / PSC Rules:**
   - `NAICS 23*`, `PSC C*` (A&E construction/facilities design), `PSC Y*`, and `PSC Z2*` (repair/alteration of real property) -> `[MILCON]`.
   - `PSC Z1*` (routine building maintenance) -> `[Base Ops]` unless `NAICS` starts with `23`.
   - `NAICS 541310/541320/541340/541350/541360/541370` (A&E/surveying/drafting) -> `[MILCON]`.
   - `NAICS 541330` (Engineering Services) -> `[MILCON]` when paired with NAVFAC/USACE/facilities/construction signals (`PSC C*`/`Y*`/`Z*` or MILCON/facilities/NAVFAC/USACE keywords), `[Ship Repair]` for ship/PHNSY/dry dock signals, and `[R&D/Tech]` otherwise.
   - `NAICS 336611` or `PSC J019/J999/19*` -> `[Ship Repair]`.
   - `NAICS 5415*` or `PSC D*` -> `[IT/Cyber]`.
   - `NAICS 5417*` or `PSC A*` -> `[R&D/Tech]`.
   - `NAICS 5416*` or `PSC R4*` -> `[Consulting]`.
3. **Keyword Fallbacks:** Checked in priority order (`[R&D/Tech]` -> `[MILCON]` -> `[Ship Repair]` -> `[IT/Cyber]` -> `[Consulting]` -> `[Base Ops]`). Bare `"infrastructure"` is intentionally excluded from the `[MILCON]` keyword list so IT/network infrastructure contracts (e.g., GDIT) are not misclassified as MILCON.

### Off-Island Pacific AOR Exclusion & Monthly Ceiling
- Contracts administered out of Hawaiʻi whose descriptions specify work exclusively outside Hawaiʻi (e.g., Guam, Andersen AFB, Kwajalein Atoll, Mariana Islands, Okinawa, Yokosuka, CONUS) without Hawaiʻi site markers are flagged `is_pacific_aor_non_hi = True` and **excluded** from active HI prime counts, active HI backlog, and Section 1 delta bullets.
- **Aggregate Monthly Ceiling & Multi-Location Bias:** USAspending's `spending_over_time` endpoint aggregates by state without text-filtering award descriptions, so the monthly TTM series cannot exclude off-island Pacific AOR contracts (~**3.5% upper-bound ceiling**). Conversely, region-wide INDOPACOM contracts listing *both* Hawaiʻi and off-island sites (e.g., Guam or Okinawa) remain included at 100% of award value, creating a known slight upward bias.

### Monthly Burn-Rate Disclaimer
- `est_monthly_burn_usd = award_amount / months_between(start_date, end_date)` is computed **strictly on `Active` `Contract` rows with valid `start_date` and `end_date`**, using USAspending's **Current End Date** (`"End Date"`, not Potential End Date with unexercised options) and flooring durations `< 1` month (including `start_date == end_date`) at `1.0` month. Missing or unparseable dates return blank (`""`) rather than falling back to `1` month.
- Burn rates represent an **indicative linear run-rate** over the period of performance, not actual monthly Treasury cash outlays.

---

### Section 1 Weekly Impact Ranking & Closeout Exclusion
- In Slack Section 1 (`outputs/weekly_slack_brief.md`), `Expired/Closeout Mod` rows (`end_date < today`) are excluded from active prime bullets and active deltas. Newly expired active contracts are summarized only in the collapsed 1-line expired summary (`X contracts expired ($Y.YM removed from active burn)`).
- Top-5 Slack bullets in Section 1 are ranked by **weekly dollar impact** (`award_amount` for new active awards, `abs(delta_usd)` for active contract modifications), ensuring large new awards and material modifications surface ahead of small administrative adjustments on legacy contracts.

---

## 4. SAM.gov Deduplication & Major Signal Filter (`is_major_signal`)

All open Hawaiʻi DoD notices are retained in `data/hawaii_sam_opps.csv` (and `fetch_sam_opportunities.py` logs a `stderr` warning whenever `totalRecords > 300`, e.g., during FY-end surges). For Slack Section 3 and `outputs/weekly_findings/`, notices are first filtered to **open pre-award notices** (excluding `Award Notice` and `Cancelled` notice types even when `response_deadline` is blank), **deduplicated by non-blank `solicitation_number`** (keeping the most recently posted `noticeId`), and then gated by `is_major_signal`:
- **Hard-Exclude:**
  - `SPMYM4*` DLA Maritime supply quotes.
  - `Q`-series / SAP quotes (`-Q-` or `\d{2}Q...`) unless `NAICS` starts with `23` or equals `336611`.
  - `Q`-series notices containing parts/consumables/services keywords (`valve`, `coveralls`, `grit`, `gasket`, `keynote`, `workshop`, `custodial`, `refuse`), even if tagged `NAICS 336611`.
  - `Sale of Surplus` property notices.
  - Off-island Guam / Palau / Australia / Pacific AOR notices (`is_pacific_aor_non_hi`).
- **Require Gate (generic `Sources Sought` / `Presolicitation` do NOT pass unconditionally):**
  - `award_amount >= $1,000,000`, **OR**
  - `NAICS 23*`, `336611`, or `5417*`, **OR**
  - Explicit major-program / industrial-base signals (`OTA` / `Other Transaction`, `MILCON` / `MCON` / `dry dock` / `shipyard` / `PHNSY` / `SIOP` / `submarine` / `design-build` / `MACC` / `waterfront` / `wharf` / `pier`, or `Adv Mfg` / `Pacific Greenfield` keywords — allowing blank-NAICS / blank-solicitation OTA and industrial-base forecasts to pass while filtering out standalone equipment/parts inquiries).

---

## 5. Archiving & Safe Posting Guardrails

- **Weekly CSV Archiving (`data/archive/`):** Only when `save_state=True` (never on dry-run), `run_pipeline.py` writes uncompressed `YYYY-MM-DD_*.csv` snapshots under `primes/`, `subs/`, `sam/`, `monthly/`, and `adv_mfg/` with a **52-week rolling retention cap** per subfolder.
- **Safe-by-Default Dry-Run & Monday Guardrail:** `run_pipeline.py` defaults to dry-run (`save_state=False`, no Slack post, no archiving). Passing `--post` on any non-Monday (HST) aborts unless `--force-post` is explicitly provided.
