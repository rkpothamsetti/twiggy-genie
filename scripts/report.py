"""What happened lately: tool calls, blocked actions and orders, read from the audit table.

python -m scripts.report --hours 24
"""

import argparse
import asyncio
import sys

from sqlalchemy import text

from app.config import get_settings
from app.db.session import Database

TOOLS = text("""
    SELECT tool, count(*) AS calls,
           count(*) FILTER (WHERE outcome IN ('INTERNAL', 'BUSY')) AS broken,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY duration_ms) AS median_ms,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS slow_ms
    FROM tool_calls WHERE created_at > now() - make_interval(hours => :hours)
    GROUP BY tool ORDER BY calls DESC
""")
REFUSALS = text("""
    SELECT outcome, count(*) AS times FROM tool_calls
    WHERE outcome <> 'ok' AND created_at > now() - make_interval(hours => :hours)
    GROUP BY outcome ORDER BY times DESC
""")
ORDERS = text("""
    SELECT count(*) AS placed, count(cancelled_at) AS cancelled, coalesce(sum(total), 0) AS rupees
    FROM orders WHERE placed_at > now() - make_interval(hours => :hours)
""")


async def main(hours: int) -> None:
    database = Database(get_settings())
    async with database.transaction() as db:
        tools = (await db.execute(TOOLS, {"hours": hours})).all()
        refusals = (await db.execute(REFUSALS, {"hours": hours})).all()
        orders = (await db.execute(ORDERS, {"hours": hours})).one()
    await database.close()

    print(f"Last {hours} hours\n")
    print(f"{'Tool':<20}{'Calls':>7}{'Broken':>8}{'Median ms':>11}{'Slowest 5% ms':>15}")
    for row in tools:
        print(
            f"{row.tool:<20}{row.calls:>7}{row.broken:>8}{row.median_ms:>11.0f}{row.slow_ms:>15.0f}"
        )
    print("\nNot allowed or not possible, by reason:")
    for row in refusals:
        print(f"{row.outcome:<30}{row.times:>6}")
    print(f"\nOrders: {orders.placed}, cancelled: {orders.cancelled}, total ₹{orders.rupees:,}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=24)
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main(parser.parse_args().hours))
