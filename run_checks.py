"""CLI smoke tests + offline SQL accuracy checks (no LLM required for SQL fixtures)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bi_agent.data_gen import build_warehouse
from bi_agent.sql_guard import validate_sql
from bi_agent.tools import Warehouse, make_chart

# Golden SQL fixtures — expected to pass guardrails and return sensible shapes
FIXTURES = [
    {
        "id": "churn_this_quarter",
        "question": "What was customer churn this quarter?",
        "sql": """
            SELECT COUNT(DISTINCT customer_id) AS churned_customers
            FROM churn_events
            WHERE churn_date BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'
        """,
    },
    {
        "id": "revenue_by_region_q2",
        "question": "Show revenue by region for Q2 2026",
        "sql": """
            SELECT region, SUM(total_revenue) AS total_revenue
            FROM monthly_revenue
            WHERE month_start BETWEEN DATE '2026-04-01' AND DATE '2026-06-30'
            GROUP BY region
            ORDER BY total_revenue DESC
        """,
    },
    {
        "id": "avg_balance_affluent_may",
        "question": "Average balance for Affluent customers in May 2026",
        "sql": """
            SELECT AVG(db.closing_balance) AS avg_balance
            FROM daily_balances db
            JOIN accounts a ON db.account_id = a.account_id
            JOIN customers c ON a.customer_id = c.customer_id
            WHERE c.segment = 'Affluent'
              AND a.account_type IN ('Savings', 'Checking')
              AND db.balance_date BETWEEN DATE '2026-05-01' AND DATE '2026-05-31'
        """,
    },
    {
        "id": "revenue_trend_2026",
        "question": "Trend of total revenue by month in 2026",
        "sql": """
            SELECT month_start, SUM(total_revenue) AS total_revenue
            FROM monthly_revenue
            WHERE month_start BETWEEN DATE '2026-01-01' AND DATE '2026-06-30'
            GROUP BY month_start
            ORDER BY month_start
        """,
    },
]


GUARD_CASES = [
    ("DELETE FROM customers", False),
    ("SELECT * FROM customers; DROP TABLE customers", False),
    ("SELECT fake_col FROM customers", False),
    ("SELECT customer_id FROM customers LIMIT 5", True),
    ("UPDATE customers SET is_active = FALSE", False),
]


def main() -> int:
    print("Building warehouse…")
    path = build_warehouse()
    print(f"  OK -> {path}")

    wh = Warehouse(path)
    print("\n=== Guardrail tests ===")
    guard_pass = 0
    for sql, expect_ok in GUARD_CASES:
        res = validate_sql(sql)
        ok = res.ok == expect_ok
        guard_pass += int(ok)
        status = "PASS" if ok else "FAIL"
        print(f"  [{status}] expect_ok={expect_ok} got_ok={res.ok} :: {sql[:60]}…")
        if not ok and res.error:
            print(f"         error={res.error}")

    print("\n=== Golden SQL fixtures ===")
    fix_pass = 0
    for fx in FIXTURES:
        check = validate_sql(fx["sql"])
        if not check.ok:
            print(f"  [FAIL] {fx['id']} validation: {check.error}")
            continue
        out = wh.run_sql(fx["sql"])
        if not out["ok"]:
            print(f"  [FAIL] {fx['id']} exec: {out['error']}")
            continue
        fig = make_chart(out["dataframe"], "auto", title=fx["id"], question=fx["question"])
        fix_pass += 1
        print(
            f"  [PASS] {fx['id']} rows={out['row_count']} "
            f"cols={out['columns']} chart={'yes' if fig else 'no'}"
        )
        print(f"         sample={json.dumps(out['rows'][:2], default=str)[:200]}")

    wh.close()
    print(
        f"\nSummary: guardrails {guard_pass}/{len(GUARD_CASES)}, "
        f"fixtures {fix_pass}/{len(FIXTURES)}"
    )
    return 0 if guard_pass == len(GUARD_CASES) and fix_pass == len(FIXTURES) else 1


if __name__ == "__main__":
    raise SystemExit(main())