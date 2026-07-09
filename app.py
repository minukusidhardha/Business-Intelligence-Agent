"""
Aurelia — Banking Business Intelligence Agent
Live demo UI for Agentic AI session.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bi_agent.agent import AgentTurn
from bi_agent.data_gen import build_warehouse, DB_PATH
from bi_agent.tools import Warehouse, close_all_warehouses, ensure_db, reload_memory_db
import re


def greeting_turn(question: str) -> AgentTurn | None:
    """Reply to hi/hii/hello without calling the BI agent."""
    if not re.fullmatch(
        r"\s*(h+i+|hello+|hey+|good\s*morning|good\s*afternoon|good\s*evening|namaste+|yo+|sup)\s*[!.?]*\s*",
        question,
        re.I,
    ):
        return None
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

st.set_page_config(
    page_title="Aurelia · Banking BI Agent",
    page_icon="🏦",
    layout="wide",
    initial_sidebar_state="expanded",
)

AGENT_MODES = {
    "Demo (deterministic — recommended for live jury)": "demo",
    "LLM (OpenAI tool-calling)": "llm",
}

SAMPLE_QUESTIONS = [
    "What was customer churn this quarter?",
    "Show revenue by region for Q2 2026",
    "What is the average balance for Affluent customers in May 2026?",
    "Trend of total revenue by month in 2026",
    "Which segment generated the most fee revenue in Q1 2026?",
    "Break down churn reasons this quarter",
]

AMBIGUOUS_DEMO = [
    "How is performance looking?",
    "Show me the best customers",
    "What's our LTV by cohort?",
]

FOLLOWUP_DEMO = "Now split that by month"


def init_state():
    if "history" not in st.session_state:
        st.session_state.history = []
    if "agent" not in st.session_state:
        st.session_state.agent = None
    if "agent_mode" not in st.session_state:
        st.session_state.agent_mode = "demo"
    if "warehouse" not in st.session_state:
        st.session_state.warehouse = None
    if "db_ready" not in st.session_state:
        ensure_db()
        st.session_state.db_ready = True


def get_shared_warehouse() -> Warehouse:
    """One read-only DuckDB connection per session (avoids config conflicts)."""
    wh = st.session_state.get("warehouse")
    if wh is None or getattr(wh, "_closed", True):
        st.session_state.warehouse = Warehouse()
    return st.session_state.warehouse


def release_db_connections() -> None:
    """Close agent + shared warehouse handles before rebuild."""
    agent = st.session_state.get("agent")
    if agent is not None:
        wh = getattr(agent, "warehouse", None)
        if wh is not None:
            try:
                wh.close()
            except Exception:
                pass
        st.session_state.agent = None
    wh = st.session_state.get("warehouse")
    if wh is not None:
        try:
            wh.close()
        except Exception:
            pass
        st.session_state.warehouse = None
    close_all_warehouses()


def get_agent(mode: str):
    if st.session_state.agent is None or st.session_state.agent_mode != mode:
        shared = get_shared_warehouse()
        if mode == "llm":
            from bi_agent.agent import BIAgent

            st.session_state.agent = BIAgent(warehouse=shared)
        else:
            from bi_agent.demo_agent import DemoBIAgent

            st.session_state.agent = DemoBIAgent(warehouse=shared)
        st.session_state.agent_mode = mode
    return st.session_state.agent


def render_turn(turn, idx: int):
    kind = turn.kind
    with st.chat_message("assistant"):
        if kind == "clarify":
            # Natural agent reply — no "Ambiguity detected" banner (looks hardcoded)
            st.markdown(turn.clarify_question or "Could you clarify what you need?")
            if turn.caveats:
                st.caption(turn.caveats)
            if turn.clarify_options:
                st.markdown("You could try one of these:")
                for opt in turn.clarify_options:
                    st.markdown(f"- {opt}")
            return

        if kind == "decline":
            st.markdown(turn.decline_reason or "I can't answer that with this warehouse.")
            if turn.suggestion:
                st.markdown(f"**What I can do instead:** {turn.suggestion}")
            if turn.caveats:
                st.caption(turn.caveats)
            return

        if kind == "error":
            st.error(turn.error or "Something went wrong")
            return

        # Answer
        if turn.insight:
            st.markdown("### Insight")
            st.markdown(turn.insight)
        if turn.caveats:
            st.caption(f"Caveat: {turn.caveats}")

        c1, c2 = st.columns([1.1, 1])
        with c1:
            st.markdown("### Generated SQL")
            st.code(turn.sql or "—", language="sql")
            if turn.tool_trace:
                with st.expander("Tool trace (guardrails)"):
                    for step in turn.tool_trace:
                        st.json(
                            {
                                k: v
                                for k, v in step.items()
                                if k != "dataframe"
                            }
                        )
        with c2:
            st.markdown("### Visualization")
            if turn.figure is not None:
                st.plotly_chart(turn.figure, use_container_width=True, key=f"fig_{idx}")
            elif turn.dataframe is not None and not turn.dataframe.empty:
                st.dataframe(turn.dataframe, use_container_width=True)
            else:
                st.write("No chart for this result.")

        if turn.rows is not None:
            with st.expander(f"Result rows ({turn.row_count})"):
                st.dataframe(pd.DataFrame(turn.rows), use_container_width=True)


def main():
    init_state()

    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.2rem; }
        div[data-testid="stMetric"] { background: #f0f7fb; padding: 0.6rem 0.8rem; border-radius: 8px; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.title("Aurelia")
    st.subheader("Conversational Business Intelligence Agent · Digital Banking")
    st.caption(
        "Plain-English questions → guarded SQL → chart → narrative insight. "
        "Read-only warehouse · metric glossary · conversation memory."
    )

    with st.sidebar:
        st.header("Demo controls")
        mode_label = st.radio(
            "Agent mode",
            list(AGENT_MODES.keys()),
            index=0,
            help="Use Demo mode for the live jury if OpenAI quota is limited. Same SQL guardrails + charts.",
        )
        mode = AGENT_MODES[mode_label]
        if mode != st.session_state.agent_mode:
            st.session_state.agent = None
            st.session_state.history = []
            st.session_state.agent_mode = mode

        if st.button("Rebuild sample warehouse", use_container_width=True):
            try:
                release_db_connections()
                build_warehouse()
                reload_memory_db()
                st.session_state.history = []
                st.session_state.warehouse = Warehouse()
                st.success(f"Rebuilt {DB_PATH.name}")
                st.rerun()
            except Exception as e:
                st.error(f"Rebuild failed: {e}")
        if st.button("Reset conversation", use_container_width=True):
            if st.session_state.agent is not None:
                st.session_state.agent.reset()
            st.session_state.history = []
            st.rerun()

        if mode == "demo":
            st.info("Demo mode: golden SQL recipes + live DuckDB + charts. Jury-safe.")
        else:
            st.caption("LLM mode needs a working OPENAI_API_KEY with quota.")

        st.markdown("---")
        st.markdown("**Sample questions** (SQL accuracy)")
        for q in SAMPLE_QUESTIONS:
            if st.button(q, key=f"sq_{q}", use_container_width=True):
                st.session_state.pending = q

        st.markdown("**Ambiguity / decline demos**")
        for q in AMBIGUOUS_DEMO:
            if st.button(q, key=f"aq_{q}", use_container_width=True):
                st.session_state.pending = q

        st.markdown("**Follow-up memory**")
        st.caption("Ask a revenue question first, then:")
        if st.button(FOLLOWUP_DEMO, use_container_width=True):
            st.session_state.pending = FOLLOWUP_DEMO

        st.markdown("---")
        st.markdown(
            """
            **Guardrails**
            - SELECT / WITH only
            - Known columns only
            - Row limit enforced
            - Clarifies when ambiguous
            """
        )

        # Quick warehouse stats (shared in-memory DB — never locks the .duckdb file)
        try:
            wh = get_shared_warehouse()
            stats = {}
            for t in [
                "customers",
                "accounts",
                "daily_balances",
                "transactions",
                "monthly_revenue",
                "churn_events",
            ]:
                stats[t] = wh._alive_con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            st.markdown("**Warehouse**")
            for k, v in stats.items():
                st.text(f"{k}: {v:,}")
        except Exception as e:
            st.warning(f"Warehouse not ready: {e}")

    # Replay history
    for i, turn in enumerate(st.session_state.history):
        with st.chat_message("user"):
            st.markdown(turn.question)
        render_turn(turn, i)

    pending = st.session_state.pop("pending", None)
    user_q = st.chat_input("Ask a banking analytics question…")
    question = pending or user_q

    if question:
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            greet = greeting_turn(question)
            if greet is not None:
                turn = greet
            else:
                with st.spinner("Aurelia is querying the warehouse…"):
                    try:
                        agent = get_agent(st.session_state.agent_mode)
                        turn = agent.ask(question)
                    except Exception as e:
                        msg = str(e)
                        st.error(msg)
                        low = msg.lower()
                        if "quota" in low or "429" in low or "insufficient_quota" in low:
                            st.info(
                                "OpenAI quota/billing issue. Switch sidebar to "
                                "**Demo (deterministic)** for the live jury, or top up billing."
                            )
                        elif "api key" in low or "authentication" in low or "401" in low:
                            st.info("Check `OPENAI_API_KEY` in `.env`, then retry.")
                        elif "duckdb" in low or "database" in low or "connection" in low or "cannot open file" in low:
                            st.info(
                                "Database was locked by another process. "
                                "Keep only one `npm run dev` / Streamlit running, then refresh."
                            )
                        else:
                            st.info(
                                "If LLM mode keeps failing, switch to **Demo (deterministic)** "
                                "in the sidebar — same SQL, charts, and insights."
                            )
                        return
        st.session_state.history.append(turn)
        st.rerun()


if __name__ == "__main__":
    main()