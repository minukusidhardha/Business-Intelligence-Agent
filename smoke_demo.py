"""Smoke test for deterministic demo agent (no LLM)."""

from bi_agent.demo_agent import DemoBIAgent


def main() -> None:
    agent = DemoBIAgent()
    questions = [
        "Show revenue by region for Q2 2026",
        "What was customer churn this quarter?",
        "What is the average balance for Affluent customers in May 2026?",
        "Trend of total revenue by month in 2026",
        "Now split that by month",
        "How is performance looking?",
        "What's our LTV by cohort?",
        "Show me the best customers",
    ]
    for q in questions:
        turn = agent.ask(q)
        print("=" * 60)
        print("Q:", q)
        print("kind:", turn.kind)
        if turn.kind == "answer":
            print("sql:", (turn.sql or "")[:160].replace("\n", " "))
            print("insight:", (turn.insight or "")[:200])
            print("chart:", turn.chart_type, "rows:", turn.row_count)
        elif turn.kind == "clarify":
            print("clarify:", turn.clarify_question)
        elif turn.kind == "decline":
            print("decline:", turn.decline_reason)
        else:
            print("error:", turn.error)


if __name__ == "__main__":
    main()
