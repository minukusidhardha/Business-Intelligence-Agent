"""Metric glossary for banking BI — definitions the agent must follow."""

from __future__ import annotations

from typing import Any

METRICS: dict[str, dict[str, Any]] = {
    "active_customer": {
        "name": "Active customer",
        "definition": (
            "A customer with is_active = TRUE in the customers table "
            "(current snapshot). For period activity, prefer customers with "
            "at least one transaction in the period."
        ),
        "sql_hint": "COUNT(*) FILTER (WHERE is_active) FROM customers",
        "aliases": ["active customers", "active users", "active base"],
    },
    "churn": {
        "name": "Churn (count)",
        "definition": (
            "Number of distinct customers with a row in churn_events in the period."
        ),
        "sql_hint": (
            "SELECT COUNT(DISTINCT customer_id) FROM churn_events "
            "WHERE churn_date BETWEEN :start AND :end"
        ),
        "aliases": ["churned customers", "customer churn count", "attrition count"],
    },
    "churn_rate": {
        "name": "Churn rate",
        "definition": (
            "Churned customers in the period divided by active customers at the "
            "start of the period (or current active base if start snapshot is unavailable). "
            "Express as a percentage. Always state the denominator used."
        ),
        "sql_hint": (
            "churned / NULLIF(active_at_period_start, 0). "
            "For this warehouse, use current active customers as denominator and note the caveat."
        ),
        "aliases": ["attrition rate", "churn %", "customer churn rate"],
    },
    "revenue": {
        "name": "Revenue",
        "definition": (
            "total_revenue from monthly_revenue = fee_revenue + interest_revenue + "
            "interchange_revenue. Do not invent revenue from transactions."
        ),
        "sql_hint": "SUM(total_revenue) FROM monthly_revenue",
        "aliases": ["total revenue", "income", "bank revenue"],
    },
    "fee_revenue": {
        "name": "Fee revenue",
        "definition": "Fees collected; column fee_revenue in monthly_revenue.",
        "sql_hint": "SUM(fee_revenue) FROM monthly_revenue",
        "aliases": ["fees", "fee income"],
    },
    "interest_revenue": {
        "name": "Interest revenue",
        "definition": "Interest income; column interest_revenue in monthly_revenue.",
        "sql_hint": "SUM(interest_revenue) FROM monthly_revenue",
        "aliases": ["interest income", "NII proxy"],
    },
    "average_balance": {
        "name": "Average balance",
        "definition": (
            "Average of closing_balance for deposit accounts only "
            "(account_type IN ('Savings','Checking')) over the selected dates "
            "in daily_balances. Exclude Credit/Loan (those balances are liabilities). "
            "For a segment, join accounts -> customers and filter segment."
        ),
        "sql_hint": (
            "AVG(closing_balance) FROM daily_balances db "
            "JOIN accounts a ON db.account_id = a.account_id "
            "JOIN customers c ON a.customer_id = c.customer_id "
            "WHERE a.account_type IN ('Savings','Checking')"
        ),
        "aliases": ["avg balance", "mean balance", "average account balance"],
    },
    "aum": {
        "name": "AUM / total balances",
        "definition": (
            "Sum of closing_balance on a given date (or average daily sum over a period). "
            "Clarify snapshot date vs period average if ambiguous."
        ),
        "sql_hint": "SUM(closing_balance) FROM daily_balances WHERE balance_date = :date",
        "aliases": ["assets under management", "total balances", "deposit balances"],
    },
    "transaction_volume": {
        "name": "Transaction volume",
        "definition": "SUM(amount) of transactions in the period (optionally by txn_type).",
        "sql_hint": "SUM(amount) FROM transactions WHERE txn_date BETWEEN :start AND :end",
        "aliases": ["txn volume", "payment volume", "spend volume"],
    },
    "transaction_count": {
        "name": "Transaction count",
        "definition": "COUNT(*) of transactions in the period.",
        "sql_hint": "COUNT(*) FROM transactions WHERE txn_date BETWEEN :start AND :end",
        "aliases": ["txn count", "number of transactions"],
    },
    "customer_count": {
        "name": "Customer count",
        "definition": "COUNT(DISTINCT customer_id) from customers, optionally filtered.",
        "sql_hint": "COUNT(*) FROM customers",
        "aliases": ["number of customers", "customer base", "how many customers"],
    },
    "this_quarter": {
        "name": "This quarter (demo calendar)",
        "definition": (
            "Demo 'today' is 2026-07-09, so 'this quarter' = 2026-Q2 "
            "(2026-04-01 through 2026-06-30) unless the user names another quarter."
        ),
        "sql_hint": "Filter dates BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'",
        "aliases": ["current quarter", "q2", "this q"],
    },
}


def glossary_prompt_block() -> str:
    lines = ["## Metric glossary (use these definitions exactly)"]
    for key, meta in METRICS.items():
        lines.append(f"- **{meta['name']}** (`{key}`): {meta['definition']}")
        lines.append(f"  SQL hint: {meta['sql_hint']}")
    return "\n".join(lines)


def lookup_metric(query: str) -> list[dict[str, Any]]:
    """Fuzzy-ish glossary lookup by name/alias/key."""
    q = query.lower().strip()
    hits: list[dict[str, Any]] = []
    for key, meta in METRICS.items():
        haystack = " ".join(
            [key, meta["name"], " ".join(meta.get("aliases", []))]
        ).lower()
        if q in haystack or any(tok and tok in haystack for tok in q.split()):
            hits.append({"key": key, **meta})
    # Prefer exact-ish matches first
    hits.sort(key=lambda h: 0 if q in h["name"].lower() or q == h["key"] else 1)
    return hits[:8]


def all_metrics() -> list[dict[str, Any]]:
    return [{"key": k, **v} for k, v in METRICS.items()]