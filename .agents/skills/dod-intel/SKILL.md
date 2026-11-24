---
name: dod-intel
description: >
  Track Hawaiʻi Department of Defense procurement (≥ $10M) and
  Hawaiʻi DoD Advanced Manufacturing / 3D-printing / robotics partnerships.
  Produces a weekly Slack digest for UHERO economists.
---

# DoD Intel — Hawaiʻi Procurement & Advanced Manufacturing Tracker

## Mission & Scope

This skill provides an automated intelligence pipeline for the University of Hawaiʻi Economic Research Organization (UHERO). It covers **two domains strictly**:

1. **Hawaiʻi DoD Contract Awards ≥ $10M** — Contracts, IDVs (IDIQ, BPA, BOA), and task orders with place of performance in Hawaiʻi.
2. **Hawaiʻi DoD Advanced Manufacturing Partnerships** — Point-of-need fabrication, 3D printing, robotics, and related university/industry partnerships (e.g., The Forge at Schofield Barracks, Pacific Greenfield, PHNSY iLab/STARR, HonCC IBAS, UH College of Engineering).

All routine commodity transactions under $10M and non-Hawaiʻi regional activities are out of scope.

---

## 2-Step Weekly Workflow

When triggered, execute this exact two-step sequence:

### Step 1 — Pull Official Award Data
Execute the USAspending extractor:
```bash
python3 scripts/fetch_usaspending.py
```
This queries the USAspending.gov REST endpoint for Department of Defense awards in Hawaiʻi with obligated amounts $\ge \$10\text{M}$ over the past 90 days, updating `data/hawaii_dod_awards.csv`.

### Step 2 — Scan 5 Primary Official Sources (Past 30 Days)
Search **only** these five sanctioned primary domains for new bids, solicitations, and advanced manufacturing updates:

| # | Source | Domain | Focus Area |
|---|--------|--------|------------|
| 1 | **SAM.gov** | `sam.gov` | Active solicitations, RFPs, pre-solicitations, and sources sought for Hawaiʻi DoD construction & services |
| 2 | **Defense.gov Contracts** | `defense.gov/News/Contracts/` | Daily Pentagon contract awards ($\ge \$7.5\text{M}$) mentioning Hawaiʻi |
| 3 | **DVIDS Hub** | `dvidshub.net` | INDOPACOM and Pacific Fleet operational news, exercises (RIMPAC, JPMRC), and field tech deployments |
| 4 | **UH News** | `hawaii.edu/news` | UH system defense research, engineering partnerships, and workforce initiatives |
| 5 | **HTDC** | `htdc.org` | Hawaiʻi Technology Development Corporation programs, Innovate Hawaiʻi, and dual-use defense tech initiatives |

Synthesize findings into `outputs/weekly_slack_brief.md`.

---

## Economic Rules & Editorial Standards

1. **Obligated Dollars vs. IDIQ Ceilings:**
   - Never report an IDIQ maximum value as committed local spending.
   - Always distinguish ordering ceilings from actual obligated dollars.
2. **Period of Performance (PoP):**
   - Note the project start date and end date for every major award to support accurate multi-year GDP smoothing.
3. **Traceability:**
   - Every contract, solicitation, or partnership item must include a direct, clickable URL.
4. **Tone:**
   - Write concise, objective economist prose tailored for Slack reading.
   - Avoid marketing hype, promotional commentary, or generic AI buzzwords.
5. **Cross-Team Economic Prompts:**
   - Conclude every weekly digest with **2 targeted questions**:
     - **For UHERO Forecast Team:** Contract expirations, renewal risks, and GDP baseline adjustments.
     - **For UHERO Housing Team:** Construction labor absorption and rental market vacancy pressures.
