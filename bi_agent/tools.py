"""Read-only SQL execution and chart generation tools."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import duckdb
import pandas as pd
import plotly.graph_objects as go

from .data_gen import DB_PATH, build_warehouse
from .glossary import all_metrics, lookup_metric
from .sql_guard import DEFAULT_ROW_LIMIT, ValidationResult, validate_sql

ChartType = Literal["bar", "line", "pie", "table", "kpi", "auto"]

# Process-level singleton: one in-memory DuckDB used by the whole Streamlit process.
# Avoids "file used by another process" / "different configuration" errors.
_MEMORY_CON: duckdb.DuckDBPyConnection | None = None
_MEMORY_SOURCE: str | None = None


def ensure_db(db_path: Path | None = None) -> Path:
    path = Path(db_path) if db_path else DB_PATH
    if not path.exists():
        build_warehouse(path)
    return path


def _load_memory_db(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Load on-disk warehouse into an in-memory DuckDB (read path never locks the file)."""
    global _MEMORY_CON, _MEMORY_SOURCE
    path = ensure_db(db_path)
    src = str(path.resolve())

    if _MEMORY_CON is not None and _MEMORY_SOURCE == src:
        return _MEMORY_CON

    # Close previous memory DB if any
    if _MEMORY_CON is not None:
        try:
            _MEMORY_CON.close()
        except Exception:
            pass
        _MEMORY_CON = None

    mem = duckdb.connect(":memory:")
    # Attach disk DB briefly as read-only, copy tables, detach — file not held open
    # Escape Windows backslashes for SQL string
    sql_path = src.replace("\\", "/")
    mem.execute(f"ATTACH '{sql_path}' AS _disk (READ_ONLY)")
    tables = mem.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_catalog = '_disk' AND table_schema = 'main'"
    ).fetchall()
    for (table_name,) in tables:
        mem.execute(
            f"CREATE OR REPLACE TABLE {table_name} AS SELECT * FROM _disk.{table_name}"
        )
    mem.execute("DETACH _disk")
    _MEMORY_CON = mem
    _MEMORY_SOURCE = src
    return mem


def reload_memory_db(db_path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """Force reload after rebuild."""
    global _MEMORY_CON, _MEMORY_SOURCE
    if _MEMORY_CON is not None:
        try:
            _MEMORY_CON.close()
        except Exception:
            pass
    _MEMORY_CON = None
    _MEMORY_SOURCE = None
    return _load_memory_db(Path(db_path) if db_path else DB_PATH)


def close_all_warehouses() -> None:
    """Close the process-level memory connection (call before rebuild)."""
    global _MEMORY_CON, _MEMORY_SOURCE
    if _MEMORY_CON is not None:
        try:
            _MEMORY_CON.close()
        except Exception:
            pass
    _MEMORY_CON = None
    _MEMORY_SOURCE = None


class Warehouse:
    """Read-only warehouse backed by a process-level in-memory DuckDB copy."""

    def __init__(self, db_path: Path | None = None):
        self.path = ensure_db(db_path)
        self._closed = False
        self._con = _load_memory_db(self.path)

    def close(self) -> None:
        # Do not close the shared memory connection — other callers may use it.
        self._closed = True

    @property
    def _alive_con(self) -> duckdb.DuckDBPyConnection:
        if self._closed or _MEMORY_CON is None:
            self._con = _load_memory_db(self.path)
            self._closed = False
        return self._con

    def run_sql(self, sql: str, row_limit: int = DEFAULT_ROW_LIMIT) -> dict[str, Any]:
        """Validate + execute SQL. Returns structured result for the agent/UI."""
        check: ValidationResult = validate_sql(sql, row_limit=row_limit)
        if not check.ok:
            return {
                "ok": False,
                "error": check.error,
                "sql": sql,
                "rows": None,
                "columns": None,
                "row_count": 0,
                "warnings": check.warnings or [],
            }

        try:
            df = self._alive_con.execute(check.sql).df()
        except Exception as e:
            return {
                "ok": False,
                "error": f"Execution error: {e}",
                "sql": check.sql,
                "rows": None,
                "columns": None,
                "row_count": 0,
                "warnings": check.warnings or [],
            }

        records = df.where(pd.notnull(df), None).to_dict(orient="records")
        for rec in records:
            for k, v in list(rec.items()):
                if hasattr(v, "isoformat"):
                    rec[k] = v.isoformat()

        return {
            "ok": True,
            "error": None,
            "sql": check.sql,
            "columns": list(df.columns),
            "rows": records,
            "row_count": len(records),
            "warnings": check.warnings or [],
            "dataframe": df,
        }


def choose_chart_type(question: str, df: pd.DataFrame) -> ChartType:
    """Heuristic chart selection when model says auto or as fallback."""
    if df is None or df.empty:
        return "table"
    q = question.lower()
    ncols = len(df.columns)
    nrows = len(df)

    if nrows == 1 and ncols <= 3:
        return "kpi"

    time_cols = [
        c
        for c in df.columns
        if any(t in c.lower() for t in ("date", "month", "week", "year", "day"))
    ]
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]

    if time_cols and numeric and (
        any(w in q for w in ("trend", "over time", "month", "by month", "timeline"))
        or len(df) >= 3
    ):
        return "line"

    if any(w in q for w in ("share", "mix", "proportion", "breakdown", "% of")) and nrows <= 10:
        return "pie"

    if any(w in q for w in ("compare", "by region", "by segment", "versus", "vs", "top")):
        return "bar"

    if time_cols and numeric:
        return "line"
    if numeric and ncols >= 2:
        return "bar"
    return "table"


