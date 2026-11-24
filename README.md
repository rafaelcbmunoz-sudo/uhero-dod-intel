# UHERO DoD Intel (`uhero-dod-intel`)

> **Hawaiʻi Department of Defense Procurement & Advanced Manufacturing Intelligence Tracker**  
> Built for the University of Hawaiʻi Economic Research Organization (UHERO). Runs unattended in the cloud via **GitHub Actions** and interactively as a skill in **Google Antigravity** and **Claude Code**.

---

## 🎯 Project Mission

Department of Defense (DoD) spending is one of the three primary pillars of the Hawaiʻi state economy alongside tourism and local construction. However, federal spending data is frequently misunderstood:
1. **IDIQ ceilings are confused with actual economic stimulus**: Multi-year Indefinite Delivery/Indefinite Quantity (IDIQ) contract maximums (often hundreds of millions or billions) are announced in defense press releases, but actual economic impact depends on obligated task orders and multi-year disbursement schedules.
2. **Closeout modifications distort active spending**: Expired contracts from prior years often reappear in federal feeds due to administrative closeouts or de-obligations, inflating apparent monthly run-rates if not filtered.
3. **Emerging defense technology clusters are missed**: Major investments in point-of-need additive manufacturing (3D printing), expeditionary repair, maritime robotics, and uncrewed systems (e.g., *The Forge* at Schofield Barracks, PHNSY iLab, HonCC IBAS) are transforming local workforce demands and university partnerships.

`uhero-dod-intel` automates a concise weekly intelligence pipeline that tracks:
- **Active DoD Contracts & IDVs (≥ $10M)** in Hawaiʻi with deterministic monthly burn pacing.
- **Pre-Award DoD Solicitations & Notices** in Hawaiʻi via the SAM.gov Opportunities v2 API.
- **Advanced Manufacturing & Robotics Partnerships** across the local defense-tech ecosystem.
- **Macroeconomic impacts** with pure, concise data-first economist metrics (obligated totals, monthly burn rates, timelines) with zero unsolicited questions or hype.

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
├── .github/
│   └── workflows/
│       └── weekly_dod_brief.yml         # Cloud cron (Mondays 8:00 AM HST)
├── scripts/
│   ├── fetch_usaspending.py             # USAspending.gov REST API extractor & deduplicator
│   ├── fetch_sam_opportunities.py       # SAM.gov Opportunities v2 API extractor (HI DoD)
│   ├── fetch_adv_mfg_feeds.py           # UH News & DVIDS RSS Adv. Mfg feed extractor
│   ├── generate_delta_brief.py          # Deterministic Issue #2+ delta brief generator
│   └── post_to_slack.py                 # Slack Block Kit webhook poster
├── data/
│   ├── hawaii_dod_awards.csv            # Extracted awards (≥ $10M) with status & burn rate
│   ├── hawaii_sam_opps.csv              # Active HI DoD SAM.gov solicitations & notices
│   └── hawaii_adv_mfg_news.csv          # Hawaiʻi DoD / Adv. Mfg feed items
├── outputs/
│   └── weekly_slack_brief.md            # Concise weekly brief (Issue #1 baseline / Issue #2+ delta)
├── .env.example                         # Template for SLACK_WEBHOOK_URL & SAM_API_KEY (.env is gitignored)
├── .gitignore                           # Excludes .env, .venv, *.html, and OS files
└── README.md                            # Project documentation
```

---

## ☁️ Cloud Automation & AI Skill Usage

### Cloud Execution (GitHub Actions — Primary)
[`.github/workflows/weekly_dod_brief.yml`](.github/workflows/weekly_dod_brief.yml) runs automatically in GitHub's cloud every **Monday at 8:00 AM HST** (`0 18 * * 1` UTC) and supports manual on-demand runs via **Actions → UHERO DoD Intel Weekly Brief → Run workflow**:
1. Pulls updated USAspending awards, SAM.gov Hawaiʻi DoD opportunities, and UH News / DVIDS feeds.
2. Generates the Issue #2+ delta brief flagging only `🆕` items from the past 7 days.
3. Commits updated CSVs and `outputs/weekly_slack_brief.md` back to `main`.
4. Posts the formatted Block Kit digest directly to UHERO Slack via `SLACK_WEBHOOK_URL` and `SAM_API_KEY` stored in GitHub Repository Secrets.

### Google Antigravity & Claude Code (Interactive)
- **Google Antigravity:** Automatically discovers the skill from `.agents/skills/dod-intel/SKILL.md`. Prompt *"Run our weekly Hawaiʻi DoD intel brief"* to perform deep-dive searches across all 5 primary sources (including `htdc.org` and `defense.gov`) and refresh the brief.
- **Claude Code:** Uses `.claude-plugin/plugin.json` and the `skills/dod-intel` symlink. Load locally with:
  ```bash
  claude --plugin-dir .
  ```

---

## ⚙️ How It Works (3-Stage Pipeline)

```mermaid
flowchart LR
    A[USAspending.gov REST API] -->|fetch_usaspending.py| D[(data/hawaii_dod_awards.csv)]
    B[SAM.gov Opportunities v2 API] -->|fetch_sam_opportunities.py| E[(data/hawaii_sam_opps.csv)]
    C[UH News WP JSON & DVIDS RSS] -->|fetch_adv_mfg_feeds.py| F[(data/hawaii_adv_mfg_news.csv)]
    D --> G[generate_delta_brief.py]
    E --> G
    F --> G
    G --> H[outputs/weekly_slack_brief.md]
    H -->|post_to_slack.py| I[UHERO Slack Channel]
