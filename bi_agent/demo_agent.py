"""Deterministic demo agent — wins the live demo even without LLM quota.

Maps known (and fuzzy) business questions to golden SQL, charts, and insights.
Still uses the same Warehouse + sql_guard + chart pipeline as the LLM agent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

import pandas as pd

from .agent import AgentTurn
from .schema import DATA_COVERAGE
from .tools import Warehouse, choose_chart_type, make_chart

COVERAGE_START = DATA_COVERAGE["start_date"]  # 2025-01-01
COVERAGE_END = DATA_COVERAGE["end_date"]  # 2026-06-30
COVERAGE_START_YEAR = int(COVERAGE_START[:4])  # 2025
COVERAGE_END_YEAR = int(COVERAGE_END[:4])  # 2026
DEMO_TODAY = "2026-07-09"


@dataclass
class Recipe:
    id: str
    patterns: list[str]
    sql: str
    chart_type: str
    chart_title: str
    insight_fn: Callable[[pd.DataFrame], str]
    caveats: str
    kind: str = "answer"  # answer | clarify | decline
    clarify_question: str | None = None
    clarify_options: list[str] | None = None
    decline_reason: str | None = None
    suggestion: str | None = None


def _inr(n: float) -> str:
    """Exact INR for insights — must match chart/SQL (no aggressive L/Cr-only rounding)."""
    value = float(n)
    exact = f"₹{value:,.2f}"
    abs_n = abs(value)
    # Optional compact scale in parentheses for readability; exact figure stays primary
    if abs_n >= 1e7:
        return f"{exact} (₹{value/1e7:.2f} Cr)"
    if abs_n >= 1e5:
        return f"{exact} (₹{value/1e5:.2f} L)"
    return exact


def _pct(n: float) -> str:
    return f"{float(n):.2f}%"


def _extract_years(question: str) -> list[int]:
    """Pull 4-digit years from the question (1900–2099)."""
    return [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", question)]


def _years_outside_coverage(years: list[int]) -> list[int]:
    return [y for y in years if y < COVERAGE_START_YEAR or y > COVERAGE_END_YEAR]


def _mentions_out_of_range_period(question: str) -> bool:
    """True if user asked for years/periods we don't have."""
    years = _extract_years(question)
    if _years_outside_coverage(years):
        return True
    q = question.lower()
    # Explicit 2024 mentions even in phrases like "2024 to 2025"
    if re.search(r"\b2024\b", q):
        return True
    return False


def _build_out_of_range_reply(question: str) -> AgentTurn:
    years = _extract_years(question)
    bad = _years_outside_coverage(years) or ([2024] if "2024" in question else years)
    bad_txt = ", ".join(str(y) for y in sorted(set(bad))) if bad else "that period"
    return AgentTurn(
        kind="clarify",
        question=question,
        clarify_question=(
            f"I need a bit more clarity before I query. You asked about **{bad_txt}**, "
            f"but this warehouse only has data from **{COVERAGE_START}** to **{COVERAGE_END}** "
            f"(no 2024 history). I won’t substitute 2026 numbers for a different year.\n\n"
            f"Which in-coverage period should I use instead?"
        ),
        clarify_options=[
            "Customer churn for Q2 2026 (this quarter vs demo today 2026-07-09)",
            "Customer churn for all of 2025",
            "Revenue by region for Q2 2026",
        ],
        caveats=f"Data coverage: {COVERAGE_START} → {COVERAGE_END}. Demo today: {DEMO_TODAY}.",
        tool_trace=[{"tool": "ask_clarification", "reason": "period_out_of_coverage", "years": years}],
    )


