# UHERO DoD Intel (`uhero-dod-intel`)

> **Hawaiʻi Department of Defense Procurement & Advanced Manufacturing Intelligence Tracker**  
> Built for the University of Hawaiʻi Economic Research Organization (UHERO). Compatible with both **Google Antigravity** and **Claude Code**.

---

## 🎯 Project Mission

Department of Defense (DoD) spending is one of the three primary pillars of the Hawaiʻi state economy alongside tourism and local construction. However, federal spending data is frequently misunderstood:
1. **IDIQ ceilings are confused with actual economic stimulus**: Multi-year Indefinite Delivery/Indefinite Quantity (IDIQ) contract maximums (often hundreds of millions or billions) are announced in defense press releases, but actual economic impact depends on obligated task orders and multi-year disbursement schedules.
2. **Closeout modifications distort active spending**: Expired contracts from prior years often reappear in federal feeds due to administrative closeouts or de-obligations, inflating apparent monthly run-rates if not filtered.
3. **Emerging defense technology clusters are missed**: Major investments in point-of-need additive manufacturing (3D printing), expeditionary repair, maritime robotics, and uncrewed systems (e.g., *The Forge* at Schofield Barracks, PHNSY iLab, HonCC IBAS) are transforming local workforce demands and university partnerships.

`uhero-dod-intel` automates a concise weekly intelligence pipeline that tracks:
- **Active DoD Contracts & IDVs (≥ $10M)** in Hawaiʻi with deterministic monthly burn pacing.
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

## 🧠 Using as an Integrated AI Skill

This repository is pre-configured to operate as a native, auto-discoverable skill across modern AI agent environments:

### Google Antigravity
Antigravity automatically discovers and activates the skill from `.agents/skills/dod-intel/SKILL.md`. When working in Antigravity, you can prompt:
> *"Run our weekly Hawaiʻi DoD intel brief"*  
Antigravity also supports scheduled background automations (e.g., Mondays at 8:00 AM HST) to run the pipeline and post to Slack automatically when your machine is awake.

### Claude Code
The repository includes `.claude-plugin/plugin.json` and a standard `skills/dod-intel` symlink. To load it into Claude Code:
```bash
claude --plugin-dir .
```
Claude Code automatically recognizes the `dod-intel` skill and its editorial guardrails.

---

## ⚠️ Known Data Caveats & v0.2 Roadmap

- **90-Day DoD Reporting Lag vs. Real-Time GSA Feeds**: Direct military branch commands (Army, Navy, Air Force) carry up to a 90-day statutory reporting delay on USAspending.gov, whereas GSA-awarded (`47QF`) DoD-funded contracts appear via near-real-time commercial FPDS feeds. To bridge this lag and capture pre-award bids, we pair the CSV pull with targeted queries across `defense.gov/News/Contracts/` and `sam.gov`.
- **Active vs. Closeout Filtering & IDV Separation**: Every record is tagged as `Active` (`end_date >= today`) or `Expired/Closeout Mod`. Monthly burn (`est_monthly_burn_usd`) is computed **strictly for Active firm Contracts** and left blank for IDVs and expired closeouts. History-preserving change detection tracks `first_observed` and `last_observed` dates without duplicating rows.
- **Cloud & Local Slack Automation (v0.2 Live)**: Direct Slack Block Kit webhook delivery (`scripts/post_to_slack.py`), deterministic SAM.gov Opportunities v2 API querying (`scripts/fetch_sam_opportunities.py`), open UH News/DVIDS feed aggregation (`scripts/fetch_adv_mfg_feeds.py`), and scheduled cloud execution via GitHub Actions (`.github/workflows/weekly_dod_brief.yml`, Mondays at 8:00 AM HST) are all live. Add `SAM_API_KEY` and `SLACK_WEBHOOK_URL` to GitHub Repository Secrets to enable unattended cloud runs.

---

## ⚙️ How It Works (Weekly Pipeline)

```mermaid
flowchart LR
    A[USAspending.gov REST API] -->|fetch_usaspending.py| B[(data/hawaii_dod_awards.csv)]
    C[5 Official Primary Sources] -->|Search Agent| D[Curated 7-Day Updates]
    B --> E[Weekly Brief Generator]
    D --> E
    E --> F[outputs/weekly_slack_brief.md]
    F -->|post_to_slack.py| G[UHERO Slack Channel]
```

### Step 1: Pull & Deduplicate Official Award Data
```bash
python3 scripts/fetch_usaspending.py
```
- Runs two separate `POST` queries against USAspending.gov (`Contract` codes `A–D` vs. `IDV` codes `IDV_A–E`) for DoD funding in Hawaiʻi (`HI`) ≥ $10M over the past 90 days.
- Flags `status` (`Active` vs. `Expired/Closeout Mod`) and computes `est_monthly_burn_usd` only on `Active` firm contracts.
- Merges into `data/hawaii_dod_awards.csv` by `award_id`, preserving `first_observed` for weekly delta detection.

### Step 2: Targeted 5-Source OSINT Scan
Queries **strictly five official primary sources**:
1. **[SAM.gov](https://sam.gov)**: Active solicitations, RFPs, and MACC notices in Hawaiʻi.
2. **[Defense.gov Contracts](https://www.defense.gov/News/Contracts/)**: Daily Pentagon contract announcements ($7.5M+ threshold).
3. **[DVIDS Hub (dvidshub.net)](https://www.dvidshub.net)**: INDOPACOM / Pacific Fleet advanced manufacturing stories.
4. **[University of Hawaiʻi News (hawaii.edu/news)](https://www.hawaii.edu/news/)**: UH Mānoa & HonCC defense R&D and IBAS workforce training.
5. **[HTDC (htdc.org)](https://www.htdc.org)**: Hawaiʻi Technology Development Corporation dual-use manufacturing programs.

### Step 3: Baseline vs. Delta Slack Delivery
- **Issue #1 (Baseline):** Full overview of active awards, solicitations, and advanced manufacturing.
- **Issue #2+ (Subsequent Weeks):** Flags only `🆕 NEW` items (`first_observed` within the past 7 days, changed amounts/dates, and new 7-day bids/news).
- Post to Slack via Block Kit:
```bash
python3 scripts/post_to_slack.py
```

---

## 📊 Economic Principles & Editorial Guardrails

1. **Obligated Dollars vs. IDIQ Ceilings**: An IDIQ ceiling is ordering capacity, not immediate local stimulus.
2. **Active Burn Pacing**: Exclude expired closeout modifications and IDVs from active monthly burn estimates.
3. **Traceability**: Every award, solicitation, and news item links directly to a verified canonical URL and the full GitHub CSV.
4. **Tone**: Concise, scannable, data-first economist prose formatted for Slack—no hype, no AI clichés, no unsolicited questions.

---

## 🚀 Quickstart

### Setup
```bash
git clone https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel.git
cd uhero-dod-intel
python3 -m venv .venv
source .venv/bin/activate
pip install certifi
cp .env.example .env
# Add your SLACK_WEBHOOK_URL and SAM_API_KEY to .env
```

### Run & Post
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
