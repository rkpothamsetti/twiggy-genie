# Architecture

One FastAPI app with clear layers. Every path to the data goes through the service layer.

```text
Browser ---> REST routes (app/api) --+
                                     +--> services (app/services) --> PostgreSQL (app/db)
MCP client -> /mcp (app/mcp) --------+
```

## Why the confirmation ID lives in code

A prompt is a request that a model may forget or be talked out of. The confirmation ID is a row in
the database. `preview_order` creates it, and `place_order` checks, in one transaction, that it:

1. exists and belongs to this user,
2. was not used, replaced or left too long (10 minutes),
3. still matches a fingerprint of the cart, prices, address, diet and allergies,
4. passes every food and restaurant rule again,
5. has had a second yes, if one is needed.

The user's cart row is locked first, so two calls at the same moment run one after the other and
the second one finds the ID used. The ID proves this exact cart was previewed. It cannot prove that a
person said yes in an outside app such as Cursor: there we rely on that app to ask.

## Decisions so far

| Decision | Reason |
|---|---|
| One app, not microservices | One small team and one database transaction per order |
| Users are found only from the token | A tool or request can never name another user |
| Tokens and confirmation IDs are stored as hashes | A stolen database does not contain working secrets |
| Browser sessions do not open `/mcp`, and MCP tokens cannot manage the account | A leaked token does less damage |
| Restaurant descriptions are stored but never returned | 8 of them contain prompt injections |
| `orders.confirmation_id` is required and unique | The database itself refuses an order without a confirmation, or two orders from one |
| Allergens the data does not track are saved separately | We must warn about them, never call a dish safe |
| One set of safety functions (`services/guardrails.py`) | Search, add, preview and place cannot disagree |
| One restaurant per cart, in the user's city | One delivery and one delivery time |
| `is_open` decides, opening hours are only shown | The brief says closed restaurants take no orders |
| No delivery fee or tax | The brief gives none |
| Going over the profile budget asks again, a stated limit is strict | A budget is a habit, "under ₹300" is an instruction |
| An untracked allergy (fish, sesame) blocks dishes that name it and asks twice for the rest | We cannot say that food is safe |
| A restaurant's name does not count as its food | "Biryani Hub 96" sells seafood |
| Order status is worked out from the time since placing | No background worker to crash |
| Cancel only before PREPARING | The food is already being cooked |
| Search reads menus kept in memory for 30 seconds | Cart, preview and place always read the database |
| Requests wait up to 10 seconds for a database connection | With 2 seconds, 5 to 10% of a 300-user burst was refused |
| `/mcp` keeps no session memory | Carts live in the database, so a restart loses nothing |

## Delivery time

Longest cooking time in the cart, plus straight-line distance x 1.3 at 25 km per hour, rounded up.

## Known limits

- One process handles roughly 50 to 90 requests per second on a laptop that also runs the database
  and the load test. In a burst nothing is lost, but people wait a few seconds.

- Rate limits are counted in memory, so they are correct for one server process.
- Users without an exact location are placed at their city's centre.