```

### Stage 1: Deterministic Data Ingestion & Deduplication
- **`scripts/fetch_usaspending.py`**: Runs two separate `POST` queries (`Contract` codes `A–D` vs. `IDV` codes `IDV_A–E`) for DoD funding in Hawaiʻi (`HI`) ≥ $10M over the past 90 days. Tags `status` (`Active` vs. `Expired/Closeout Mod`), computes `est_monthly_burn_usd` strictly on `Active` contracts, and preserves `first_observed` / `last_observed`.
- **`scripts/fetch_sam_opportunities.py`**: Queries `api.sam.gov/opportunities/v2/search` (`state=HI`, past 30 days, `limit=100` in a single API call), filters strictly for `DEPT OF DEFENSE`, and deduplicates by `notice_id`.
- **`scripts/fetch_adv_mfg_feeds.py`**: Queries open UH News (`wp-json/wp/v2/posts`) and DVIDS RSS (`dvidshub.net/rss/news`) using strict DoD + advanced manufacturing / IBAS / robotics word-boundary matching.

### Stage 2: Baseline vs. Delta Brief Generation
- **`scripts/generate_delta_brief.py`**: Summarizes live active portfolio totals (`Active` obligated dollars and monthly burn) and flags only `🆕` items from the past 7 days (`--mode delta`), or renders the full portfolio overview (`--mode baseline`).
- **5 Sanctioned Primary Sources** (for both automated feeds and interactive Antigravity checks): `sam.gov`, `defense.gov/News/Contracts/`, `dvidshub.net`, `hawaii.edu/news`, and `htdc.org`.

### Stage 3: Slack Block Kit Delivery
- **`scripts/post_to_slack.py`**: Converts `outputs/weekly_slack_brief.md` into clean Slack Block Kit sections (header, dividers, compact 1-line bullets, direct links to the GitHub CSVs, and `unfurl_links: false`).

---

## ⚠️ Known Data Caveats

- **90-Day DoD Reporting Lag vs. Real-Time GSA Feeds**: Direct military branch commands (Army, Navy, Air Force) carry up to a 90-day statutory reporting delay on USAspending.gov, whereas GSA-awarded (`47QF`) DoD-funded contracts appear via near-real-time commercial FPDS feeds. `fetch_sam_opportunities.py` bridges this gap for active pre-award solicitations.
- **Active vs. Closeout Filtering & IDV Separation**: Historical contracts (`end_date < today`) reappearing due to administrative closeouts or de-obligations are tagged `Expired/Closeout Mod` with blank monthly burn (`est_monthly_burn_usd`) so they never inflate active run-rate estimates. IDIQ master ordering ceilings are separated under `award_category: "IDV"` with blank monthly burn.
- **SAM.gov Quota & Automated Feed Coverage**: Basic SAM.gov public API keys are capped at 10 requests/day (`fetch_sam_opportunities.py` uses 1 request per run with `limit=100`). UH News and DVIDS RSS run unauthenticated, while `htdc.org` and `defense.gov` return `403` to automated scripts and are covered via interactive Antigravity agent searches when needed.

---

## 📊 Economic Principles & Editorial Guardrails

1. **Obligated Dollars vs. IDIQ Ceilings**: An IDIQ ceiling is ordering capacity, not immediate local stimulus.
2. **Active Burn Pacing**: Exclude expired closeout modifications and IDVs from active monthly burn estimates.
3. **Traceability**: Every award, solicitation, and news item links directly to a verified canonical URL and the full GitHub CSV.
4. **Tone**: Concise, scannable, data-first economist prose formatted for Slack—no hype, no AI clichés, no unsolicited questions.

---

## 🚀 Quickstart

### Local Setup
```bash
git clone https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel.git
cd uhero-dod-intel
python3 -m venv .venv
source .venv/bin/activate
pip install certifi
cp .env.example .env
# Add your SLACK_WEBHOOK_URL and SAM_API_KEY to .env
```

### Run & Post Locally
```bash
python3 scripts/fetch_usaspending.py
python3 scripts/fetch_sam_opportunities.py
python3 scripts/fetch_adv_mfg_feeds.py
python3 scripts/generate_delta_brief.py --mode delta
python3 scripts/post_to_slack.py --dry-run   # Preview Slack Block Kit JSON
python3 scripts/post_to_slack.py             # Post live to Slack
```

### Cloud Secrets (GitHub Actions)
```bash
gh secret set SLACK_WEBHOOK_URL
gh secret set SAM_API_KEY
```

---

## 📄 License & Attribution
Maintained by Rafael Munoz for UHERO (University of Hawaiʻi Economic Research Organization).
Available under the MIT License.
