"""Scripted 'model' for screenshots/demos without Ollama (T2S_DEMO=1). Not a real LLM."""
from __future__ import annotations

from .prompts import ANSWER_TAG

# question substring -> successive SQL replies (the first one for the second question is deliberately broken)
SCRIPTS = {
    "how many customers": ["SELECT COUNT(*) AS customers FROM Customer"],
    "top 5 customers": [
        "SELECT c.FirstName, c.LastName, ROUND(SUM(c.TotalSpent), 2) AS total FROM Customer c GROUP BY c.CustomerId ORDER BY total DESC LIMIT 5",
        "SELECT c.FirstName || ' ' || c.LastName AS customer, ROUND(SUM(i.Total), 2) AS total_spent "
        "FROM Customer c JOIN Invoice i ON i.CustomerId = c.CustomerId GROUP BY c.CustomerId ORDER BY SUM(i.Total) DESC LIMIT 5",
    ],
    "each month of 2023": [
        "SELECT strftime('%Y-%m', InvoiceDate) AS month, ROUND(SUM(Total), 2) AS revenue FROM Invoice "
        "WHERE strftime('%Y', InvoiceDate) = '2023' GROUP BY month ORDER BY month"
    ],
    "billing countries": [
        "SELECT BillingCountry AS country, ROUND(SUM(Total), 2) AS sales FROM Invoice GROUP BY BillingCountry ORDER BY SUM(Total) DESC LIMIT 10"
    ],
}
DEMO_QUESTIONS = [
    "How many customers are there?",
    "Who are the top 5 customers by total spending?",
    "What was the total revenue for each month of 2023?",
    "What are the top 10 billing countries by total sales?",
]


class DemoLLM:
    model = "demo (scripted)"

    def chat(self, messages: list[dict]) -> str:
        if ANSWER_TAG in messages[0]["content"]:
            return self._answer(messages[1]["content"])
        question = messages[1]["content"].lower()
        attempt = sum(1 for m in messages if m["role"] == "assistant")
        for key, replies in SCRIPTS.items():
            if key in question:
                return f"```sql\n{replies[min(attempt, len(replies) - 1)]}\n```"
        return "```sql\nSELECT 'Demo mode only knows the four example questions' AS note\n```"

    @staticmethod
    def _answer(user_text: str) -> str:
        lines = user_text.split("Result:\n", 1)[1].splitlines()
        header, rows = lines[0].split(" | "), [l.split(" | ") for l in lines[1:] if l and not l.startswith("(")]
        if len(rows) == 1 and len(header) == 1:
            return f"The answer is {rows[0][0]}."
        return f"The result has {len(rows)} rows. The first row is {rows[0][0]} with {rows[0][-1]}."
