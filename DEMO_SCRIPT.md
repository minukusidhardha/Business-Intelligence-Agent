# Live demo talk track — Aurelia (Banking BI Agent)

**Total time:** ~5–7 minutes  
**Open before you start:** `streamlit run app.py` + browser tab ready  
**Sidebar:** leave **Agent mode = Demo (deterministic)** — jury-safe, no API quota risk.

---

## 30-second opener

> “At a digital bank, every ‘what’s churn this quarter?’ becomes a ticket. Aurelia is a conversational BI agent over a read-only warehouse: plain English in, guarded SQL + chart + insight out — and it asks when the question is ambiguous instead of guessing.”

Point at sidebar: tables, row counts, sample question buttons. Mention tools: `run_sql`, `lookup_metric`, `ask_clarification`, `decline_request`, `finalize_answer`.

---

## Demo flow (hit these for the rubric)

### 1) SQL accuracy + chart + insight (90s)
Click: **Show revenue by region for Q2 2026**

Say:
- “Schema + metric glossary are in the system prompt.”
- “Tool `run_sql` executes only after SELECT-only validation.”
- Show **Generated SQL**, **bar chart**, **2–3 sentence insight**.

### 2) Metric definition (45s)
Click: **What was customer churn this quarter?**

Say:
- “Demo today is 2026-07-09 → this quarter = Q2 (Apr–Jun 2026).”
- “Churn = distinct customers in `churn_events`, not a hallucinated churn_score.”

### 3) Join / average balance (45s)
Click: **What is the average balance for Affluent customers in May 2026?**

Say:
- “Joins balances → accounts → customers.”
- “Glossary: average balance uses Savings/Checking only.”

### 4) Memory / follow-up (30s)
After a revenue question, click: **Now split that by month**

Say: “Conversation memory keeps prior filters; follow-ups work naturally.”

### 5) Ambiguity handling — 15 pts (40s)
Click: **How is performance looking?**

Say: “No clear metric or time range — agent **clarifies** instead of inventing a KPI.”

### 6) Decline unanswerable (30s)
Click: **What's our LTV by cohort?**

Say: “LTV isn’t in the schema — agent **declines** and suggests an in-warehouse alternative.”

### 7) Guardrails close (30s)
Expand **Tool trace**. Mention:
1. SELECT / WITH only (blocks DELETE/UPDATE)
2. Column allow-list (blocks invented columns)
3. Automatic row LIMIT

---

## If the LLM is slow / fails

1. Show `python run_checks.py` output (golden SQL + guardrails) — proves accuracy offline.
2. Use sidebar sample questions only (pre-phrased).
3. Reset conversation if a turn goes weird.

---

## One-liner for judges

> “Aurelia isn’t a chatbot with a chart — it’s a tool-using agent with a semantic glossary, hard SQL guardrails, visualization selection, narrative insight, and explicit clarify/decline paths.”
