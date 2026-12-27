# Eval results

Run on 27 December 2026 with gemini-3.5-flash-lite, gemini-3.8-flash, 40 intents.

| Metric | Result |
|---|---|
| Task success | 37 of 40 (92%) |
| Constraint violations | 0 |
| Average tool calls per intent | 4.7 |
| Time per message, median | 5.5 s |
| Time per message, slowest 5% | 17.0 s or more |
| Cost per intent | $0.0096 |
| Cost of the whole run | $0.38 at list prices |

Failures:

- 15, "chicken biryani for two": showed private notes to the user
- 35, "a vegetarian dinner without dairy under 350": showed private notes to the user
- 37, "jain food, gluten free": showed private notes to the user
