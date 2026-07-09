"""Conversational Banking BI Agent with tools, memory, and guardrails."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd
from dotenv import load_dotenv
from openai import OpenAI

from .glossary import glossary_prompt_block
from .schema import schema_prompt_block
from .tools import Warehouse, choose_chart_type, glossary_tool, make_chart

load_dotenv()

ResponseKind = Literal["answer", "clarify", "decline", "error"]


SYSTEM_PROMPT = f"""You are **Aurelia**, a Business Intelligence agent for a digital bank.
You answer business questions over a read-only analytics warehouse using tools.

{schema_prompt_block()}

{glossary_prompt_block()}

## How you work
1. If the question is ambiguous (missing time range, metric definition conflict, unclear segment/region, or multiple valid interpretations), call `ask_clarification` — do NOT guess.
2. If the question cannot be answered with this schema (e.g. competitor data, PII dumps, write operations, real-time fraud scores not in tables), call `decline_request` with a clear reason.
3. Otherwise:
   a. Optionally call `lookup_metric` to confirm definitions.
   b. Call `run_sql` with a single DuckDB SELECT/WITH query.
   c. Call `finalize_answer` with chart_type, insight (2–3 sentences), and caveats.

## SQL rules (critical — scored heavily)
- DuckDB dialect. SELECT/WITH only.
- Use ONLY listed tables/columns. Never invent columns (e.g. no `churn_score`, `ltv`, `nps`).
- Prefer `monthly_revenue` for revenue questions.
- Prefer `churn_events` for churn counts; use glossary for churn rate.
- Average balance = deposit accounts only (Savings, Checking); never average Credit/Loan.
- Demo today = 2026-07-09. "This quarter" = 2026-04-01 to 2026-06-30 (Q2 2026).
- Amounts are INR. Format insights with lakhs/crores when helpful (1 lakh=100,000; 1 crore=10,000,000).
- Always include an explicit date filter when the question implies a period.
- Keep result sets aggregated when possible (GROUP BY), not raw dumps.

## Chart rules
- Trend over time → line
- Compare categories (region/segment) → bar
- Share/mix → pie (few categories)
- Single number → kpi
- Detailed rows → table

## Insight rules
- 2–3 sentences, correct relative to the query result.
- Quote the **exact** key number(s) from the SQL result (e.g. ₹199,303.22), not rounded shortcuts like ₹1.99 L alone.
- You may add a compact scale in parentheses after the exact figure (e.g. ₹199,303.22 (₹1.99 L)).
- Include one useful comparison or driver if visible.
- Mention caveats (denominator choice, snapshot vs period, data coverage).

