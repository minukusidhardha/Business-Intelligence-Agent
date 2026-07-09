"""Generate a realistic banking analytics warehouse in DuckDB."""

from __future__ import annotations

import random
from datetime import date, timedelta
from pathlib import Path

import duckdb

from .schema import SCHEMA_DDL

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "bank_warehouse.duckdb"

REGIONS = ["North", "South", "East", "West", "Central"]
SEGMENTS = ["Retail", "Affluent", "SME", "Private"]
CHANNELS = ["App", "Branch", "Partner", "Referral"]
RISK = ["Low", "Medium", "High"]
ACCOUNT_TYPES = ["Savings", "Checking", "Credit", "Loan"]
TXN_CATEGORIES = ["Salary", "Transfer", "Merchant", "ATM", "Fee", "Interest", "EMI"]
TXN_CHANNELS = ["App", "UPI", "Card", "Branch", "ATM"]
CHURN_REASONS = ["Competitor", "Fees", "Service", "Inactivity", "Other"]

FIRST = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan",
    "Krishna", "Ishaan", "Ananya", "Aadhya", "Diya", "Myra", "Sara", "Anika",
    "Pari", "Anvi", "Kiara", "Prisha", "Rohan", "Kabir", "Dev", "Neha", "Priya",
]
LAST = [
    "Sharma", "Verma", "Patel", "Reddy", "Nair", "Iyer", "Khan", "Singh",
    "Gupta", "Mehta", "Joshi", "Das", "Chopra", "Malhotra", "Banerjee",
]


