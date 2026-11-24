# UHERO DoD Intel — Standing Facts for Claude

## Project
Hawaii DoD procurement intelligence. MVP built for UHERO Claudeathon (Nov 2026).
Repo: `uhero-dod-intel`. Plugin: `.claude-plugin/plugin.json`.

## 3 Data Modules

| Table | Source | Description |
|---|---|---|
| `hi_trans_mv` | USAspending.gov REST API | Historical baseline FY2023–FY2026, mirrors Hawaii Funding Project `usa_spending.hi` schema |
| `forward_procurement` | USAspending.gov (recent FY2026–FY2027) | Forward/active DoD contracts & IDVs ≥$5M in Hawaii |
| `adv_mfg_partnerships` | Google News RSS + Defense.gov RSS | Hawaii DoD Advanced Manufacturing program news and partnerships |

## Zero-PII Rule
Use **public federal data only**. No names of individuals. No SSNs, addresses, or non-public contractor personnel data. All sources are open federal datasets (USAspending.gov, Defense.gov, Google News RSS).

## 2025 MACRO Factbook FY2023 Benchmarks
These are the published baselines for reconciliation:
- DoD Contracts: **$3.2B**
- DoD Grants: **$147M**
- Small Business Contracts: **$1.3B**
- Native Hawaiian Organization (NHO) Contracts: **$233M**

Any USAspending query total that diverges from these figures must include a methodology note explaining the difference (award type filters, POP vs recipient location, IDV vs base award double-counting, etc.).

## UHERO Data MCP Endpoint
`https://udaman.uhero.hawaii.edu/api/mcp`

## Economic Rules (summary — full rules in SKILL.md)
1. Never conflate `total_ceiling_usd` (IDIQ max) with `obligated_now_usd` (actual cash out).
2. `est_monthly_burn_hi = (obligated_now_usd × hi_work_share_pct) / max(months_duration, 1)` — computed deterministically in Python.
3. Tag every award with a local capture tier: Hawaii Small Biz | NHO/8(a) | UH/HonCC | Mainland Prime | Unknown.
4. Carl Bonham's Advanced Manufacturing priority hubs: The Forge, PHNSY iLab/STARR, HonCC IBAS/Kuʻi Hao, Pacific Greenfield (RFI-PGI-20260929), HTDC, UH Engineering.

## Anti-Slop Writing Rule
Short. Plain. Declarative. No "delve", "crucial", "It's not X it's Y", no dramatic em-dashes, no throat-clearing. Economist prose.
