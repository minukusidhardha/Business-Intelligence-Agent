"""Strict read-only SQL validation for the BI agent."""

from __future__ import annotations

import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from .schema import ALLOWED_COLUMNS, ALLOWED_TABLES

DEFAULT_ROW_LIMIT = 200
MAX_ROW_LIMIT = 500

_BLOCKED_KEYWORDS = re.compile(
    r"\b("
    r"INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|MERGE|"
    r"GRANT|REVOKE|ATTACH|DETACH|COPY|EXPORT|IMPORT|CALL|EXECUTE|PRAGMA|"
    r"INSTALL|LOAD|SET|RESET|VACUUM|CHECKPOINT|"
    r"INTO\s+OUTFILE|LOAD_EXTENSION"
    r")\b",
    re.IGNORECASE,
)

# UPDATE BY is blocked via UPDATE; keep word-boundary safe list above.


@dataclass
class ValidationResult:
    ok: bool
    sql: str | None
    error: str | None = None
    warnings: list[str] | None = None


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"--.*?$", " ", sql, flags=re.MULTILINE)
    return sql.strip()


def _table_alias_map(tree: exp.Expression) -> dict[str, str]:
    """Map alias -> real table name for base tables."""
    mapping: dict[str, str] = {}
    for t in tree.find_all(exp.Table):
        real = (t.name or "").lower()
        alias = (t.alias_or_name or "").lower()
        if real in {x.lower() for x in ALLOWED_TABLES}:
            mapping[alias] = real
            mapping[real] = real
    return mapping


def _select_output_aliases(tree: exp.Expression) -> set[str]:
    """Names introduced via AS alias in SELECT lists (safe to reference later)."""
    aliases: set[str] = set()
    for sel in tree.find_all(exp.Select):
        for projection in sel.expressions:
            if isinstance(projection, exp.Alias) and projection.alias:
                aliases.add(projection.alias.lower())
    return aliases


def _ensure_limit(sql: str, limit: int = DEFAULT_ROW_LIMIT) -> str:
    try:
        tree = sqlglot.parse_one(sql, read="duckdb")
    except Exception:
        if re.search(r"\bLIMIT\b", sql, re.IGNORECASE):
            return sql
        return f"SELECT * FROM ({sql.rstrip(';')}) AS _guarded LIMIT {limit}"

    limit_node = tree.args.get("limit")
    if limit_node is not None:
        try:
            expr = getattr(limit_node, "expression", None)
            raw = getattr(expr, "this", None) if expr is not None else None
            if isinstance(raw, int) and raw > MAX_ROW_LIMIT:
                tree = tree.limit(MAX_ROW_LIMIT)
        except Exception:
            pass
        return tree.sql(dialect="duckdb")

    return tree.limit(min(limit, MAX_ROW_LIMIT)).sql(dialect="duckdb")


def validate_sql(sql: str, row_limit: int = DEFAULT_ROW_LIMIT) -> ValidationResult:
    """
    Validate that SQL is a single read-only SELECT/WITH query using only
    known tables/columns. Inject/clamp LIMIT.
    """
    if not sql or not sql.strip():
        return ValidationResult(False, None, "Empty SQL.")

    cleaned = _strip_comments(sql).rstrip(";").strip()

    if ";" in cleaned:
        return ValidationResult(
            False, None, "Multiple statements are not allowed. Provide a single SELECT."
        )

    if _BLOCKED_KEYWORDS.search(cleaned):
        return ValidationResult(
            False,
            None,
            "Blocked: only read-only SELECT/WITH queries are allowed "
            "(no DDL/DML/admin statements).",
        )

    if not re.match(r"^(WITH|SELECT)\b", cleaned, re.IGNORECASE):
        return ValidationResult(
            False, None, "Query must be a SELECT or WITH ... SELECT statement."
        )

    try:
        trees = sqlglot.parse(cleaned, read="duckdb")
    except Exception as e:
        return ValidationResult(False, None, f"SQL parse error: {e}")

    if len(trees) != 1 or trees[0] is None:
        return ValidationResult(False, None, "Could not parse a single SQL statement.")

    tree = trees[0]

    if tree.find(exp.Select) is None:
        return ValidationResult(False, None, "Only SELECT queries are allowed.")

    for bad in (exp.Delete, exp.Insert, exp.Update, exp.Drop, exp.Create, exp.Command):
        if tree.find(bad):
            return ValidationResult(
                False, None, f"Forbidden statement type: {bad.__name__}"
            )

    cte_names = {
        cte.alias.lower()
        for cte in tree.find_all(exp.CTE)
        if cte.alias
    }

    tables: set[str] = set()
    for t in tree.find_all(exp.Table):
        name = (t.name or "").lower()
        if name:
            tables.add(name)

    unknown_tables = sorted(
        t for t in tables if t not in {x.lower() for x in ALLOWED_TABLES} and t not in cte_names
    )
    if unknown_tables:
        return ValidationResult(
            False,
            None,
            f"Unknown table(s): {', '.join(unknown_tables)}. "
            f"Allowed: {', '.join(sorted(ALLOWED_TABLES))}.",
        )

    alias_map = _table_alias_map(tree)
    output_aliases = _select_output_aliases(tree)
    allowed_flat = {c.lower() for cols in ALLOWED_COLUMNS.values() for c in cols}

    invented: set[str] = set()
    for col in tree.find_all(exp.Column):
        col_name = (col.name or "").lower()
        table_name = (col.table or "").lower()
        if not col_name or col_name == "*":
            continue

        # Skip if this Column node is the alias target itself (shouldn't happen)
        # Allow references to SELECT aliases / CTE outputs
        if col_name in output_aliases and not table_name:
            continue

        if table_name:
            if table_name in cte_names:
                continue
            real = alias_map.get(table_name, table_name)
            if real in cte_names:
                continue
            if real not in {x.lower() for x in ALLOWED_TABLES}:
                # Unknown qualifier — if not a known alias, flag the column
                if col_name not in allowed_flat and col_name not in output_aliases:
                    invented.add(f"{table_name}.{col_name}")
                continue
            allowed = {c.lower() for c in ALLOWED_COLUMNS[[k for k in ALLOWED_COLUMNS if k.lower() == real][0]]}
            if col_name not in allowed:
                invented.add(f"{real}.{col_name}")
        else:
            # Unqualified column: must be a real schema column or a select alias
            if col_name not in allowed_flat and col_name not in output_aliases:
                invented.add(col_name)

    if invented:
        return ValidationResult(
            False,
            None,
            f"Hallucinated or unknown column(s): {', '.join(sorted(invented))}. "
            "Use only columns from the provided schema.",
        )

    limited = _ensure_limit(cleaned, row_limit)
    warnings: list[str] = []
    if not re.search(r"\bLIMIT\b", cleaned, re.IGNORECASE):
        warnings.append(f"Applied row limit of {min(row_limit, MAX_ROW_LIMIT)}.")

    return ValidationResult(True, limited, None, warnings)