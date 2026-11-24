# UHERO DoD Intel (`uhero-dod-intel`)

> **Hawaiʻi Department of Defense Procurement & Advanced Manufacturing Intelligence Tracker**  
> Built for the University of Hawaiʻi Economic Research Organization (UHERO). Streamlined to run locally on a weekly schedule via **Google Antigravity Automation** and compatible with **Claude Code**.

---

## 🎯 Project Mission

Department of Defense (DoD) spending is one of the three primary pillars of the Hawaiʻi state economy alongside tourism and local construction. However, federal procurement data is frequently misread:
1. **IDIQ ceilings are confused with immediate stimulus**: Multi-year Indefinite Delivery/Indefinite Quantity (IDIQ) maximums represent ordering capacity across 5–10 years, not obligated cash flow.
2. **Closeout modifications distort active spending**: Expired contracts from prior years often reappear in federal feeds due to administrative closeouts or de-obligations, inflating apparent monthly run-rates if not filtered.
3. **Emerging defense technology clusters are missed**: Point-of-need additive manufacturing (3D printing), shipboard repair, and workforce pipelines (e.g., *The Forge* at Schofield Barracks, PHNSY iLab, HonCC IBAS) are reshaping local technical labor demand.

`uhero-dod-intel` delivers a concise weekly intelligence brief to UHERO's `#dod-intel` Slack channel covering:
- **Active DoD Contracts & IDVs (≥ $10M)** in Hawaiʻi with deterministic monthly burn pacing.
- **Pre-Award DoD Solicitations & Notices** in Hawaiʻi via the SAM.gov Opportunities v2 API.
- **Advanced Manufacturing & Robotics Partnerships** across UH, DVIDS, and HTDC.

---

## 📁 Repository Structure

```text
uhero-dod-intel/
├── .agents/
│   └── skills/
│       └── dod-intel/
│           └── SKILL.md                 # Antigravity skill specification & delta rules
├── .claude-plugin/
│   └── plugin.json                      # Claude Code plugin manifest
├── skills/
│   └── dod-intel -> ../.agents/skills/dod-intel  # Symlink for Claude Code skill discovery
├── scripts/
│   ├── fetch_usaspending.py             # USAspending.gov REST API extractor & deduplicator
│   ├── fetch_sam_opportunities.py       # SAM.gov Opportunities v2 API extractor (HI DoD)
│   ├── fetch_adv_mfg_feeds.py           # UH News WP JSON & DVIDS RSS Adv. Mfg extractor
│   ├── generate_delta_brief.py          # Deterministic Issue #2+ delta brief generator
│   └── post_to_slack.py                 # Slack Block Kit webhook poster
├── data/
│   ├── hawaii_dod_awards.csv            # DoD awards (≥ $10M) with status & active burn rate
│   ├── hawaii_sam_opps.csv              # Active HI DoD SAM.gov solicitations & notices
│   └── hawaii_adv_mfg_news.csv          # Hawaiʻi DoD / Adv. Mfg feed items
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
    A[USAspending.gov API] -->|fetch_usaspending.py| D[(hawaii_dod_awards.csv)]
    B[SAM.gov v2 API] -->|fetch_sam_opportunities.py| E[(hawaii_sam_opps.csv)]
    C[UH News & DVIDS RSS] -->|fetch_adv_mfg_feeds.py| F[(hawaii_adv_mfg_news.csv)]
    D --> G[generate_delta_brief.py]
    E --> G
    F --> G
    H[Antigravity Web Search\ndefense.gov & htdc.org] --> G
    G --> I[outputs/weekly_slack_brief.md]
    I -->|post_to_slack.py| J[UHERO Slack #dod-intel]
```

### Stage 1: Automated Data Ingestion & Deduplication
- **`scripts/fetch_usaspending.py`**: Queries `Contract` (`A–D`) and `IDV` (`IDV_A–E`) award groups separately for DoD funding in Hawaiʻi (`HI`) ≥ $10M over the past 90 days. Tags `status` (`Active` vs. `Expired/Closeout Mod`), computes `est_monthly_burn_usd` strictly on `Active` contracts, and preserves `first_observed` / `last_observed`.
- **`scripts/fetch_sam_opportunities.py`**: Queries `api.sam.gov/opportunities/v2/search` (`state=HI`, past 30 days, `limit=100` in a single API call), filters strictly for `DEPT OF DEFENSE`, and deduplicates by `notice_id` using canonical `https://sam.gov/opp/{noticeId}/view` links.
- **`scripts/fetch_adv_mfg_feeds.py`**: Queries open UH News (`wp-json/wp/v2/posts`) and DVIDS RSS (`dvidshub.net/rss/news`) using strict DoD + advanced manufacturing word-boundary filters.

