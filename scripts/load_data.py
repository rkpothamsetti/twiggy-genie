"""Load the restaurants and dishes. Safe to run again: it does nothing if they are already there.

python -m scripts.load_data            load into an empty database
python -m scripts.load_data --refresh  also overwrite existing rows with the files
"""

import asyncio
import json
import sys
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db.models import Dish, Restaurant
from app.db.session import Database

DATA = Path(__file__).parent.parent / "data"


async def load(refresh: bool = False) -> tuple[int, int]:
    database = Database(get_settings())
    try:
        async with database.transaction() as db:
            existing = await db.scalar(select(func.count()).select_from(Dish))
            if refresh or not existing:
                for table, name in ((Restaurant, "restaurants"), (Dish, "dishes")):
                    rows = json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))
                    for start in range(0, len(rows), 500):
                        query = insert(table).values(rows[start : start + 500])
                        changes = {k: query.excluded[k] for k in rows[0] if k != "id"}
                        await db.execute(
                            query.on_conflict_do_update(index_elements=["id"], set_=changes)
                        )
            restaurants = await db.scalar(select(func.count()).select_from(Restaurant))
            dishes = await db.scalar(select(func.count()).select_from(Dish))
        return restaurants or 0, dishes or 0
    finally:
        await database.close()


if __name__ == "__main__":
    restaurant_count, dish_count = asyncio.run(load("--refresh" in sys.argv))
    print(f"restaurants={restaurant_count} dishes={dish_count}")
