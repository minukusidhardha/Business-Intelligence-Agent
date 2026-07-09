# Aurelia — Conversational Business Intelligence Agent

**Domain:** Banking / Fintech  
**Problem:** Business teams wait days for analytics tickets that are often a single query away.  
**Solution:** A conversational BI agent that turns plain-English questions into **guarded SQL**, a **chart**, and a **short narrative insight** — with clear clarify/decline behavior when the request is ambiguous or out of scope.

---

## What the agent does

| Capability | Behavior |
|------------|----------|
| Understand business questions | Interprets everyday language (churn, revenue, average balance, trends) |
| Generate correct SQL | Uses a known warehouse schema and a metric glossary (e.g. churn, active customer) |
| Run queries safely | Read-only `SELECT`/`WITH` only; blocks invented columns; enforces a row limit |
| Visualize results | Chooses bar, line, pie, KPI, or table based on the question and data shape |
| Explain the answer | Writes a 2–3 sentence insight with exact figures and important caveats |
| Handle ambiguity | Asks for clarification instead of guessing; declines unanswerable requests (e.g. LTV) |

---

## Quick start

### Prerequisites

- Python 3.10+
- Node.js (for `npm run dev`)
- Optional: OpenAI API key with available quota (for LLM mode)

### Setup

```powershell
cd c:\Myprojects\AI_session

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

copy .env.example .env
# Edit .env and set OPENAI_API_KEY if you want LLM mode
```

### Build the sample warehouse (first time)

```powershell
python -m bi_agent.data_gen
```

### Run the application

```powershell
npm run dev
```

Open **http://localhost:8501** in your browser.

### Optional checks

```powershell
npm run checks    # SQL guardrails + golden query fixtures
npm run smoke     # Deterministic demo-agent smoke test
```

---

## Agent modes

Use the sidebar radio control in the UI.

| Mode | When to use | How it works |
|------|-------------|--------------|
| **Demo (deterministic)** | Live jury / no OpenAI quota | Matches known business questions to validated SQL recipes, runs them on DuckDB, then builds chart + insight from real results |
| **LLM (OpenAI tool-calling)** | Open-ended questions | GPT-4o uses tools (`run_sql`, `lookup_metric`, `ask_clarification`, `decline_request`, `finalize_answer`) with schema + glossary context |

**Important**

- Demo mode answers are **not fake hardcoded KPIs**. Numbers come from live DuckDB queries.
- Demo mode only covers the prepared question set (and close variants). Random phrasing may ask for clarification.
- For free-form English questions, use **LLM mode** with a working `OPENAI_API_KEY` and billing quota.

---

## Sample warehouse

| Item | Detail |
|------|--------|
| Engine | DuckDB (`data/bank_warehouse.duckdb`) |
| Coverage | `2025-01-01` → `2026-06-30` |
| Demo “today” | `2026-07-09` → “this quarter” = **Q2 2026** (`2026-04-01`–`2026-06-30`) |
| Tables | `customers`, `accounts`, `daily_balances`, `transactions`, `monthly_revenue`, `churn_events` |
| Currency | INR |

Requests for years outside coverage (e.g. 2024) are clarified — the agent does **not** silently substitute 2026 numbers.

---

## Architecture

```
User question
    → Agent (Demo recipes or LLM tool-calling)
        → Metric glossary lookup (optional)
        → SQL generation
        → sql_guard validation (SELECT-only, allow-listed columns, LIMIT)
        → DuckDB execution (in-memory read copy)
        → Chart selection (Plotly)
        → Narrative insight + caveats
    → Streamlit UI (SQL + chart + insight)
```

| Layer | Implementation |
|-------|----------------|
| UI | Streamlit (`app.py`) |
| LLM agent | `bi_agent/agent.py` (OpenAI tool calling) |
| Demo agent | `bi_agent/demo_agent.py` (reliable live path) |
| Schema + allow-list | `bi_agent/schema.py` |
| Metric glossary | `bi_agent/glossary.py` |
| SQL guardrails | `bi_agent/sql_guard.py` (sqlglot) |
| Execution + charts | `bi_agent/tools.py` |
| Sample data | `bi_agent/data_gen.py` |

---

## Jury rubric alignment

| Criterion | Points | How this project addresses it |
|-----------|--------|-------------------------------|
| SQL accuracy | 30 | Schema + glossary context; golden fixtures in `run_checks.py`; DuckDB dialect |
| Visualization fit | 20 | Chart type chosen per question (trend → line, compare → bar, share → pie, single metric → KPI) |
| Insight quality | 20 | Exact figures in narrative; concise 2–3 sentences; explicit caveats |
| Guardrails | 15 | Read-only SQL; no hallucinated columns; row limit; tool trace visible in UI |
| Ambiguity handling | 15 | Clarifies vague prompts; declines out-of-schema asks (e.g. LTV by cohort) |

---

## Recommended live demo flow (5–7 minutes)

1. Open the app and show warehouse table counts in the sidebar.
2. **Revenue by region (Q2 2026)** — show generated SQL, bar chart, and insight.
3. **Customer churn this quarter** — explain Q2 window and churn definition from the glossary.
4. **Average balance for Affluent (May 2026)** — highlight joins and deposit-only metric rule.
5. **Follow-up:** “Now split that by month” — conversation memory.
6. **Ambiguity:** “How is performance looking?” — agent asks for clarity.
7. **Decline:** “What's our LTV by cohort?” — out of schema; suggests an in-warehouse alternative.
8. Expand **Tool trace (guardrails)** — SELECT-only, column allow-list, row limit.

A fuller talk track is in [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md).

---

## Project structure

```
AI_session/
├── app.py                 # Streamlit application
├── package.json           # npm run dev launcher
├── scripts/               # Node helpers for npm scripts
├── requirements.txt
├── .env.example           # API key template (do not commit secrets)
├── run_checks.py          # Offline guardrail + SQL fixture tests
├── smoke_demo.py          # Demo-agent smoke test
├── DEMO_SCRIPT.md         # Live presentation talk track
├── bi_agent/
│   ├── agent.py           # LLM tool-calling BI agent
│   ├── demo_agent.py      # Deterministic demo agent
│   ├── schema.py          # Warehouse DDL + column allow-list
│   ├── glossary.py        # Banking metric definitions
│   ├── sql_guard.py       # Read-only SQL validation
│   ├── tools.py           # SQL execution + Plotly charts
│   └── data_gen.py        # Sample banking warehouse builder
└── data/
    └── bank_warehouse.duckdb
```

---

## Configuration

Copy `.env.example` to `.env`:

```env
OPENAI_API_KEY=sk-your-key-here
OPENAI_MODEL=gpt-4o
# OPENAI_BASE_URL=https://api.openai.com/v1
```

- `.env` is gitignored — never commit real keys.
- LLM mode requires a key with available OpenAI quota.
- If quota fails during a live session, switch the sidebar to **Demo (deterministic)**.

---

## Design principles

1. **Accuracy over guessing** — clarify or decline when the question is underspecified or out of schema.
2. **Safety by default** — only validated read-only SQL reaches the warehouse.
3. **Explainability** — every answer shows SQL, visualization, insight, and caveats.
4. **Demo reliability** — a deterministic path exists so the live presentation does not depend on API quota.