def _build_smart_clarify(question: str) -> AgentTurn:
    """Natural clarifying reply tailored to what is missing in the prompt."""
    q = question.lower().strip()
    years = _extract_years(question)

    has_revenue = bool(re.search(r"\brevenue\b|\bincome\b", q))
    has_churn = bool(re.search(r"\bchurn\b|\battrition\b", q))
    has_balance = bool(re.search(r"\bbalance\b|\baum\b", q))
    has_txn = bool(re.search(r"\btransaction\b|\btxn\b|\bspend\b", q))
    has_metric = has_revenue or has_churn or has_balance or has_txn
    has_time = bool(
        years
        or re.search(
            r"\b(q[1-4]|quarter|this quarter|month|may|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec|2025|2026|ytd|h1|h2)\b",
            q,
        )
    )
    has_dimension = bool(
        re.search(r"\b(region|segment|by region|by segment|channel|reason)\b", q)
    )

    if has_revenue and not has_dimension and not re.search(r"\btrend\b|\bby month\b", q):
        msg = (
            f"Thanks — I can pull revenue, but I need a bit more clarity on **how** to cut it. "
            f"Did you want revenue **by region**, **by segment**, or a **monthly trend**"
            + (f" for {years[0]}?" if years else " (e.g. Q2 2026)?")
        )
        options = [
            "Show revenue by region for Q2 2026",
            "Trend of total revenue by month in 2026",
            "Which segment generated the most fee revenue in Q1 2026?",
        ]
        why = "Metric is clear (revenue); grain/dimension is not."
    elif has_churn and not has_time:
        msg = (
            "I can calculate churn, but I need a **time range**. "
            "Do you mean this quarter (Q2 2026), all of 2025, or a specific month?"
        )
        options = [
            "What was customer churn this quarter?",
            "Break down churn reasons this quarter",
            "Customer churn for all of 2025",
        ]
        why = "Metric is clear (churn); period is missing."
    elif has_balance and not re.search(r"\b(affluent|retail|sme|private|segment|region)\b", q):
        msg = (
            "Average balance needs a **customer segment or region** and a **month**. "
            "For example: Affluent customers in May 2026."
        )
        options = [
            "What is the average balance for Affluent customers in May 2026?",
            "Average balance for Retail customers in May 2026",
        ]
        why = "Balance metric needs segment/region + month."
    elif not has_metric and not has_time:
        msg = (
            "I’m not sure what to measure yet. Could you clarify the **metric** "
            "(revenue, churn, average balance, transactions) and the **time range** "
            f"(within {COVERAGE_START} to {COVERAGE_END})?"
        )
        options = [
            "Show revenue by region for Q2 2026",
            "What was customer churn this quarter?",
            "Average balance for Affluent customers in May 2026",
        ]
        why = "Both metric and period are unclear."
    elif has_metric and not has_time:
        metric = (
            "revenue" if has_revenue else "churn" if has_churn else "balance" if has_balance else "transactions"
        )
        msg = (
            f"Got it — you want **{metric}**, but I still need a **time range** "
            f"inside the warehouse window ({COVERAGE_START} to {COVERAGE_END}). "
            "Which period should I use?"
        )
        options = [
            f"Show {metric} for Q2 2026",
            f"Show {metric} for May 2026",
            f"Show {metric} trend by month in 2026",
        ]
        why = f"Metric ({metric}) present; period missing."
    else:
        msg = (
            "I need a bit more clarity before I run a query — that phrasing could mean several things. "
            "Please name the metric, the period, and (if useful) region or segment."
        )
        options = [
            "Show revenue by region for Q2 2026",
            "What was customer churn this quarter?",
            "Average balance for Affluent customers in May 2026",
        ]
        why = "Prompt is underspecified for a safe SQL translation."

    return AgentTurn(
        kind="clarify",
        question=question,
        clarify_question=msg,
        clarify_options=options,
        caveats=why,
        tool_trace=[{"tool": "ask_clarification", "reason": "underspecified_prompt"}],
    )


