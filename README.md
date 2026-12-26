# Twiggy Genie

Order food by talking to an AI assistant. The AI suggests, the code decides.

**Status: skeleton.** Working now: accounts, profiles, tokens, `get_menu` and `view_cart`.
The other 6 MCP tools are listed with their schemas but answer `NOT_IMPLEMENTED`.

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

Open http://localhost:8000. The REST API can be tried at http://localhost:8000/docs.

## Get a test token

Each call creates a fresh user with this profile:

```sh
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

The answer is `{"token": "..."}`. `diet` is `veg`, `jain`, `eggetarian` or `nonveg`.
`budget` is optional. Tokens last 7 days.

## Connect an MCP client

The endpoint is `/mcp` (Streamable HTTP) with the header `Authorization: Bearer <token>`.

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter
`http://localhost:8000/mcp`, and add the header.

**Cursor**, in `.cursor/mcp.json` (keep this file out of git, it holds your token):

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://localhost:8000/mcp",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

## Tests

```sh
pytest
```

They start the real server and use the official MCP client against a real Postgres. By default
they use a separate database, which you create once:

```sh
docker compose exec db createdb -U twiggy twiggy_test
```

## Settings

| Name | Meaning |
|---|---|
| `DATABASE_URL` | Postgres address |
| `ENVIRONMENT` | `local` or `production` |
| `PUBLIC_BASE_URL` | The address people open. Must be `https://` in production |
| `FORWARDED_ALLOW_IPS` | Production only: the host's proxy addresses, so rate limits see real users |

The design is explained in [ARCHITECTURE.md](ARCHITECTURE.md).