### Stage 2: Hybrid Agent + Deterministic Synthesis
- **`scripts/generate_delta_brief.py`**: Compiles live active portfolio totals (`Active` obligated dollars and monthly burn) and flags only `🆕` items from the past 7 days (`--mode delta`), or renders the full baseline (`--mode baseline`).
- **Antigravity Agent OSINT (`defense.gov` & `htdc.org`)**: During weekly runs, the Antigravity agent also searches `defense.gov/News/Contracts/` and `htdc.org` (which block automated scripts with `403`) and merges any past-7-day Hawaiʻi developments directly into `outputs/weekly_slack_brief.md`.

### Stage 3: Slack Block Kit Delivery
- **`scripts/post_to_slack.py`**: Formats `outputs/weekly_slack_brief.md` into clean Slack Block Kit sections (header, dividers, compact 1-line bullets, muted context footer, `unfurl_links: false`) with direct links to all 3 GitHub CSVs (`Awards CSV`, `SAM CSV`, `News CSV`).

---

## 🤖 Antigravity Automation & Claude Code

### Automated Weekly Runs (Google Antigravity)
- Configured as a scheduled local Antigravity Automation (**`UHERO DoD Intel Weekly Brief`**, Mondays at 11:00 AM HST) driven by `.agents/skills/dod-intel/SKILL.md`.
- Each scheduled run executes all Python data fetchers, performs live web checks on `defense.gov/News/Contracts/` and `htdc.org`, writes the concise `🆕` delta brief, and posts it to `#dod-intel`.
- You can also run it interactively anytime in Antigravity by prompting:
  > *"Run our weekly Hawaiʻi DoD intel brief"*

### Claude Code
Uses `.claude-plugin/plugin.json` and the `skills/dod-intel` symlink. Load locally with:
```bash
claude --plugin-dir .
```

---

## ⚠️ Known Data Caveats

- **90-Day DoD Reporting Lag vs. Real-Time GSA Feeds**: Direct military branch commands (Army, Navy, Air Force) carry up to a 90-day statutory reporting delay on USAspending.gov, whereas GSA-awarded (`47QF`) DoD-funded contracts appear via near-real-time commercial FPDS feeds. `fetch_sam_opportunities.py` bridges this gap for active pre-award solicitations.
- **Active vs. Closeout Filtering & IDV Separation**: Historical contracts (`end_date < today`) reappearing due to administrative closeouts or de-obligations are tagged `Expired/Closeout Mod` with blank monthly burn (`est_monthly_burn_usd`) so they never inflate active run-rate estimates. IDIQ master ordering ceilings are separated under `award_category: "IDV"` with blank monthly burn.
- **SAM.gov Quota & Firewall Restrictions**: Basic SAM.gov public API keys are capped at 10 requests/day (`fetch_sam_opportunities.py` uses 1 request per run with `limit=100`). `htdc.org` and `defense.gov` return `403` to automated scripts and are handled by Antigravity's live web search.
- **Local Schedule Dependency**: Because the Antigravity Scheduled Automation runs on your Mac, your device must be powered on and awake at the scheduled Monday time for the run to fire automatically.

---

## 📊 Economic Principles & Editorial Guardrails

1. **Obligated Dollars vs. IDIQ Ceilings**: An IDIQ ceiling is ordering capacity, not immediate local stimulus.
2. **Active Burn Pacing**: Exclude expired closeout modifications and IDVs from active monthly burn estimates.
3. **Traceability**: Every award, solicitation, and news item links directly to a verified `200 OK` canonical URL and the full GitHub CSVs.
4. **Tone**: Concise, scannable, data-first economist prose formatted for Slack—no hype, no AI clichés, no unsolicited questions.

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
python3 scripts/fetch_usaspending.py
python3 scripts/fetch_sam_opportunities.py
python3 scripts/fetch_adv_mfg_feeds.py
python3 scripts/generate_delta_brief.py --mode delta
python3 scripts/post_to_slack.py --dry-run   # Preview Slack Block Kit JSON
python3 scripts/post_to_slack.py             # Post live to Slack
```

---

## 📄 License & Attribution
Maintained by Rafael Munoz for UHERO (University of Hawaiʻi Economic Research Organization).
Available under the MIT License.
