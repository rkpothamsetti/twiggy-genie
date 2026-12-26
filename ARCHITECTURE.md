# Architecture

One FastAPI app with clear layers. Every path to the data goes through the service layer.

```text
Browser ---> REST routes (app/api) --+
                                     +--> services (app/services) --> PostgreSQL (app/db)
MCP client -> /mcp (app/mcp) --------+
```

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
| Unfinished tools return an error | A fake success could hide a missing safety check |
| `/mcp` keeps no session memory | Carts live in the database, so a restart loses nothing |

## Known limits

- Rate limits are counted in memory, so they are correct for one server process.
- Users without an exact location are placed at their city's centre.
