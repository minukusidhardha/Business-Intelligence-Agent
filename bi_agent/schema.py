"""Warehouse schema, table descriptions, and allowed columns for the BI agent."""

from __future__ import annotations

SCHEMA_DDL = """
-- Digital bank analytics warehouse (DuckDB)
-- Grain notes are critical for correct joins and aggregations.

CREATE OR REPLACE TABLE customers (
    customer_id       VARCHAR PRIMARY KEY,  -- unique customer
    full_name         VARCHAR,
    email             VARCHAR,
    region            VARCHAR,              -- North | South | East | West | Central
    segment           VARCHAR,              -- Retail | Affluent | SME | Private
    acquisition_channel VARCHAR,            -- App | Branch | Partner | Referral
    signup_date       DATE,
    is_active         BOOLEAN,              -- currently active flag (point-in-time snapshot)
    risk_tier         VARCHAR               -- Low | Medium | High
);

CREATE OR REPLACE TABLE accounts (
    account_id        VARCHAR PRIMARY KEY,
    customer_id       VARCHAR,              -- FK -> customers
    account_type      VARCHAR,              -- Savings | Checking | Credit | Loan
    opened_date       DATE,
    status            VARCHAR,              -- Open | Closed | Frozen
    currency          VARCHAR               -- INR
);

CREATE OR REPLACE TABLE daily_balances (
    balance_date      DATE,
    account_id        VARCHAR,              -- FK -> accounts
    closing_balance   DOUBLE,               -- end-of-day balance in INR
    PRIMARY KEY (balance_date, account_id)
);

CREATE OR REPLACE TABLE transactions (
    txn_id            VARCHAR PRIMARY KEY,
    account_id        VARCHAR,              -- FK -> accounts
    txn_date          DATE,
    txn_type          VARCHAR,              -- Credit | Debit
    category          VARCHAR,              -- Salary | Transfer | Merchant | ATM | Fee | Interest | EMI
    amount            DOUBLE,               -- always positive; use txn_type for direction
    channel           VARCHAR               -- App | UPI | Card | Branch | ATM
);

CREATE OR REPLACE TABLE monthly_revenue (
    month_start       DATE,                 -- first day of month
    region            VARCHAR,
    segment           VARCHAR,
    fee_revenue       DOUBLE,               -- fees collected
    interest_revenue  DOUBLE,               -- interest income
    interchange_revenue DOUBLE,             -- card interchange
    total_revenue     DOUBLE,               -- fee + interest + interchange
    PRIMARY KEY (month_start, region, segment)
);

CREATE OR REPLACE TABLE churn_events (
    customer_id       VARCHAR,              -- FK -> customers
    churn_date        DATE,                 -- date customer was marked churned
    churn_reason      VARCHAR,              -- Competitor | Fees | Service | Inactivity | Other
    PRIMARY KEY (customer_id, churn_date)
);
"""

TABLE_DESCRIPTIONS = {
    "customers": (
        "Customer master. One row per customer. Use for counts, segments, regions, "
        "and joining to accounts/churn. is_active is a current snapshot flag."
    ),
    "accounts": (
        "Deposit/credit/loan accounts. Multiple accounts per customer are possible. "
        "Join to customers on customer_id and to balances/transactions on account_id."
    ),
    "daily_balances": (
        "End-of-day account balances. Use for average balance, AUM, and balance trends. "
        "Always filter by balance_date range. Join accounts to get customer/segment."
    ),
    "transactions": (
        "Posted transactions. amount is always positive; Credit increases balance, Debit decreases. "
        "Use for spend analysis, activity, and volume by category/channel."
    ),
    "monthly_revenue": (
        "Pre-aggregated monthly revenue by region and segment. Prefer this table for "
        "revenue questions (faster and consistent). total_revenue = fee + interest + interchange."
    ),
    "churn_events": (
        "One row when a customer churns. Use for churn counts and rates. "
        "Churn rate = churned customers in period / active customers at period start."
    ),
}

# Canonical allow-list used by SQL guardrails
ALLOWED_COLUMNS: dict[str, set[str]] = {
    "customers": {
        "customer_id",
        "full_name",
        "email",
        "region",
        "segment",
        "acquisition_channel",
        "signup_date",
        "is_active",
        "risk_tier",
    },
    "accounts": {
        "account_id",
        "customer_id",
        "account_type",
        "opened_date",
        "status",
        "currency",
    },
    "daily_balances": {
        "balance_date",
        "account_id",
        "closing_balance",
    },
    "transactions": {
        "txn_id",
        "account_id",
        "txn_date",
        "txn_type",
        "category",
        "amount",
        "channel",
    },
    "monthly_revenue": {
        "month_start",
        "region",
        "segment",
        "fee_revenue",
        "interest_revenue",
        "interchange_revenue",
        "total_revenue",
    },
    "churn_events": {
        "customer_id",
        "churn_date",
        "churn_reason",
    },
}

ALLOWED_TABLES = set(ALLOWED_COLUMNS.keys())

# Date coverage for the demo warehouse
DATA_COVERAGE = {
    "start_date": "2025-01-01",
    "end_date": "2026-06-30",
    "regions": ["North", "South", "East", "West", "Central"],
    "segments": ["Retail", "Affluent", "SME", "Private"],
    "account_types": ["Savings", "Checking", "Credit", "Loan"],
}


def schema_prompt_block() -> str:
    """Human-readable schema block injected into the agent system prompt."""
    lines = [
        "## Warehouse schema (DuckDB dialect)",
        "Only these tables/columns exist. Never invent columns or tables.",
        "",
        SCHEMA_DDL.strip(),
        "",
        "## Table descriptions",
    ]
    for table, desc in TABLE_DESCRIPTIONS.items():
        cols = ", ".join(sorted(ALLOWED_COLUMNS[table]))
        lines.append(f"- **{table}** ({cols}): {desc}")
    lines.append("")
    lines.append("## Data coverage")
    lines.append(
        f"- Dates: {DATA_COVERAGE['start_date']} to {DATA_COVERAGE['end_date']}"
    )
    lines.append(f"- Regions: {', '.join(DATA_COVERAGE['regions'])}")
    lines.append(f"- Segments: {', '.join(DATA_COVERAGE['segments'])}")
    lines.append(
        "- Currency amounts are INR. Prefer monthly_revenue for revenue questions."
    )
    lines.append(
        "- 'This quarter' relative to demo 'today' (2026-07-09) means 2026-Q2 "
        "(2026-04-01 to 2026-06-30) unless the user specifies otherwise."
    )
    return "\n".join(lines)