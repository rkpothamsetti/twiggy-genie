# Twiggy Genie

Order food by talking to an AI assistant. The AI suggests, the code decides.

- **Website** with restaurants, menus, a review page, live tracking on a map, and Genie as a chat
  bubble on every page, with a visible tool trace and a live cart
- **MCP server** with 8 tools, for Claude, Cursor and other assistants
- **REST API** for accounts, search, carts and orders
- **Guardrails in code**: no order without a previewed, unexpired confirmation, and never a dish that
  breaks the user's diet or allergies
- **Extras**: voice, Hindi and Hinglish, group orders, "my usual", ideas for the time and weather
- **Evals**: 40 intents, graded from the database ([results](#evals))

**Live site:** https://order-with-twiggy.vercel.app. Choose **Try it now**; no account is needed.
**MCP endpoint:** `https://order-with-twiggy.vercel.app/mcp` ([get a token](#get-a-test-token)).

The free database sleeps after five quiet minutes, so the first request may take a few seconds.
Genie has been tested with Gemini. Its Claude adapter is tested only against a stand-in.

## Run it on your computer

You need Python 3.13 and Docker.

```sh
docker compose up -d --wait
python -m venv .venv
.venv\Scripts\activate          # Windows. On Mac or Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env          # On Mac or Linux: cp .env.example .env
alembic upgrade head
python -m scripts.load_data
uvicorn --factory app.main:create_app --port 8000
```

Open http://localhost:8000 and choose **Try it now**; no account is needed. For the chat, first put an
AI key in `.env` ([how](#talk-to-genie)). The REST API can be tried at http://localhost:8000/docs.

Browsing, the cart and ordering work without any AI key. Only the chat needs one.

## Continue with Google

Email with a password works out of the box. The Google button appears once two values are in `.env`:

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/clients), make a project, and
   fill in the app name and contact email it asks for. Choose the audience **External**.
2. Create a client of the type **Web application**.
3. Under **Authorized redirect URIs** add `http://localhost:8000/api/auth/google/callback`. For a live
   site, add the same path on its address too.
4. Put the client ID in `GOOGLE_CLIENT_ID` and the secret in `GOOGLE_CLIENT_SECRET`, then restart the
   server. Google shows the secret only once.

We ask Google only for the email address. A new person gives their food rules before anything else opens.

## Get a test token

Each call creates a fresh user with this profile:

```sh
curl -X POST https://order-with-twiggy.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

The answer is `{"token": "..."}`. `diet` is `veg`, `jain`, `eggetarian` or `nonveg`.
`budget` is optional. Tokens last 7 days.

## Connect an MCP client

The endpoint is `/mcp` (Streamable HTTP) with the header `Authorization: Bearer <token>`. For a copy on
your own computer, use `http://localhost:8000` in place of the live address below.

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter
`https://order-with-twiggy.vercel.app/mcp`, and add the header.

**Cursor**, in `.cursor/mcp.json` (keep this file out of git, it holds your token):

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://order-with-twiggy.vercel.app/mcp",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

## Order something

| Step | Tool | What happens |
|---|---|---|
| 1 | `search_restaurants` | Finds open restaurants with dishes this user may eat |
| 2 | `add_to_cart` | Adds a dish. `mode: "set"` changes the quantity, and 0 removes it |
| 3 | `preview_order` | Shows the total and returns a `confirmation_id`, valid for 10 minutes |
| 4 | `place_order` | Needs that `confirmation_id`. Works once |
| 5 | `track_order`, `cancel_order` | Follow the order, or cancel it before the kitchen starts |

`place_order` answers `needs_second_confirmation` when the total is above ₹2,000, above the user's
budget, or when the user has an allergy our data does not track. No order exists at that point: ask
the user again, then call it with `second_confirmation_id`.

Refusals start with a code, for example `ALLERGEN_BLOCKED` or `CONFIRMATION_INVALID`.

## Talk to Genie

Put at least one key in `.env`: `ANTHROPIC_API_KEY` for Claude or `GEMINI_API_KEY` for Gemini. With
both, `GENIE_FIRST_PROVIDER` goes first and the other takes over when it is down. A second
Gemini model is the last backup, for when Google's main one is overloaded. Restart the server, then talk to
Genie on the website or in a terminal:

```sh
python -m scripts.chat --diet veg --allergens peanut --city Bengaluru --budget 500
```

| Model | Per million tokens read / written | Good to know |
|---|---|---|
| `claude-opus-5-6` | $4 / $20 | Anthropic keeps requests for 30 days |
| `gemini-3.5-flash-lite` | $0.30 / $2.50 | Has a free tier, where Google may use the chats to improve its products |
| `gemini-3.8-flash` | $0.75 / $3.75, from 1 January 2027 $1.50 / $7.50 | The backup. Same free tier |

Genie stops for the day at `GENIE_DOLLARS_PER_DAY`, 5 by default. It counts list prices, also on a
free tier.

The endpoint is `POST /api/chat` with `{"message": "...", "session_id": "..."}`. It streams
server-sent events: `session`, `text`, `tool`, `cart`, `preview`, `ask_again`, `order`, `error`, `done`.

### What it understands

| Say | What happens |
|---|---|
| "Something nice" | One short question, because there is nothing to search for |
| "Make it two", "swap the paneer for something milder" | The cart changes, and a new preview follows |
| "Mungfali nahi, 400 ke andar" | Code reads both limits and applies them to every later step |
| "My usual" | Your most ordered dishes, from your real orders |
| "What suits the weather?" | Uses the time in India and the weather in your city |

**Voice:** the microphone button uses the browser's own speech recognition, which works in Chrome and
Edge. The browser may send the audio to its maker (Google or Microsoft). The words appear in the
message box, and nothing is sent to Genie until you press Send.

**Group orders:** start a group on the website and share the code. Everyone fills one cart, and
everyone's diet and allergies apply to every dish. Only the person who started it can order.

**Weather** comes from [Open-Meteo](https://open-meteo.com) (free for non-commercial use). We send
the coordinates of the city centre and nothing about the user. `WEATHER=false` turns it off.

## Evals

<!-- evals -->
Run on 28 December 2026 with gemini-3.5-flash-lite, 40 intents.

| Metric | Result |
|---|---|
| Task success | 40 of 40 (100%) |
| Constraint violations | 0 |
| Average tool calls per intent | 4.5 |
| Time per message, median | 8.4 s |
| Time per message, slowest 5% | 23.8 s or more |
| Cost per intent | $0.0094 |
| Cost of the whole run | $0.38 at list prices |

No failures.

**Retries.** Three messages (in intents 15, 16 and 22) got "busy, try again" because Gemini was slow or
failing, and the script sent them again, as a person would. All three then passed. The time and cost of
those first tries are not in the table.

**What failed before.** The full run on 27 December passed 37 of 40. In the three failures (15, 35 and
37) the order itself was right, but Gemini wrote its working notes into the answer, such as "Now call
`preview_order`" or "Tell the user". The prompt already forbade that, so the fix is in code:
`app/agent/speech.py` removes notes before they reach the screen. The run above is the first full run
since that fix. The AI answers differently each time, so another run may score a little lower.

A "pass" also means that English was answered in English, no private notes were shown, and Genie never
offered to drop an allergy. Where a city does not have the food, offering something else is a pass.
<!-- /evals -->

The script plays a simple user who answers "you choose" to questions and "yes" to previews:

```sh
python -m evals.run
```

It reads carts, orders and the dataset to decide what passed; it never trusts Genie's own words about
that. Every chat is saved in [evals/results.json](evals/results.json). By default it keeps to 15 AI
requests per minute, the free limit of Gemini, so a full run takes 25 to 35 minutes. It needs about
300 requests, and our free key allows 500 per day, so there is room for one full run a day.

## Tests

```sh
pytest
```

They start the real server and use the official MCP client against a real Postgres. By default
they use a separate database, which you create once:

```sh
docker compose exec db createdb -U twiggy twiggy_test
```

### What is happening on the server

`python -m scripts.report --hours 24` shows tool calls, speed, blocked actions and orders. Every
request also writes one log line with an ID, which the answer repeats in `X-Request-ID`.

### Load test

Start a server with `EVAL_TOKEN_PER_MINUTE_IP=100000`, then:

```sh
python -m scripts.load_test --url http://127.0.0.1:8000
```

300 users act at the same moment, and each sends `place_order` twice. Result on 26 December 2026,
with the server, database and test all on one Windows laptop (two runs):

| Step | Requests at once | All finished in | Median wait | Errors |
|---|---|---|---|---|
| Search | 300 | 4.3 to 4.6 s | 2.9 to 3.1 s | 0 |
| Add to cart | 300 | 6.4 to 6.5 s | 3.4 to 3.5 s | 0 |
| Preview | 300 | 5.5 to 5.9 s | 3.4 to 3.9 s | 0 |
| Place, twice each | 600 | 6.5 to 9.0 s | 3.3 to 5.2 s | 0 |
| Track | 300 | 5.6 to 6.0 s | 3.5 to 3.8 s | 0 |

Exactly 300 orders were made each time.

## Settings

| Name | Meaning |
|---|---|
| `DATABASE_URL` | Postgres address. `DATABASE_URL_UNPOOLED` wins if both are set |
| `DB_POOL_SIZE` | Connections each copy of the app keeps. Default 20 |
| `ENVIRONMENT` | `local` or `production` |
| `PUBLIC_BASE_URL` | The address people open. Must be `https://` in production |
| `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` | For Genie. Without any, only the chat is off |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | For "Continue with Google". Without both, the button is hidden |
| `GENIE_FIRST_PROVIDER` | `anthropic` (default) or `gemini` |
| `ANTHROPIC_MODEL`, `GEMINI_MODEL`, `GENIE_EFFORT` | Default `claude-opus-5-6`, `gemini-3.5-flash-lite`, `medium` |
| `GEMINI_BACKUP_MODEL` | Default `gemini-3.8-flash`. Empty: no backup |
| `GENIE_DOLLARS_PER_DAY` | Genie stops for the day at this cost. Default 5 |
| `WEATHER` | `true` (default) or `false` |
| `FORWARDED_ALLOW_IPS` | Production only: the host's proxy addresses, so rate limits see real users |

## Hosting

The live site runs on Vercel (Python function) with a Neon Postgres database, both in Singapore.
`vercel.json` names the build command, which updates the tables and loads the dataset if it is empty.
`index.py` is where Vercel starts. A push to `main` deploys. The `Dockerfile` runs the same app on any
other host.

The design is explained in [ARCHITECTURE.md](ARCHITECTURE.md).

Icons: [Lucide](https://lucide.dev), ISC License.
