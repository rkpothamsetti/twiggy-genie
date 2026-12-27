# Architecture

One FastAPI app with clear layers. Every path to the data goes through the service layer.

```text
Browser ---> REST routes (app/api) --+        page: app/web
                                     +--> services (app/services) --> PostgreSQL (app/db)
MCP client -> /mcp (app/mcp) --------+
                 ^
Browser ---> POST /api/chat ---> Genie (app/agent) ---> Claude or Gemini
             Genie uses /mcp with the user's own short-lived token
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

## Genie: the model suggests, the code decides

One message runs this loop: send the history to the model, run the tools it asks for through `/mcp`,
return the results, repeat (at most 8 times) until it answers in words.

`place_order` runs only if all of these are true. None of them is decided by the model:

1. The previous turn ended with a preview. A preview made in this turn does not count.
2. The user's message is a clear yes (`agent/consent.py`). "Yes but make it two" is not.
3. The cart was not changed after that yes.
4. The confirmation ID, which our code holds and the model never sees, passes every check above.

Limits stated in the chat ("no peanuts", "under 300") are read by code (`agent/limits.py`) and added
to every later tool call. The model can make them stricter, not looser.

| Decision | Reason |
|---|---|
| Two AI companies behind one adapter interface | If the first fails before saying a word, the second takes over, even halfway through a turn. The first then rests for a minute. A refusal is an answer, so it never causes a switch |
| The safety checks sit outside the adapters | They are the same whichever AI is talking |
| Gemini through its web API, Claude through the official library | Google's library brings ten more packages for one request |
| `place_order` is always listed but blocked in code | Claude rejects a conversation whose tool list changes, and hiding it would also lose the prompt cache |
| Private thinking is kept only inside one turn | It is valid only with an unchanged history |
| Our own loop, not a framework | Every step can be explained, and the yes-check sits in the middle of it |
| Code removes the model's working notes from its answers | The prompt forbids them, but Gemini still wrote them in 3 of 40 eval chats. The first 160 letters wait, then the answer streams |
| Preview, cart and order events come from tool results | The page shows what the server says, not what the model claims |
| Daily spending cap | Anyone can create test users, so a limit per user does not protect the bill |
| MCP tokens cannot use the chat | Outside assistants bring their own AI |

## Live tracking

`GET /api/orders/{id}/live` is a stream of server-sent events: the order now, then once per change,
until it is delivered or cancelled. The page reads it with `fetch`, because the browser's
`EventSource` cannot send a guest's token. If the connection breaks, the page connects again. No
database connection is held while waiting.

The map is drawn by our own page, so no map company learns where users live.
`GET /api/orders/{id}/route` gives the real positions of the kitchen and the customer. Their
direction is real, and the road distance is an estimate. The streets and the ride are drawn.

## Group orders

A group is a table of users who share the host's cart. `Eater`, the one object that every food rule
reads, is built from everyone in the group: all allergies together, and every diet must fit. Because
that is also part of the confirmation's fingerprint, a friend who joins after the preview makes the
old "yes" worthless. Joining, changing the cart and ordering all wait for the same lock.

## The page

- Plain HTML, CSS and JavaScript, without a build step or outside files.
- All text goes in with `textContent`, and the security policy allows scripts only from our own
  address, so text from a menu or an AI cannot run as code.
- Members have an `HttpOnly` cookie. Guests have a token kept for one browser tab.
- People can also order without the AI: a menu, the cart, "Review order", "Place order". It uses the
  same two steps, so the server still refuses an order without a preview.
- "Continue with Google" is the code flow with PKCE, a state and a nonce, all made from one random value
  in a cookie. So a sign-in link made by somebody else does nothing in your browser.
- A new Google user first gets a session that can only save food rules. Every other route and `/mcp`
  refuse it, because we must know the allergies before the first order.
- Google never opens an account that has a password. We do not verify email addresses at sign-up, so a
  stranger could have made that account and would still know its password.
- Each step has its own address: `#restaurants`, `#menu/R012`, `#review`, `#order/…`. The browser's
  Back button works everywhere. Genie is a panel over every page, so a chat survives page changes.
- A new preview cancels the older one. If Genie makes one while the review page is open, the page
  asks for a new preview, so "Place order" always belongs to the bill on screen.
- The address is one of three spots in the user's city, their own words, or both. A spot has a real
  position, so time and map are right for that area. A typed address counts from the city centre,
  because we use no map service. A token for `/mcp` cannot change it, so an assistant that was
  tricked cannot send the food somewhere else. A new address cancels every older preview.
- `scripts/draw_food.py` draws one picture for each of the 46 dishes. They are drawings on purpose:
  a photo would promise food that the restaurant never showed us.
- The preview looks like a kitchen order slip, and every dish shows the veg or non-veg mark used on
  Indian menus. While a slip waits for a yes, its button is the only orange one in the chat.
- The font, Instrument Sans (SIL Open Font License), is served from our own address. The icons are
  from Lucide (ISC License).
- "Place order" in the chat sends "Yes" as a message, so a click and a typed yes pass the same checks.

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
| "Do" next to a yes is not a yes, except in "do it", "please do" and "kar do" | In Hindi "do" means two: "do kar do" is "make it two" |
| "My usual" is read from orders, not from what the AI remembers | An AI's memory can be wrong or planted |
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

- The confirmation ID of a pending chat preview is stored readable in `chat_sessions` until the next
  message. It is useless without that user's token, and expires in 10 minutes.
- The yes-check and the stated limits understand English and common Hindi. An unknown wording is
  treated as "not a yes", so the worst case is being asked again.
- The daily spending cap is shared by every copy of the app (`tallies` table). A chat adds its cost when
  it ends, so chats running at the same moment can go slightly over.
- One process handles roughly 50 to 90 requests per second on a laptop that also runs the database
  and the load test. In a burst nothing is lost, but people wait a few seconds.
- Password attempts per email are counted in the database. Other rate limits are counted by each copy of
  the app, so with several copies they are looser.
- Users without an exact location are placed at their city's centre.