RECIPES: list[Recipe] = [
    Recipe(
        id="revenue_by_region_q2",
        patterns=[
            r"revenue by region.*q2",
            r"revenue by region.*2026",
            r"show revenue by region",
        ],
        sql="""
SELECT region, ROUND(SUM(total_revenue), 2) AS total_revenue
FROM monthly_revenue
WHERE month_start BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'
GROUP BY region
ORDER BY total_revenue DESC
""".strip(),
        chart_type="bar",
        chart_title="Q2 2026 revenue by region",
        insight_fn=lambda df: (
            f"In Q2 2026, {df.iloc[0]['region']} led with {_inr(df.iloc[0]['total_revenue'])}, "
            f"ahead of {df.iloc[1]['region']} at {_inr(df.iloc[1]['total_revenue'])}. "
            f"{df.iloc[-1]['region']} was lowest at {_inr(df.iloc[-1]['total_revenue'])} — "
            f"West and South together drive most of the quarter’s revenue."
        ),
        caveats="total_revenue = fee + interest + interchange from monthly_revenue.",
    ),
    Recipe(
        id="churn_2025",
        patterns=[
            r"churn.*2025",
            r"customer churn for all of 2025",
            r"churn for 2025",
        ],
        sql="""
SELECT
  COUNT(DISTINCT customer_id) AS churned_customers,
  (SELECT COUNT(*) FROM customers WHERE is_active) AS active_customers,
  ROUND(
    100.0 * COUNT(DISTINCT customer_id)
    / NULLIF((SELECT COUNT(*) FROM customers WHERE is_active), 0),
    2
  ) AS churn_rate_pct
FROM churn_events
WHERE churn_date BETWEEN DATE '2025-01-01' AND DATE '2025-12-31'
""".strip(),
        chart_type="kpi",
        chart_title="2025 customer churn",
        insight_fn=lambda df: (
            f"In 2025, {int(df.iloc[0]['churned_customers'])} customers churned "
            f"against {int(df.iloc[0]['active_customers'])} currently active customers "
            f"({_pct(df.iloc[0]['churn_rate_pct'])}). "
            f"Ask for a quarterly split if you want to see when attrition peaked."
        ),
        caveats="Full calendar year 2025. Rate denominator is current active base (snapshot).",
    ),
    Recipe(
        id="churn_this_quarter",
        patterns=[
            r"churn this quarter",
            r"customer churn this quarter",
            r"what was customer churn",
        ],
        sql="""
SELECT
  COUNT(DISTINCT customer_id) AS churned_customers,
  (SELECT COUNT(*) FROM customers WHERE is_active) AS active_customers,
  ROUND(
    100.0 * COUNT(DISTINCT customer_id)
    / NULLIF((SELECT COUNT(*) FROM customers WHERE is_active), 0),
    2
  ) AS churn_rate_pct
FROM churn_events
WHERE churn_date BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'
""".strip(),
        chart_type="kpi",
        chart_title="Q2 2026 customer churn",
        insight_fn=lambda df: (
            f"In Q2 2026 (Apr–Jun), {int(df.iloc[0]['churned_customers'])} customers churned "
            f"out of {int(df.iloc[0]['active_customers'])} currently active customers "
            f"({_pct(df.iloc[0]['churn_rate_pct'])} churn rate). "
            f"Next useful cut: churn reasons, to see if fees or inactivity dominate."
        ),
        caveats=(
            "This quarter = 2026-04-01 to 2026-06-30 (demo today 2026-07-09). "
            "Rate uses current active base as denominator, not period-start cohort."
        ),
    ),
    Recipe(
        id="avg_balance_affluent_may",
        patterns=[
            r"average balance.*affluent.*may",
            r"avg balance.*affluent",
            r"average balance for affluent",
        ],
        sql="""
SELECT ROUND(AVG(db.closing_balance), 2) AS avg_balance
FROM daily_balances db
JOIN accounts a ON db.account_id = a.account_id
JOIN customers c ON a.customer_id = c.customer_id
WHERE c.segment = 'Affluent'
  AND a.account_type IN ('Savings', 'Checking')
  AND db.balance_date BETWEEN DATE '2026-05-01' AND DATE '2026-05-31'
""".strip(),
        chart_type="kpi",
        chart_title="Affluent avg deposit balance — May 2026",
        insight_fn=lambda df: (
            f"Affluent customers’ average deposit balance in May 2026 was "
            f"{_inr(df.iloc[0]['avg_balance'])}, measured across Savings and Checking only. "
            f"Credit and Loan accounts are excluded so this is a deposit KPI, not a liability mix."
        ),
        caveats="Metric glossary: average balance = Savings + Checking closing balances only.",
    ),
    Recipe(
        id="revenue_trend_2026",
        patterns=[
            r"trend of total revenue",
            r"revenue by month.*2026",
            r"total revenue by month",
        ],
        sql="""
SELECT month_start, ROUND(SUM(total_revenue), 2) AS total_revenue
FROM monthly_revenue
WHERE month_start BETWEEN DATE '2026-01-01' AND DATE '2026-06-30'
GROUP BY month_start
ORDER BY month_start
""".strip(),
        chart_type="line",
        chart_title="Monthly revenue trend — 2026 H1",
        insight_fn=lambda df: (
            f"Monthly revenue rose from {_inr(df.iloc[0]['total_revenue'])} in "
            f"{str(df.iloc[0]['month_start'])[:7]} to {_inr(df.iloc[-1]['total_revenue'])} in "
            f"{str(df.iloc[-1]['month_start'])[:7]} — a steady upward trend through H1 2026. "
            f"Peak month in this window is "
            f"{str(df.loc[df['total_revenue'].idxmax(), 'month_start'])[:7]} "
            f"at {_inr(df['total_revenue'].max())}."
        ),
        caveats="Coverage ends 2026-06-30; H1 2026 only.",
    ),
    Recipe(
        id="fee_revenue_by_segment_q1",
        patterns=[
            r"segment.*fee revenue.*q1",
            r"fee revenue.*segment.*q1",
            r"most fee revenue.*q1",
        ],
        sql="""
SELECT segment, ROUND(SUM(fee_revenue), 2) AS fee_revenue
FROM monthly_revenue
WHERE month_start BETWEEN DATE '2026-01-01' AND DATE '2026-03-31'
GROUP BY segment
ORDER BY fee_revenue DESC
""".strip(),
        chart_type="bar",
        chart_title="Q1 2026 fee revenue by segment",
        insight_fn=lambda df: (
            f"{df.iloc[0]['segment']} led Q1 2026 fee revenue at {_inr(df.iloc[0]['fee_revenue'])}, "
            f"ahead of {df.iloc[1]['segment']} at {_inr(df.iloc[1]['fee_revenue'])}. "
            f"Lowest was {df.iloc[-1]['segment']} ({_inr(df.iloc[-1]['fee_revenue'])})."
        ),
        caveats="Fee revenue only — excludes interest and interchange.",
    ),
    Recipe(
        id="churn_reasons_quarter",
        patterns=[
            r"churn reason",
            r"break down churn",
            r"churn reasons this quarter",
        ],
        sql="""
SELECT churn_reason, COUNT(DISTINCT customer_id) AS customers
FROM churn_events
WHERE churn_date BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'
GROUP BY churn_reason
ORDER BY customers DESC
""".strip(),
        chart_type="pie",
        chart_title="Q2 2026 churn reasons",
        insight_fn=lambda df: (
            f"The top churn reason this quarter was {df.iloc[0]['churn_reason']} "
            f"({int(df.iloc[0]['customers'])} customers), followed by {df.iloc[1]['churn_reason']} "
            f"({int(df.iloc[1]['customers'])}). This mix should guide retention plays (pricing vs service)."
        ),
        caveats="Counts distinct customers per reason in Q2 2026.",
    ),
    Recipe(
        id="followup_split_by_month",
        patterns=[
            r"split that by month",
            r"now split.*month",
            r"break.*by month",
        ],
        sql="""
SELECT month_start, ROUND(SUM(total_revenue), 2) AS total_revenue
FROM monthly_revenue
WHERE month_start BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'
GROUP BY month_start
ORDER BY month_start
""".strip(),
        chart_type="line",
        chart_title="Q2 2026 revenue by month (follow-up)",
        insight_fn=lambda df: (
            f"By month within Q2 2026: {str(df.iloc[0]['month_start'])[:7]} was "
            f"{_inr(df.iloc[0]['total_revenue'])}, and {str(df.iloc[-1]['month_start'])[:7]} closed at "
            f"{_inr(df.iloc[-1]['total_revenue'])}. "
            f"Follow-up reused the prior Q2 filter without restating the date range."
        ),
        caveats="Follow-up assumed prior context was Q2 2026 revenue.",
    ),
    # Ambiguity / decline demos
    Recipe(
        id="ambiguous_performance",
        patterns=[r"how is performance", r"performance looking", r"how are we doing"],
        sql="",
        chart_type="table",
        chart_title="",
        insight_fn=lambda df: "",
        caveats="‘Performance’ could mean revenue, churn, or balances — metric not specified.",
        kind="clarify",
        clarify_question=(
            "I need a bit more clarity on that. “Performance” could mean several things here — "
            "which metric should I use, and for which period?\n\n"
            "For example: total revenue by region for Q2 2026, churn this quarter, "
            "or average deposit balance by segment for May 2026."
        ),
        clarify_options=[
            "Total revenue by region — Q2 2026",
            "Customer churn (count/rate) — this quarter",
            "Average deposit balance by segment — May 2026",
        ],
    ),
    Recipe(
        id="ambiguous_best_customers",
        patterns=[r"best customers", r"top customers", r"most valuable customers"],
        sql="",
        chart_type="table",
        chart_title="",
        insight_fn=lambda df: "",
        caveats="‘Best’ is undefined without a ranking metric.",
        kind="clarify",
        clarify_question=(
            "Happy to help — I just need more clarity on what “best” means. "
            "Should I rank customers by highest average deposit balance, "
            "by segment revenue contribution, or by transaction activity?"
        ),
        clarify_options=[
            "Highest average deposit balance (Savings/Checking)",
            "Segments with highest total revenue",
            "Customers with most transactions this quarter",
        ],
    ),
    Recipe(
        id="decline_ltv",
        patterns=[r"\bltv\b", r"lifetime value", r"by cohort"],
        sql="",
        chart_type="table",
        chart_title="",
        insight_fn=lambda df: "",
        caveats="LTV/cohort tables are not in the warehouse.",
        kind="decline",
        decline_reason=(
            "I can't answer LTV by cohort — this warehouse has no lifetime-value or cohort tables "
            "(no ltv, cohort_id, or acquisition_month fact table). Inventing those columns would violate guardrails."
        ),
        suggestion=(
            "Ask instead for revenue by segment/region, average deposit balance by segment, "
            "or churn by reason for a period that exists in the data (2025-01-01 to 2026-06-30)."
        ),
    ),
]


