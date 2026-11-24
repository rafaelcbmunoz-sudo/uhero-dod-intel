# UHERO DoD Intel — Build Notes
*Claudeathon MVP · November 23, 2026 · Author: Rafael Munoz*

---

## Verified Row Counts (SQLite · `data/uhero_dod_intel.db`)

| Table | Rows | Description |
|---|---|---|
| `hi_trans_mv` | **1,111** | Historical DoD Hawaii FY2023–FY2026 (deduplicated from 2,574 raw records) |
| `forward_procurement` | **25** | Active FY2026 DoD contracts ≥$5M in Hawaii |
| `adv_mfg_partnerships` | **74** | Hawaii DoD Advanced Manufacturing news articles (3 Google News RSS queries) |
| **TOTAL** | **1,210** | — |

---

## API & Data Caveats

### USAspending.gov
1. **Baseline (FY2023–FY2026):** Paginated at 500 records/group/FY — full universe for HI is larger. IDV queries via the `spending_by_award` endpoint returned 0 results with `agency = DoD toptier` filter; this appears to be an API behavior where IDV parent awards are filtered differently. Use the `/v2/awards/idvs/` endpoint in v1.1 to pull IDV details.
2. **Recent awards:** The `award_amounts` filter requires both `lower_bound` AND `upper_bound`. Script updated. FY2027 returned 0 records (not yet filed with USAspending as of Nov 2026).
3. **MACRO Factbook Reconciliation (FY2023):**
   - Our USAspending query pulls by **place_of_performance = HI** (where the work happens). The 2025 MACRO Factbook uses **recipient state = HI** (where the contractor is based).
   - USAspending totals include multi-year IDIQ ceiling values, not annual obligation flows. The Factbook $3.2B figure reflects annual obligations to Hawaii-based recipients.
   - Our query captured $14.2B in cumulative ceilings across FY2023 (including the $3.07B Dragados JBPHH dredging JV, which spans 2023–2030). This is methodologically correct but requires the note in the HTML explainer.
   - **Action for Caleb:** Cross-reference against the Hawaii Funding Project `usa_spending.hi` view to validate the annual obligation vs. ceiling distinction.

4. **Defense.gov RSS:** Returned 10 entries, none mentioning Hawaii keywords in the Nov 2026 pull. The RSS feed covers recent contract announcements globally; Hawaii mentions are sporadic. No crash — logged cleanly.

5. **Google News RSS:** Rate-limiting not encountered. 75 articles across 3 queries. HonCC IBAS returned 24 hits due to broad matching on "Honolulu Community College" in Pacific Greenfield context. Articles include real 2025–2026 pieces on The Forge (Schofield), Hawaii 3D-printing boat hulls from basalt fiber, USINDOPACOM at The Forge soft opening, and STARR robotics at PHNSY.

---

## Working-Session Questions for Tomorrow

### For Caleb (Data Infrastructure & Hawaii Funding Project)
> The `hi_trans_mv` table is designed to match the Hawaii Funding Project schema (`usa_spending.hi`). Two questions:
> 1. Does the HFP view use `place_of_performance = HI` or `recipient_location = HI` as its primary filter? Our baseline numbers are ~4× the Factbook because we're capturing IDIQ ceiling, not annual obligations.
> 2. Can we get a sample of the HFP `usa_spending.hi` column names so we can align our schema? Key fields we need to match: award_id, fiscal_year, obligated_amount (annual), recipient_name, award_type.

### For Dylan (Economic Modeling & Forecasting)
> The Dragados/Hawaiian Dredging/Orion JV (Pearl Harbor JBPHH dredging) shows $3.07B ceiling / $1.23B obligated / $20.5M estimated Oahu burn per month. Two questions:
> 1. Is this award in the UHERO construction nowcast? It's a multi-year project — does the model track it as a one-time shock or a steady spending flow?
> 2. The `est_monthly_burn_hi` formula uses a 90% Hawaii work share for Pearl Harbor installations. Does UHERO have a better empirical estimate of the in-state share for large Navy construction contracts?

### For Trey (Housing & Demographic Modeling)
> Active MILCON awards include facilities construction at JBPHH and potentially on-base housing. Two questions:
> 1. BAH rates in Hawaii are among the highest in the nation. If new on-base units compress demand, does the UHERO rental vacancy model pick that up? Or does it only see the non-base market?
> 2. The Hui Huliau Technology Services LLC contract ($223M, FY2026) is a Hawaii 8(a) firm — this keeps dollars in-state. How does the housing model treat DoD employment multipliers for locally-owned prime contractors vs. mainland primes?

---

## Next Steps for Production

1. **Install `gh` CLI** (`brew install gh`) and run:
   ```
   cd "AI DoD Tracker/uhero-dod-intel"
   gh auth login
   gh repo create uhero-dod-intel --private --source=. --remote=origin --push
   ```
2. **Fix IDV baseline:** Use `/v2/awards/idvs/amounts/{award_id}/` to pull active IDVs separately.
3. **Add `hawaii_federal_data.xlsx`** to `data/raw/` for cross-reference (the script auto-detects it).
4. **Connect UHERO Data MCP** (`https://udaman.uhero.hawaii.edu/api/mcp`) for Forecast team cross-ref.
5. **Enable GitHub Actions** workflow in `.github/workflows/weekly_dod_brief.yml` once org secrets are added.

---

## File Map

```
uhero-dod-intel/
├── data/
│   ├── raw/
│   │   ├── usaspending_fy23_fy26_baseline.json  (2,574 records · 2.1 MB)
│   │   ├── usaspending_recent_hi.json            (25 records)
│   │   ├── defense_gov_hi.json                   (0 HI hits · logged)
│   │   └── adv_mfg_news.json                     (75 articles)
│   ├── parsed_records.json                        (25 forward + 74 amfg)
│   ├── uhero_dod_intel.db                         (SQLite · 1,210 rows)
│   └── uhero_dod_tracker.csv                      (1,210 rows)
└── outputs/
    ├── weekly_slack_brief.md
    └── pipeline_logic_explainer.html
```
