import json
from pathlib import Path
from app.db import get_conn, init_db

DATA_DIR = Path(__file__).resolve().parent.parent / "data" / "twiggy_genie_v1"


def seed() -> None:
    init_db()
    conn = get_conn()

    with open(DATA_DIR / "restaurants.json", "r", encoding="utf-8") as f:
        restaurants = json.load(f)

    with open(DATA_DIR / "dishes.json", "r", encoding="utf-8") as f:
        dishes = json.load(f)

    conn.executemany(
        """
        INSERT OR REPLACE INTO restaurants
        (id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                r["id"], r["name"], r["city"], r["cuisine"], r["description"],
                r["lat"], r["lng"], r["rating"], r["open_hours"],
                1 if r["is_open"] else 0, r["price_band"],
            )
            for r in restaurants
        ],
    )

    conn.executemany(
        """
        INSERT OR REPLACE INTO dishes
        (id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens, price, prep_minutes, rating)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                d["id"], d["restaurant_id"], d["name"], d["veg_type"],
                1 if d["jain_friendly"] else 0, d["spice_level"],
                json.dumps(d.get("allergens", [])), d["price"],
                d["prep_minutes"], d["rating"],
            )
            for d in dishes
        ],
    )

    conn.commit()
    r_count = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
    d_count = conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0]
    conn.close()
    print(f"Seeded successfully: {r_count} restaurants, {d_count} dishes.")


if __name__ == "__main__":
    seed()
