import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "twiggy.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    conn = get_conn()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            diet TEXT NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
            allergens TEXT NOT NULL DEFAULT '[]',
            city TEXT NOT NULL DEFAULT 'Bengaluru',
            budget REAL NOT NULL DEFAULT 500,
            lat REAL NOT NULL DEFAULT 12.9716,
            lng REAL NOT NULL DEFAULT 77.5946,
            address TEXT NOT NULL DEFAULT 'Default Address',
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS restaurants (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            city TEXT NOT NULL,
            cuisine TEXT NOT NULL,
            description TEXT NOT NULL,
            lat REAL NOT NULL,
            lng REAL NOT NULL,
            rating REAL NOT NULL,
            open_hours TEXT NOT NULL,
            is_open INTEGER NOT NULL,
            price_band INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dishes (
            id TEXT PRIMARY KEY,
            restaurant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            veg_type TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
            jain_friendly INTEGER NOT NULL,
            spice_level INTEGER NOT NULL,
            allergens TEXT NOT NULL DEFAULT '[]',
            price REAL NOT NULL,
            prep_minutes INTEGER NOT NULL,
            rating REAL NOT NULL,
            FOREIGN KEY (restaurant_id) REFERENCES restaurants(id)
        );

        CREATE TABLE IF NOT EXISTS cart_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL,
            dish_id TEXT NOT NULL,
            quantity INTEGER NOT NULL CHECK (quantity > 0),
            added_at TEXT DEFAULT (datetime('now')),
            UNIQUE(user_id, dish_id),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (dish_id) REFERENCES dishes(id)
        );

        CREATE TABLE IF NOT EXISTS order_confirmations (
            confirmation_id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            cart_hash TEXT NOT NULL,
            total REAL NOT NULL,
            requires_over_budget_confirm INTEGER NOT NULL DEFAULT 0,
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            restaurant_id TEXT NOT NULL,
            items_json TEXT NOT NULL,
            total REAL NOT NULL,
            eta_minutes INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')),
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (restaurant_id) REFERENCES restaurants(id)
        );
        """
    )
    conn.commit()
    conn.close()