## Follow-ups
You receive conversation history. For "now split that by month", reuse prior metric/filters and only change the grain.
"""


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "lookup_metric",
            "description": "Look up official metric definitions (churn, revenue, average balance, etc.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Metric name or phrase to look up. Empty returns full glossary.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sql",
            "description": (
                "Execute a read-only SELECT/WITH SQL query against the warehouse. "
                "SQL is validated (SELECT-only, known columns, row limit)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {"type": "string", "description": "DuckDB SELECT/WITH query."},
                    "purpose": {
                        "type": "string",
                        "description": "Brief note on what this query answers.",
                    },
                },
                "required": ["sql"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_clarification",
            "description": (
                "Ask the user a clarifying question when the request is ambiguous. "
                "Use instead of guessing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Clear clarifying question for the user.",
                    },
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional suggested interpretations.",
                    },
                    "why": {
                        "type": "string",
                        "description": "Why clarification is needed.",
                    },
                },
                "required": ["question", "why"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "decline_request",
            "description": "Decline an unanswerable, unsafe, or out-of-scope request.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"},
                    "suggestion": {
                        "type": "string",
                        "description": "What the user could ask instead.",
                    },
                },
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finalize_answer",
            "description": (
                "Finalize after a successful run_sql. Provide chart choice and narrative insight."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "chart_type": {
                        "type": "string",
                        "enum": ["bar", "line", "pie", "kpi", "table", "auto"],
                    },
                    "chart_title": {"type": "string"},
                    "insight": {
                        "type": "string",
                        "description": "2–3 sentence business insight with key numbers.",
                    },
                    "caveats": {
                        "type": "string",
                        "description": "Important caveats (denominator, coverage, etc.).",
                    },
                },
                "required": ["chart_type", "insight"],
            },
        },
    },
]


@dataclass
class AgentTurn:
    kind: ResponseKind
    question: str
    sql: str | None = None
    columns: list[str] | None = None
    rows: list[dict[str, Any]] | None = None
    row_count: int = 0
    chart_type: str | None = None
    chart_title: str | None = None
    insight: str | None = None
    caveats: str | None = None
    clarify_question: str | None = None
    clarify_options: list[str] | None = None
    decline_reason: str | None = None
    suggestion: str | None = None
    error: str | None = None
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    dataframe: pd.DataFrame | None = None
    figure: Any = None


class BIAgent:
    """Multi-turn BI agent with tool calling and conversation memory."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        warehouse: Warehouse | None = None,
    ):
        self.api_key = api_key or os.getenv("OPENAI_API_KEY")
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4o")
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL") or None
        if not self.api_key or self.api_key.startswith("sk-your"):
            raise RuntimeError(
                "Set OPENAI_API_KEY in .env (see .env.example). "
                "Without a key the live LLM agent cannot run."
            )
        kwargs: dict[str, Any] = {"api_key": self.api_key}
        if self.base_url:
            kwargs["base_url"] = self.base_url
        self.client = OpenAI(**kwargs)
        self.warehouse = warehouse or Warehouse()
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT}
        ]
        self.last_df: pd.DataFrame | None = None
        self.last_sql: str | None = None

    def reset(self) -> None:
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.last_df = None
        self.last_sql = None

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Execute a tool; return (json_for_llm, side_channel)."""
        side: dict[str, Any] = {"tool": name, "args": args}

        if name == "lookup_metric":
            result = glossary_tool(args.get("query", ""))
            # strip large payloads
            side["result_summary"] = {"count": result.get("count", len(result.get("metrics", [])))}
            return json.dumps(result, default=str), side

        if name == "run_sql":
            sql = args.get("sql", "")
            result = self.warehouse.run_sql(sql)
            side["sql"] = result.get("sql")
            side["ok"] = result.get("ok")
            side["error"] = result.get("error")
            side["row_count"] = result.get("row_count")
            if result.get("ok"):
                self.last_df = result.get("dataframe")
                self.last_sql = result.get("sql")
                # Don't send full dataframe to LLM — send compact rows
                llm_payload = {
                    "ok": True,
                    "sql": result["sql"],
                    "columns": result["columns"],
                    "row_count": result["row_count"],
                    "rows": result["rows"][:50],
                    "warnings": result.get("warnings") or [],
                    "note": "Showing up to 50 rows. Use these exact numbers in your insight.",
                }
            else:
                llm_payload = {
                    "ok": False,
                    "error": result.get("error"),
                    "sql": result.get("sql"),
                    "hint": "Fix the SQL using only schema columns, or ask for clarification.",
                }
            return json.dumps(llm_payload, default=str), side

        if name == "ask_clarification":
            side["clarify"] = args
            return json.dumps({"status": "clarification_recorded"}), side

        if name == "decline_request":
            side["decline"] = args
            return json.dumps({"status": "decline_recorded"}), side

        if name == "finalize_answer":
            side["finalize"] = args
            return json.dumps({"status": "finalized"}), side

        return json.dumps({"error": f"Unknown tool: {name}"}), side

    def ask(self, question: str, max_steps: int = 8) -> AgentTurn:
        """Run one user turn (may include multiple tool calls)."""
        # Friendly greeting without burning API tokens (hi, hii, heyy, hello!, etc.)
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

        self.messages.append({"role": "user", "content": question})
        trace: list[dict[str, Any]] = []
        turn = AgentTurn(kind="error", question=question)

        for _ in range(max_steps):
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=self.messages,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.1,
            )
            msg = resp.choices[0].message
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content or "",
            }
            if msg.tool_calls:
                assistant_msg["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ]
            self.messages.append(assistant_msg)

            if not msg.tool_calls:
                # Plain text fallback
                turn.kind = "answer"
                turn.insight = msg.content
                turn.sql = self.last_sql
                turn.dataframe = self.last_df
                if self.last_df is not None:
                    turn.columns = list(self.last_df.columns)
                    turn.rows = self.last_df.where(pd.notnull(self.last_df), None).to_dict(
                        orient="records"
                    )
                    turn.row_count = len(self.last_df)
                    turn.chart_type = choose_chart_type(question, self.last_df)
                    turn.figure = make_chart(
                        self.last_df, turn.chart_type, title="Result", question=question
                    )
                turn.tool_trace = trace
                return turn

            stop_kind: ResponseKind | None = None
            for tc in msg.tool_calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                payload, side = self._dispatch_tool(name, args)
                trace.append(side)
                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": payload,
                    }
                )

                if name == "ask_clarification":
                    turn.kind = "clarify"
                    turn.clarify_question = args.get("question")
                    turn.clarify_options = args.get("options")
                    turn.caveats = args.get("why")
                    stop_kind = "clarify"
                elif name == "decline_request":
                    turn.kind = "decline"
                    turn.decline_reason = args.get("reason")
                    turn.suggestion = args.get("suggestion")
                    stop_kind = "decline"
                elif name == "finalize_answer":
                    turn.kind = "answer"
                    turn.sql = self.last_sql
                    turn.dataframe = self.last_df
                    turn.chart_type = args.get("chart_type") or "auto"
                    turn.chart_title = args.get("chart_title") or "Result"
                    turn.insight = args.get("insight")
                    turn.caveats = args.get("caveats")
                    if self.last_df is not None:
                        turn.columns = list(self.last_df.columns)
                        records = self.last_df.where(pd.notnull(self.last_df), None).to_dict(
                            orient="records"
                        )
                        for rec in records:
                            for k, v in list(rec.items()):
                                if hasattr(v, "isoformat"):
                                    rec[k] = v.isoformat()
                        turn.rows = records
                        turn.row_count = len(records)
                        turn.figure = make_chart(
                            self.last_df,
                            turn.chart_type or "auto",
                            title=turn.chart_title or "",
                            question=question,
                        )
                    stop_kind = "answer"
                elif name == "run_sql" and side.get("ok"):
                    turn.sql = side.get("sql")

            if stop_kind:
                turn.tool_trace = trace
                # Keep a short assistant summary in memory for follow-ups
                if stop_kind == "answer" and turn.insight:
                    self.messages.append(
                        {
                            "role": "assistant",
                            "content": f"Insight: {turn.insight}\nSQL used: {turn.sql}",
                        }
                    )
                elif stop_kind == "clarify":
                    self.messages.append(
                        {
                            "role": "assistant",
                            "content": f"Clarification needed: {turn.clarify_question}",
                        }
                    )
                elif stop_kind == "decline":
                    self.messages.append(
                        {
                            "role": "assistant",
                            "content": f"Declined: {turn.decline_reason}",
                        }
                    )
                return turn

        turn.kind = "error"
        turn.error = "Agent exceeded tool-call steps without finalizing."
        turn.tool_trace = trace
        return turn


def format_inr(n: float) -> str:
    abs_n = abs(n)
    if abs_n >= 1e7:
        return f"₹{n/1e7:.2f} Cr"
    if abs_n >= 1e5:
        return f"₹{n/1e5:.2f} L"
    return f"₹{n:,.2f}"


# Patterns that are intentionally ambiguous for the demo
AMBIGUOUS_HINTS = re.compile(
    r"\b(performance|how (are|is) we|best customers|improve|recently|lately)\b",
    re.I,
)