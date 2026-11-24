# UHERO DoD Intel (`uhero-dod-intel`)

> **Hawaiʻi Department of Defense Procurement & Advanced Manufacturing Intelligence Tracker**  
> Built for the University of Hawaiʻi Economic Research Organization (UHERO) Claudeathon MVP. Compatible with both **Google Antigravity** and **Claude Code**.

---

## 🎯 Project Mission

Department of Defense (DoD) spending is one of the three primary pillars of the Hawaiʻi state economy alongside tourism and local construction. However, federal spending data is frequently misunderstood:
1. **IDIQ ceilings are confused with actual economic stimulus**: Multi-year Indefinite Delivery/Indefinite Quantity (IDIQ) contract maximums (often hundreds of millions or billions) are announced in defense press releases, but actual economic impact depends on obligated task orders and multi-year disbursement schedules.
2. **Emerging defense technology clusters are missed**: Major investments in point-of-need additive manufacturing (3D printing), expeditionary repair, maritime robotics, and uncrewed systems (e.g., *The Forge* at Schofield Barracks, PHNSY iLab, PACFLT initiatives) are transforming local workforce demands and university partnerships.

`uhero-dod-intel` solves this by automating a clean, weekly, economist-grade intelligence pipeline that tracks:
- **Major DoD Contracts & IDVs (≥ $10M)** in Hawaiʻi.
- **Advanced Manufacturing & Robotics Partnerships** across the local defense-tech ecosystem.
- **Macroeconomic impacts** with direct questions tailored for UHERO's Forecast and Housing teams.

---

## 📁 Repository Structure

```text
uhero-dod-intel/
├── .agents/
│   └── skills/
│       └── dod-intel/
│           └── SKILL.md                 # Antigravity skill specification & economic rules
├── .claude-plugin/
│   └── plugin.json                      # Claude Code plugin manifest
├── skills/
│   └── dod-intel -> ../.agents/skills/dod-intel  # Symlink for Claude Code skill discovery
├── scripts/
│   └── fetch_usaspending.py             # USAspending.gov REST API extractor
├── data/
│   └── hawaii_dod_awards.csv            # Extracted awards (≥ $10M) with direct award URLs
├── outputs/
│   └── weekly_slack_brief.md            # Weekly Slack digest for UHERO economists
├── .gitignore                           # Python, OS, and scratch exclusions
└── README.md                            # Project documentation
```

---

## 🧠 Using as an Integrated AI Skill

This repository is pre-configured to operate as a native, auto-discoverable skill across modern AI agent environments:

### Google Antigravity
Antigravity automatically discovers and activates the skill from `.agents/skills/dod-intel/SKILL.md`. When working in Antigravity, you can prompt:
> *"Run our weekly Hawaiʻi DoD intel brief"*  
The agent will execute the pipeline, audit the 5 sanctioned sources, and generate the weekly digest adhering to UHERO's economic rules.

### Claude Code
The repository includes `.claude-plugin/plugin.json` and a standard `skills/dod-intel` symlink. To load it into Claude Code:
```bash
claude --plugin-dir .
```
Claude Code automatically recognizes the `dod-intel` skill and its editorial guardrails.

---

## ⚠️ Known Data Caveats & v0.2 Roadmap

- **90-Day Statutory DoD Reporting Lag**: USAspending.gov data reflects up to a 90-day statutory reporting delay for defense procurement actions. It serves as our clean, auditable accounting baseline (matching the Hawaiʻi Funding Project `usa_spending.hi`). To bridge this lag and capture immediate awards and pre-award solicitations, we cross-reference same-day releases on `defense.gov/News/Contracts/` and active solicitations on `sam.gov`.
- **IDV vs. Contract Separation & Change-Detection History**: IDIQ ordering vehicles are strictly segregated under `award_category: "IDV"` with blank estimated monthly burn rates (`est_monthly_burn_usd`), preventing ordering capacity from being modeled as immediate economic cash flow. Change-detection logic ensures historical CSV records are never overwritten, preserving original `first_observed` dates while updating `award_amount`, `end_date`, and `last_observed`.
- **Planned v0.2 Automation Roadmap**: Planned production upgrades include a deterministic Python query against the free public SAM.gov Opportunities API to capture pre-award RFPs, alongside a GitHub Actions workflow scheduled for Mondays at 8:00 AM HST that posts digests directly to the UHERO Slack channel via webhook.