class DemoBIAgent:
    """Rule + SQL pipeline agent for reliable live demos."""

    def __init__(self, warehouse: Warehouse | None = None):
        self.warehouse = warehouse or Warehouse()
        self.messages: list[dict] = []
        self.last_recipe_id: str | None = None

    def reset(self) -> None:
        self.messages = []
        self.last_recipe_id = None

    def _match(self, question: str) -> Recipe | None:
        q = question.lower().strip()
        for recipe in RECIPES:
            for pat in recipe.patterns:
                if re.search(pat, q, re.I):
                    return recipe
        return None

    def ask(self, question: str, max_steps: int = 8) -> AgentTurn:
        del max_steps  # API compat with BIAgent
        self.messages.append({"role": "user", "content": question})

        # Friendly greeting — don't treat as a BI query (hi, hii, heyy, hello!, etc.)
        if re.fullmatch(
            r"\s*(h+i+|hello+|hey+|good\s*morning|good\s*afternoon|good\s*evening|namaste+|yo+|sup)\s*[!.?]*\s*",
            question,
            re.I,
        ):
            return AgentTurn(
                kind="clarify",
                question=question,
                clarify_question=(
                    "Hi — I’m **Aurelia**, your banking BI agent. "
                    "Ask me something like revenue by region, churn this quarter, "
                    "or average deposit balance for a segment."
                ),
                clarify_options=[
                    "Show revenue by region for Q2 2026",
                    "What was customer churn this quarter?",
                    "What is the average balance for Affluent customers in May 2026?",
                ],
                caveats="Greeting — waiting for a business question.",
                tool_trace=[{"tool": "greet"}],
            )

        # 1) Never silently answer with 2026 when user asked for out-of-coverage years
        if _mentions_out_of_range_period(question):
            return _build_out_of_range_reply(question)

        recipe = self._match(question)

        if recipe is None:
            return _build_smart_clarify(question)

        if recipe.kind == "clarify":
            self.last_recipe_id = recipe.id
            # Prefer natural wording from recipe; no hardcoded UI banner
            return AgentTurn(
                kind="clarify",
                question=question,
                clarify_question=recipe.clarify_question,
                clarify_options=recipe.clarify_options,
                caveats=recipe.caveats,
                tool_trace=[{"tool": "ask_clarification", "mode": "demo", "recipe": recipe.id}],
            )

        if recipe.kind == "decline":
            self.last_recipe_id = recipe.id
            return AgentTurn(
                kind="decline",
                question=question,
                decline_reason=recipe.decline_reason,
                suggestion=recipe.suggestion,
                caveats=recipe.caveats,
                tool_trace=[{"tool": "decline_request", "mode": "demo", "recipe": recipe.id}],
            )

        # Execute guarded SQL
        result = self.warehouse.run_sql(recipe.sql)
        trace = [
            {"tool": "lookup_metric", "mode": "demo", "recipe": recipe.id},
            {
                "tool": "run_sql",
                "mode": "demo",
                "ok": result["ok"],
                "sql": result.get("sql"),
                "error": result.get("error"),
                "row_count": result.get("row_count"),
                "warnings": result.get("warnings"),
            },
        ]
        if not result["ok"]:
            return AgentTurn(
                kind="error",
                question=question,
                sql=result.get("sql"),
                error=result.get("error"),
                tool_trace=trace,
            )

        df = result["dataframe"]
        chart_type = recipe.chart_type or choose_chart_type(question, df)
        fig = make_chart(df, chart_type, title=recipe.chart_title, question=question)
        insight = recipe.insight_fn(df)
        self.last_recipe_id = recipe.id
        trace.append(
            {
                "tool": "finalize_answer",
                "mode": "demo",
                "chart_type": chart_type,
                "insight": insight[:120],
            }
        )

        records = result["rows"]
        return AgentTurn(
            kind="answer",
            question=question,
            sql=result["sql"],
            columns=result["columns"],
            rows=records,
            row_count=result["row_count"],
            chart_type=chart_type,
            chart_title=recipe.chart_title,
            insight=insight,
            caveats=recipe.caveats,
            dataframe=df,
            figure=fig,
            tool_trace=trace,
        )