---
name: dod-intel
description: >
  Hawaii DoD procurement intelligence: MILCON cash flows, federal obligation tracking
  (hi_trans_mv matching Hawaii Funding Project usa_spending.hi), active IDV/contract
  baselines (forward_procurement), and DoD Advanced Manufacturing partnership monitoring
  (adv_mfg_partnerships). Strictly scoped to Hawaii DoD data — never overlaps with
  hhdb (housing) or uhero-data-api (macro series).
version: 0.1.0
author: Rafael Munoz
---

# UHERO DoD Intel Skill

## Scope
This skill is strictly scoped to:
- Hawaii Department of Defense procurement and federal contract obligations
- MILCON (Military Construction) cash flow estimation for Hawaii installations
- Active IDV / IDIQ / contract award tracking (forward_procurement)
- DoD Advanced Manufacturing partnerships in Hawaii (adv_mfg_partnerships)

**Never use this skill for:** HHDB housing data, UHERO macro time series, non-DoD federal spending, or non-Hawaii DoD awards.

---

## 3-Step Workflow: Fetch → Analyze → Load & Render

### Step 1 — Fetch (scripts/fetch_dod_data.py)
Run this script first. It writes 4 JSON files into `data/raw/` using zero API keys.

| Output File | Source | Content |
|---|---|---|
| `usaspending_fy23_fy26_baseline.json` | USAspending.gov REST API | Historical DoD Hawaii awards FY2023–FY2026 (Contracts, IDVs, Grants) |
| `usaspending_recent_hi.json` | USAspending.gov REST API | Top 25 recent FY2026–FY2027 DoD awards ≥$5M in Hawaii |
| `defense_gov_hi.json` | Defense.gov Contracts RSS | Hawaii-mentioning DoD contract announcements (graceful fallback if blocked) |
| `adv_mfg_news.json` | Google News RSS (3 queries) | Hawaii DoD Advanced Manufacturing news articles |

**USAspending.gov endpoint:** `POST https://api.usaspending.gov/api/v2/search/spending_by_award/`
- Filter: `agency_type = DoD`, `place_of_performance = HI`, FY2023–FY2026
- Award types: Contracts (A,B,C,D), IDVs (IDV_A–IDV_E), Grants (02,03,04,05)

**Defense.gov RSS:** `https://www.defense.gov/DesktopModules/ArticleCS/RSS.ashx?ContentType=400&Site=945&max=10`
- Use browser User-Agent header
- Extract only paragraphs mentioning Hawaii, Oahu, Pearl Harbor, Schofield, JBPHH, PHNSY, Hickam

**Google News RSS queries (feedparser):**
1. `(Hawaii OR "Pearl Harbor" OR Schofield) AND ("additive manufacturing" OR "3D printing" OR "The Forge")`
2. `(Hawaii OR Oahu) AND ("Pacific Greenfield" OR "Honolulu Community College" IBAS OR "Ku'i Hao")`
3. `(Hawaii OR PHNSY) AND (robotics OR STARR OR HTDC) defense manufacturing`

### Step 2 — Analyze (agent reads data/raw/ and applies Economic Rules below)
Agent reads all 4 raw files and writes `data/parsed_records.json` with two arrays:
- `forward_procurement[]` — cleaned, deduplicated DoD award records
- `adv_mfg_partnerships[]` — filtered, tagged advanced manufacturing records

### Step 3 — Load & Render (scripts/load_and_render.py)
Reads `data/raw/` + `data/parsed_records.json`, upserts 3 SQLite tables, exports CSV, writes Slack brief and HTML explainer.

---

## Economic Rules

### Rule 1 — Ceiling vs Obligated (NEVER conflate)
Every contract record must carry **both** fields separately:
- `total_ceiling_usd` — IDIQ or base award maximum (what could be spent)
- `obligated_now_usd` — actual obligated dollars (cash committed to date)
In all outputs, label these distinctly. Never report ceiling as "the contract value."

### Rule 2 — Monthly Oahu Burn (deterministic Python formula)
```python
est_monthly_burn_hi = (obligated_now_usd * hi_work_share_pct) / max(months_duration, 1)
```
- `hi_work_share_pct`: estimate from place-of-performance data; default 0.85 for installations (Pearl Harbor, Schofield, JBPHH, Hickam), 0.60 for mixed mainland/Hawaii, 0.40 for mainland-prime services
- `months_duration`: `(end_date - start_date).days / 30.44`; minimum 1
- Never use AI-estimated burn rates — compute this formula only