def _daterange(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


def build_warehouse(db_path: Path | None = None, seed: int = 42) -> Path:
    """Create (or recreate) the DuckDB warehouse with sample banking data.

    Caller should close open DuckDB connections first (see close_all_warehouses).
    Safe to call even if the file still exists: uses CREATE OR REPLACE + truncate path.
    """
    import time

    path = Path(db_path) if db_path else DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    wal = Path(str(path) + ".wal")

    # Best effort: remove DB + WAL so we start clean
    for target in (path, wal):
        if not target.exists():
            continue
        for _ in range(8):
            try:
                target.unlink()
                break
            except PermissionError:
                time.sleep(0.25)

    rng = random.Random(seed)
    # If file still locked/exists, open it and replace tables in place
    con = duckdb.connect(str(path))
    try:
        # Drop in dependency-friendly order (ignore missing)
        for table in (
            "churn_events",
            "monthly_revenue",
            "transactions",
            "daily_balances",
            "accounts",
            "customers",
        ):
            con.execute(f"DROP TABLE IF EXISTS {table}")
        con.execute(SCHEMA_DDL)
    except Exception:
        con.close()
        raise

    start = date(2025, 1, 1)
    end = date(2026, 6, 30)

    # --- customers ---
    customers = []
    for i in range(1, 501):
        cid = f"C{i:04d}"
        name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
        region = rng.choices(REGIONS, weights=[22, 25, 18, 20, 15])[0]
        segment = rng.choices(SEGMENTS, weights=[55, 25, 15, 5])[0]
        signup = start + timedelta(days=rng.randint(0, 400))
        # ~12% churned / inactive by end
        is_active = rng.random() > 0.12
        customers.append(
            (
                cid,
                name,
                f"{name.lower().replace(' ', '.')}{i}@mail.example",
                region,
                segment,
                rng.choice(CHANNELS),
                signup,
                is_active,
                rng.choices(RISK, weights=[60, 30, 10])[0],
            )
        )
    con.executemany(
        "INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        customers,
    )

    # --- accounts (1–3 per customer) ---
    accounts = []
    aid = 1
    customer_accounts: dict[str, list[str]] = {}
    for c in customers:
        cid, _, _, region, segment, _, signup, is_active, _ = c
        n_acc = 1 if segment == "Retail" else rng.randint(1, 3)
        acc_ids = []
        for _ in range(n_acc):
            account_id = f"A{aid:05d}"
            aid += 1
            atype = rng.choices(ACCOUNT_TYPES, weights=[40, 30, 20, 10])[0]
            status = "Open" if is_active or rng.random() > 0.3 else "Closed"
            accounts.append(
                (account_id, cid, atype, signup + timedelta(days=rng.randint(0, 30)), status, "INR")
            )
            acc_ids.append(account_id)
        customer_accounts[cid] = acc_ids
    con.executemany(
        "INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?)",
        accounts,
    )

    # --- daily balances (sample every 7 days for speed, plus month-ends) ---
    balance_dates = []
    cur = start
    while cur <= end:
        balance_dates.append(cur)
        cur += timedelta(days=7)
    # ensure month starts
    y, m = 2025, 1
    while date(y, m, 1) <= end:
        d = date(y, m, 1)
        if d not in balance_dates:
            balance_dates.append(d)
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1
    balance_dates = sorted(set(balance_dates))

    balances = []
    base_bal = {}
    for account_id, cid, atype, opened, status, _ in accounts:
        if atype == "Savings":
            base = rng.uniform(5_000, 250_000)
        elif atype == "Checking":
            base = rng.uniform(2_000, 80_000)
        elif atype == "Credit":
            base = -rng.uniform(0, 150_000)
        else:
            base = -rng.uniform(50_000, 2_000_000)
        base_bal[account_id] = base
        seg = next(c[4] for c in customers if c[0] == cid)
        mult = {"Retail": 1.0, "Affluent": 2.2, "SME": 3.5, "Private": 8.0}[seg]
        for d in balance_dates:
            if d < opened:
                continue
            drift = 1 + rng.uniform(-0.03, 0.04)
            val = base_bal[account_id] * mult * drift
            if status == "Closed" and d > opened + timedelta(days=180):
                val = 0.0
            balances.append((d, account_id, round(val, 2)))
    con.executemany(
        "INSERT INTO daily_balances VALUES (?, ?, ?)",
        balances,
    )

    # --- transactions (sample) ---
    txns = []
    tid = 1
    for account_id, cid, atype, opened, status, _ in accounts:
        if status == "Closed":
            continue
        n = rng.randint(8, 40)
        for _ in range(n):
            d = opened + timedelta(days=rng.randint(0, max(1, (end - opened).days)))
            if d > end:
                continue
            cat = rng.choice(TXN_CATEGORIES)
            if cat == "Salary":
                txn_type, amount = "Credit", round(rng.uniform(25_000, 200_000), 2)
            elif cat in ("Fee", "EMI", "ATM", "Merchant"):
                txn_type, amount = "Debit", round(rng.uniform(50, 15_000), 2)
            else:
                txn_type = rng.choice(["Credit", "Debit"])
                amount = round(rng.uniform(100, 50_000), 2)
            txns.append(
                (
                    f"T{tid:06d}",
                    account_id,
                    d,
                    txn_type,
                    cat,
                    amount,
                    rng.choice(TXN_CHANNELS),
                )
            )
            tid += 1
    con.executemany(
        "INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?)",
        txns,
    )

    # --- monthly revenue (deterministic-ish by region/segment) ---
    revenue_rows = []
    y, m = 2025, 1
    while date(y, m, 1) <= end:
        month_start = date(y, m, 1)
        for region in REGIONS:
            for segment in SEGMENTS:
                base = {
                    "Retail": 1.2e6,
                    "Affluent": 2.5e6,
                    "SME": 3.8e6,
                    "Private": 6.0e6,
                }[segment]
                region_mult = {
                    "North": 1.1,
                    "South": 1.25,
                    "East": 0.9,
                    "West": 1.3,
                    "Central": 0.85,
                }[region]
                # mild growth over time
                months_from_start = (y - 2025) * 12 + (m - 1)
                growth = 1 + 0.012 * months_from_start
                noise = 1 + rng.uniform(-0.05, 0.08)
                total = base * region_mult * growth * noise
                fee = total * 0.28
                interest = total * 0.52
                interchange = total * 0.20
                revenue_rows.append(
                    (
                        month_start,
                        region,
                        segment,
                        round(fee, 2),
                        round(interest, 2),
                        round(interchange, 2),
                        round(total, 2),
                    )
                )
        if m == 12:
            y, m = y + 1, 1
        else:
            m += 1
    con.executemany(
        "INSERT INTO monthly_revenue VALUES (?, ?, ?, ?, ?, ?, ?)",
        revenue_rows,
    )

    # --- churn events for inactive customers ---
    churn_rows = []
    for c in customers:
        cid, _, _, _, _, _, signup, is_active, _ = c
        if is_active:
            continue
        churn_day = signup + timedelta(days=rng.randint(60, 500))
        if churn_day > end:
            churn_day = end - timedelta(days=rng.randint(0, 60))
        if churn_day < signup:
            churn_day = signup + timedelta(days=30)
        churn_rows.append((cid, churn_day, rng.choice(CHURN_REASONS)))
    con.executemany(
        "INSERT INTO churn_events VALUES (?, ?, ?)",
        churn_rows,
    )

    con.execute("CHECKPOINT")
    con.close()
    return path


if __name__ == "__main__":
    p = build_warehouse()
    print(f"Warehouse built at {p}")
    con = duckdb.connect(str(p), read_only=True)
    for t in [
        "customers",
        "accounts",
        "daily_balances",
        "transactions",
        "monthly_revenue",
        "churn_events",
    ]:
        n = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t}: {n} rows")
    con.close()