---

## ⚙️ How It Works (The 2-Step Weekly Pipeline)

```mermaid
flowchart LR
    A[USAspending.gov REST API] -->|fetch_usaspending.py| B[(data/hawaii_dod_awards.csv)]
    C[5 Official Primary Sources] -->|Search Agent| D[Curated Intelligence]
    B --> E[Weekly Slack Digest Generator]
    D --> E
    E --> F[outputs/weekly_slack_brief.md]
```

### Step 1: Automated USAspending Data Pull
Run the automated data fetcher:
```bash
python3 scripts/fetch_usaspending.py
```
- Hits the public USAspending.gov REST API (`POST /api/v2/search/spending_by_award/`).
- Filters strictly for:
  - **Agency**: Department of Defense (`funding` top-tier).
  - **Place of Performance**: Hawaiʻi (`HI`, USA).
  - **Award Size**: Obligated value ≥ $10,000,000.
  - **Window**: Past 90 days.
  - **Award Types**: Both Definitive Contracts/Delivery Orders (`A`, `B`, `C`, `D`) and IDVs (`IDV_A` through `IDV_E`).
- Outputs clean tabular records with direct links to `https://www.usaspending.gov/award/{generated_internal_id}` into `data/hawaii_dod_awards.csv`.

### Step 2: Targeted 5-Source OSINT Scan
The agent or researcher queries **strictly five official primary sources** for developments within the last 30 days:
1. **[SAM.gov](https://sam.gov)**: Active solicitations, RFPs, pre-solicitation notices, and sources sought for Hawaiʻi DoD infrastructure and military construction (MILCON).
2. **[Defense.gov Contracts](https://www.defense.gov/News/Contracts/)**: Daily Pentagon contract announcements exceeding statutory thresholds.
3. **[DVIDS Hub (dvidshub.net)](https://www.dvidshub.net)**: Operational military coverage, INDOPACOM joint-force exercises, PACFLT initiatives, and field deployments.
4. **[University of Hawaiʻi News (hawaii.edu/news)](https://www.hawaii.edu/news/)**: UH College of Engineering, applied research, and defense workforce training collaborations.
5. **[HTDC (htdc.org)](https://www.htdc.org)**: Hawaiʻi Technology Development Corporation programs, Innovate Hawaiʻi, defense-tech incubators, and dual-use tech policy.

---

## 📊 Economic Principles & Editorial Guardrails

1. **Obligated Dollars vs. IDIQ Ceilings**:
   - An IDIQ maximum amount is a multi-year ordering ceiling, **not** money in the bank or immediate local stimulus.
   - Always report the actual obligated funding to date alongside the ceiling.
2. **Period of Performance (PoP)**:
   - Always state the contract timeline (start date to completion date) so economic forecasters can accurately distribute spending over fiscal years.
3. **Traceability**:
   - Every single award, solicitation, or news item must include a direct clickable URL.
4. **Tone**:
   - Objective, concise economist prose formatted for Slack reading.
   - No marketing hype or generic AI buzzwords.
5. **Team Integration**:
   - Every digest ends with two targeted questions:
     - **For UHERO Forecast Team**: Contract expirations, re-competes, and GDP baseline adjustments.
     - **For UHERO Housing Team**: Construction workforce surges, military housing demand, and local rental vacancy pressures.

---

## 🚀 Quickstart

### Prerequisites
- Python 3.10+ (Standard library + `certifi`)
- Git

### Setup
```bash
git clone https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel.git
cd uhero-dod-intel
python3 -m venv .venv
source .venv/bin/activate
pip install certifi
```

### Run
```bash
python3 scripts/fetch_usaspending.py
```
Check `data/hawaii_dod_awards.csv` for newly extracted records and compare against `outputs/weekly_slack_brief.md`.

---

## 📄 License & Attribution
Maintained by Rafael Munoz for UHERO (University of Hawaiʻi Economic Research Organization).
Available under the MIT License.