### Rule 3 — Local Capture Tier (tag every award)
Assign one tier per award based on recipient data:

| Tier | Criteria |
|---|---|
| `Hawaii Small Biz` | Recipient is HI-registered small business (SBA size standard) |
| `NHO / 8(a)` | Native Hawaiian Organization or 8(a) certified recipient |
| `UH / HonCC` | University of Hawaii system or Honolulu Community College |
| `Mainland Prime` | Recipient HQ outside Hawaii (Boeing, Raytheon, Leidos, SAIC, etc.) |
| `Unknown` | Insufficient data to classify |

### Rule 4 — Advanced Manufacturing Priority Hubs (Carl Bonham's list)
Tag every adv_mfg record against these 6 hubs:

| Hub | Key Terms |
|---|---|
| The Forge | "The Forge", forge, Schofield, Army additive |
| PHNSY iLab / STARR | PHNSY, Pearl Harbor Naval Shipyard, iLab, STARR, shipyard robotics |
| HonCC IBAS / Kuʻi Hao | "Honolulu Community College", HonCC, IBAS, "Kuʻi Hao", workforce |
| Pacific Greenfield | "Pacific Greenfield", PGI-20260929, RFI-PGI |
| HTDC | HTDC, "High Technology Development Corporation" |
| UH Engineering | "University of Hawaii", UH Manoa, UH engineering, CENG |

### Rule 5 — MACRO Factbook Reconciliation
When reporting historical totals, always compare against FY2023 published benchmarks:
- DoD Contracts: $3.2B
- DoD Grants: $147M
- Small Business: $1.3B
- NHO: $233M

Report any deviation with a one-sentence methodology note (e.g., "USAspending query uses place-of-performance = HI; Factbook uses recipient state = HI; overlap is ~92%.").

---

## Visual & Formatting Rules

### UHERO Brand Colors
- Teal (primary): `#4BACC6`
- Orange (accent): `#F6A01B`
- Deep Blue (headers): `#1D667F`
- Fonts: Open Sans, Inter, sans-serif fallback

### Anti-Slop Writing Rules for Slack Briefs
**DO:**
- Short, plain, declarative sentences. One idea per sentence.
- Lead with the number or finding. ("Pearl Harbor Shipyard burn: $4.2M/month.")
- Use plain English. Write like an economist in a staff meeting.

**NEVER USE:**
- "delve", "crucial", "It's not X, it's Y", "game-changer", "transformative"
- Dramatic em-dashes (—) used for effect
- Throat-clearing intros ("In this brief, we will explore...")
- Passive voice when active is available
- Hedging stacks ("It is worth noting that it may be possible that...")

### Slack Brief Structure (always in this order)
1. **MILCON / Shipyard Cash Flow** — est. monthly Oahu burn by installation (use Rule 2 formula)
2. **Active Solicitations / IDVs** — top 5 by ceiling; show ceiling vs obligated
3. **Advanced Manufacturing Watch** — hits across Carl Bonham's 6 hubs; link source
4. **2 Forecast/Housing Team Questions** — specific, data-driven questions only. Examples:
   - "MILCON spend at Schofield is up 34% YoY — does the housing model account for BAH uptake pressure in central Oahu?"
   - "Pearl Harbor Shipyard has 3 active IDVs with $180M unobligated ceiling — when does the forecast model expect drawdown?"

---

## Data Quality Rules
- Deduplicate on `award_id` (USAspending unique ID)
- If `award_id` is null, deduplicate on `(recipient_name, start_date, total_ceiling_usd)`
- Prefer `place_of_performance` = HI over `recipient_location` = HI for Hawaii tagging
- If `hawaii_federal_data.xlsx` exists in `data/raw/`, load it and cross-reference with USAspending pull

---

## UHERO Data MCP
Endpoint: `https://udaman.uhero.hawaii.edu/api/mcp`
Use for cross-referencing DoD obligation flows against UHERO macro series (RGDP, employment, construction spend). Do not call during MVP fetch phase — reserved for future Forecast team integration.