def make_chart(
    df: pd.DataFrame,
    chart_type: ChartType | str = "auto",
    title: str = "",
    question: str = "",
) -> go.Figure | None:
    """Build a Plotly figure suited to the result shape."""
    if df is None or df.empty:
        return None

    plot_df = df.copy()
    # Datetime / period columns → readable strings (px.line often drops traces on raw datetimes)
    for col in plot_df.columns:
        if pd.api.types.is_datetime64_any_dtype(plot_df[col]):
            plot_df[col] = plot_df[col].dt.strftime("%Y-%m")
        else:
            # ISO strings from DuckDB / serialization
            sample = plot_df[col].dropna().iloc[0] if plot_df[col].notna().any() else None
            if isinstance(sample, str) and re.match(r"^\d{4}-\d{2}-\d{2}", sample):
                plot_df[col] = plot_df[col].astype(str).str.slice(0, 7)

    ctype: ChartType = chart_type if chart_type in ("bar", "line", "pie", "table", "kpi") else "auto"  # type: ignore
    if ctype == "auto":
        ctype = choose_chart_type(question, plot_df)

    numeric = [c for c in plot_df.columns if pd.api.types.is_numeric_dtype(plot_df[c])]
    non_numeric = [c for c in plot_df.columns if c not in numeric]

    if ctype == "kpi":
        fig = go.Figure()
        n = max(1, len(plot_df.columns))
        for i, col in enumerate(plot_df.columns):
            val = plot_df.iloc[0][col]
            is_num = pd.api.types.is_number(val)
            num_val = float(val) if is_num else 0.0
            if (
                is_num
                and float(val) == int(float(val))
                and "pct" not in str(col).lower()
                and "rate" not in str(col).lower()
            ):
                fmt = ",.0f"
            else:
                fmt = ",.2f"
            fig.add_trace(
                go.Indicator(
                    mode="number",
                    value=num_val,
                    title={"text": str(col)},
                    domain={"row": 0, "column": i},
                    number={"valueformat": fmt},
                )
            )
        fig.update_layout(
            grid={"rows": 1, "columns": n, "pattern": "independent"},
            title=title or "KPI",
            height=220,
            margin=dict(l=20, r=20, t=60, b=20),
            template="plotly_white",
        )
        return fig

    if ctype == "table" or not numeric:
        fig = go.Figure(
            data=[
                go.Table(
                    header=dict(
                        values=list(plot_df.columns),
                        fill_color="#1B4F72",
                        font=dict(color="white"),
                    ),
                    cells=dict(
                        values=[plot_df[c].tolist() for c in plot_df.columns],
                        fill_color="#EBF5FB",
                    ),
                )
            ]
        )
        fig.update_layout(title=title or "Results", height=min(500, 120 + 28 * len(plot_df)))
        return fig

    y_col = numeric[0]
    x_col = non_numeric[0] if non_numeric else None
    x_vals = plot_df[x_col].astype(str).tolist() if x_col else list(range(len(plot_df)))
    y_vals = [float(v) for v in plot_df[y_col].tolist()]
    labels = [f"{v:,.2f}" for v in y_vals]

    if ctype == "line":
        fig = go.Figure(
            data=[
                go.Scatter(
                    x=x_vals,
                    y=y_vals,
                    mode="lines+markers+text",
                    text=labels,
                    textposition="top center",
                    name=y_col,
                    line=dict(width=3),
                    marker=dict(size=9),
                    hovertemplate="%{x}<br>%{y:,.2f}<extra></extra>",
                )
            ]
        )
        fig.update_layout(
            title=title or y_col,
            xaxis_title=x_col or "index",
            yaxis_title=y_col,
            yaxis_tickformat=",.2f",
            yaxis_rangemode="tozero",
        )
    elif ctype == "pie":
        fig = go.Figure(
            data=[
                go.Pie(
                    labels=x_vals if x_col else [str(i) for i in range(len(y_vals))],
                    values=y_vals,
                    textinfo="label+value",
                    texttemplate="%{label}<br>%{value:,.2f}",
                    hovertemplate="%{label}: %{value:,.2f}<extra></extra>",
                )
            ]
        )
        fig.update_layout(title=title or y_col)
    else:
        ymax = max(y_vals) if y_vals else 0
        fig = go.Figure(
            data=[
                go.Bar(
                    x=x_vals,
                    y=y_vals,
                    text=labels,
                    textposition="outside",
                    name=y_col,
                    cliponaxis=False,
                    hovertemplate="%{x}<br>%{y:,.2f}<extra></extra>",
                )
            ]
        )
        fig.update_layout(
            title=title or y_col,
            xaxis_title=x_col or "index",
            yaxis_title=y_col,
            yaxis_tickformat=",.2f",
            yaxis_range=[0, ymax * 1.18 if ymax > 0 else None],
        )

    fig.update_layout(
        template="plotly_white",
        height=420,
        margin=dict(l=40, r=20, t=60, b=40),
        yaxis_separatethousands=True,
        showlegend=False,
    )
    return fig


def glossary_tool(query: str = "") -> dict[str, Any]:
    if not query.strip():
        return {"metrics": all_metrics()}
    hits = lookup_metric(query)
    return {"query": query, "matches": hits, "count": len(hits)}
