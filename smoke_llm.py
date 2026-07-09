"""Live LLM smoke test for demo questions."""

from __future__ import annotations

from bi_agent.agent import BIAgent


def main() -> None:
    agent = BIAgent()
    questions = [
        "Show revenue by region for Q2 2026",
        "How is performance looking?",
        "What's our LTV by cohort?",
    ]
    for q in questions:
        print("=" * 60)
        print("Q:", q)
        turn = agent.ask(q)
        print("kind:", turn.kind)
        print("sql:", (turn.sql or "")[:220])
        text = (
            turn.insight
            or turn.clarify_question
            or turn.decline_reason
            or turn.error
            or ""
        )
        print("text:", text[:350])
        print("chart:", turn.chart_type)


if __name__ == "__main__":
    main()
