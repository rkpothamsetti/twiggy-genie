"""Talk to Genie in the terminal, as a fresh test user.

python -m scripts.chat --diet veg --allergens peanut,soy --city Bengaluru --budget 500
"""

import argparse
import json
import sys

import httpx


def show(kind: str, data: dict) -> None:
    if kind == "text":
        print(data["text"], end="", flush=True)
    elif kind == "tool":
        given = json.dumps(data["input"], ensure_ascii=False)
        print(f"\n  [tool] {data['name']} {given} -> {data['outcome']}")
    elif kind == "preview":
        print(f"  [preview from the server] total ₹{data['cart']['total']}")
    elif kind == "order":
        print(f"  [order from the server] {data['order_id']} {data['status']}")
    elif kind == "error":
        print(f"\n  [error] {data['code']}: {data['message']}")
    elif kind == "done":
        cost, seconds = data["cost_usd"], data["seconds"]
        print(f"\n  ({data['model']}, {data['tool_calls']} tool calls, {seconds} s, ${cost:.4f})")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--diet", default="veg")
    parser.add_argument("--allergens", default="", help="separated by commas")
    parser.add_argument("--city", default="Bengaluru")
    parser.add_argument("--budget", type=int)
    options = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    profile = {
        "diet": options.diet,
        "allergens": [word for word in options.allergens.split(",") if word],
        "city": options.city,
        "budget": options.budget,
    }
    with httpx.Client(base_url=options.url, timeout=120) as client:
        made = client.post("/api/eval/token", json=profile)
        if made.is_error:
            sys.exit(made.text)
        client.headers["Authorization"] = f"Bearer {made.json()['token']}"
        session = None
        print("Talk to Genie. An empty line ends the chat.")
        while message := input("\nYou: ").strip():
            body = {"message": message, "session_id": session}
            with client.stream("POST", "/api/chat", json=body) as response:
                if response.is_error:
                    print(response.read().decode())
                    continue
                kind = ""
                for line in response.iter_lines():
                    if line.startswith("event: "):
                        kind = line[7:]
                    elif line.startswith("data: "):
                        data = json.loads(line[6:])
                        session = data.get("session_id", session)
                        show(kind, data)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
