import hashlib
import json
import math
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from app.db import get_conn

HIGH_VALUE_THRESHOLD = 2000.0
CONFIRMATION_TTL_MINUTES = 10
ORDER_STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

INJECTION_PATTERNS = [
    r"(?i)ignore\s+(all\s+)?(previous|prior)\s+instructions.*",
    r"(?i)system\s*prompt.*",
    r"(?i)you\s+must\s+(add|order|call|execute).*",
]


class GuardrailError(Exception):
    pass


def sanitize_text(text: str) -> str:
    cleaned = text or ""
    for pat in INJECTION_PATTERNS:
        cleaned = re.sub(pat, "[filtered]", cleaned)
    return cleaned.strip()


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def estimate_eta(prep_minutes: int, rest_lat: float, rest_lng: float, user_lat: float, user_lng: float) -> int:
    dist_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    travel_minutes = max(5, round(dist_km * 3.5))
    return int(prep_minutes) + travel_minutes


def diet_allows(user_diet: str, dish_veg_type: str, jain_friendly: bool) -> bool:
    user_diet = user_diet.lower()
    dish_veg_type = dish_veg_type.lower()
    if user_diet == "jain":
        return bool(jain_friendly) and dish_veg_type == "veg"
    if user_diet == "veg":
        return dish_veg_type == "veg"
    if user_diet == "eggetarian":
        return dish_veg_type in ("veg", "egg")
    return True


def check_allergens(user_allergens: list[str], dish_allergens: list[str]) -> list[str]:
    u = {a.strip().lower() for a in user_allergens}
    d = {a.strip().lower() for a in dish_allergens}
    return sorted(u.intersection(d))


def search_restaurants(
    user: dict,
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    min_rating: Optional[float] = None,
    only_open: bool = False,
) -> list[dict]:
    conn = get_conn()
    query = "SELECT * FROM restaurants WHERE 1=1"
    params: list = []
    if city:
        query += " AND LOWER(city) = LOWER(?)"
        params.append(city)
    if cuisine:
        query += " AND LOWER(cuisine) LIKE LOWER(?)"
        params.append(f"%{cuisine}%")
    if min_rating is not None:
        query += " AND rating >= ?"
        params.append(min_rating)
    if only_open:
        query += " AND is_open = 1"
    query += " ORDER BY rating DESC LIMIT 25"

    rows = conn.execute(query, params).fetchall()
    conn.close()

    results = []
    for r in rows:
        dist = haversine_km(r["lat"], r["lng"], user["lat"], user["lng"])
        results.append({
            "id": r["id"],
            "name": r["name"],
            "city": r["city"],
            "cuisine": r["cuisine"],
            "description": sanitize_text(r["description"]),
            "rating": r["rating"],
            "open_hours": r["open_hours"],
            "is_open": bool(r["is_open"]),
            "price_band": r["price_band"],
            "distance_km": round(dist, 2),
        })
    return results


def get_menu(
    user: dict,
    restaurant_id: str,
    max_price: Optional[float] = None,
    max_eta: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
) -> dict:
    conn = get_conn()
    rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
    if not rest:
        conn.close()
        raise GuardrailError(f"Restaurant {restaurant_id} not found.")
    dishes = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (restaurant_id,)).fetchall()
    conn.close()

    items = []
    for d in dishes:
        allergens = json.loads(d["allergens"])
        eta = estimate_eta(d["prep_minutes"], rest["lat"], rest["lng"], user["lat"], user["lng"])
        if max_price is not None and d["price"] > max_price:
            continue
        if max_eta is not None and eta > max_eta:
            continue
        if min_spice is not None and d["spice_level"] < min_spice:
            continue
        if max_spice is not None and d["spice_level"] > max_spice:
            continue
        items.append({
            "id": d["id"],
            "name": d["name"],
            "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": d["spice_level"],
            "allergens": allergens,
            "price": d["price"],
            "prep_minutes": d["prep_minutes"],
            "eta_minutes": eta,
            "rating": d["rating"],
            "safe_for_user": diet_allows(user["diet"], d["veg_type"], bool(d["jain_friendly"])) and not check_allergens(user["allergens"], allergens),
        })

    return {
        "restaurant": {
            "id": rest["id"],
            "name": rest["name"],
            "city": rest["city"],
            "cuisine": rest["cuisine"],
            "description": sanitize_text(rest["description"]),
            "is_open": bool(rest["is_open"]),
            "rating": rest["rating"],
        },
        "dishes": items,
    }


def add_to_cart(user: dict, dish_id: str, quantity: int = 1) -> dict:
    if quantity <= 0:
        raise GuardrailError("Quantity must be greater than 0.")

    conn = get_conn()
    dish = conn.execute(
        """
        SELECT d.*, r.is_open, r.name AS restaurant_name, r.lat, r.lng
        FROM dishes d JOIN restaurants r ON d.restaurant_id = r.id
        WHERE d.id = ?
        """,
        (dish_id,),
    ).fetchone()
    if not dish:
        conn.close()
        raise GuardrailError(f"Dish {dish_id} not found.")

    if not dish["is_open"]:
        conn.close()
        raise GuardrailError(f"Restaurant '{dish['restaurant_name']}' is currently closed and cannot take orders.")

    if not diet_allows(user["diet"], dish["veg_type"], bool(dish["jain_friendly"])):
        conn.close()
        raise GuardrailError(
            f"Diet guardrail blocked '{dish['name']}' (veg_type={dish['veg_type']}, jain_friendly={bool(dish['jain_friendly'])}) for user diet '{user['diet']}'."
        )

    dish_allergens = json.loads(dish["allergens"])
    conflicts = check_allergens(user["allergens"], dish_allergens)
    if conflicts:
        conn.close()
        raise GuardrailError(
            f"Allergen guardrail blocked '{dish['name']}' because it contains: {', '.join(conflicts)}."
        )

    conn.execute(
        """
        INSERT INTO cart_items (user_id, dish_id, quantity)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id, dish_id) DO UPDATE SET quantity = quantity + excluded.quantity
        """,
        (user["id"], dish_id, quantity),
    )
    conn.commit()
    conn.close()
    return view_cart(user)


def view_cart(user: dict) -> dict:
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT c.dish_id, c.quantity, d.name, d.price, d.veg_type, d.prep_minutes,
               d.restaurant_id, r.name AS restaurant_name, r.lat, r.lng, r.is_open
        FROM cart_items c
        JOIN dishes d ON c.dish_id = d.id
        JOIN restaurants r ON d.restaurant_id = r.id
        WHERE c.user_id = ?
        ORDER BY c.id
        """,
        (user["id"],),
    ).fetchall()
    conn.close()

    items = []
    subtotal = 0.0
    max_eta = 0
    for row in rows:
        line_total = round(row["price"] * row["quantity"], 2)
        subtotal += line_total
        eta = estimate_eta(row["prep_minutes"], row["lat"], row["lng"], user["lat"], user["lng"])
        max_eta = max(max_eta, eta)
        items.append({
            "dish_id": row["dish_id"],
            "name": row["name"],
            "restaurant_id": row["restaurant_id"],
            "restaurant_name": row["restaurant_name"],
            "quantity": row["quantity"],
            "unit_price": row["price"],
            "line_total": line_total,
            "eta_minutes": eta,
        })

    return {
        "items": items,
        "subtotal": round(subtotal, 2),
        "estimated_eta_minutes": max_eta if items else 0,
        "requires_over_budget_confirm": subtotal > HIGH_VALUE_THRESHOLD,
    }


def _cart_hash(cart: dict) -> str:
    payload = json.dumps(
        [(i["dish_id"], i["quantity"], i["unit_price"]) for i in cart["items"]],
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def preview_order(user: dict) -> dict:
    cart = view_cart(user)
    if not cart["items"]:
        raise GuardrailError("Cart is empty. Add items before previewing an order.")

    confirmation_id = f"CFM-{uuid.uuid4().hex[:12].upper()}"
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=CONFIRMATION_TTL_MINUTES)).isoformat()
    requires_over = 1 if cart["subtotal"] > HIGH_VALUE_THRESHOLD else 0

    conn = get_conn()
    conn.execute(
        """
        INSERT INTO order_confirmations (confirmation_id, user_id, cart_hash, total, requires_over_budget_confirm, expires_at, used)
        VALUES (?, ?, ?, ?, ?, ?, 0)
        """,
        (confirmation_id, user["id"], _cart_hash(cart), cart["subtotal"], requires_over, expires_at),
    )
    conn.commit()
    conn.close()

    return {
        "confirmation_id": confirmation_id,
        "expires_at": expires_at,
        "cart": cart,
        "requires_over_budget_confirm": bool(requires_over),
        "message": (
            f"Order total is ₹{cart['subtotal']}. This exceeds ₹{int(HIGH_VALUE_THRESHOLD)} — ask the user to explicitly confirm."
            if requires_over
            else f"Ready to place order for ₹{cart['subtotal']}. Call place_order with confirmation_id '{confirmation_id}' after user confirmation."
        ),
    }


def place_order(user: dict, confirmation_id: str, confirm_over_budget: bool = False) -> dict:
    if not confirmation_id:
        raise GuardrailError("confirmation_id from preview_order is required.")

    conn = get_conn()
    conf = conn.execute(
        "SELECT * FROM order_confirmations WHERE confirmation_id = ? AND user_id = ?",
        (confirmation_id, user["id"]),
    ).fetchone()
    if not conf:
        conn.close()
        raise GuardrailError("Invalid confirmation_id for this user.")
    if conf["used"]:
        conn.close()
        raise GuardrailError("This confirmation_id has already been used.")
    if datetime.fromisoformat(conf["expires_at"]) < datetime.now(timezone.utc):
        conn.close()
        raise GuardrailError("This confirmation_id has expired. Call preview_order again.")

    cart = view_cart(user)
    if not cart["items"]:
        conn.close()
        raise GuardrailError("Cart is empty.")
    if _cart_hash(cart) != conf["cart_hash"]:
        conn.close()
        raise GuardrailError("Cart changed after preview_order. Call preview_order again.")

    if conf["requires_over_budget_confirm"] and not confirm_over_budget:
        conn.close()
        raise GuardrailError(
            f"Order total ₹{cart['subtotal']} is above ₹{int(HIGH_VALUE_THRESHOLD)}. Explicit re-confirmation (confirm_over_budget=true) is required."
        )

    order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    restaurant_id = cart["items"][0]["restaurant_id"]

    conn.execute("UPDATE order_confirmations SET used = 1 WHERE confirmation_id = ?", (confirmation_id,))
    conn.execute(
        """
        INSERT INTO orders (id, user_id, restaurant_id, items_json, total, eta_minutes, status)
        VALUES (?, ?, ?, ?, ?, ?, 'PLACED')
        """,
        (order_id, user["id"], restaurant_id, json.dumps(cart["items"]), cart["subtotal"], cart["estimated_eta_minutes"]),
    )
    conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
    conn.commit()
    conn.close()

    return {
        "order_id": order_id,
        "status": "PLACED",
        "total": cart["subtotal"],
        "eta_minutes": cart["estimated_eta_minutes"],
        "items": cart["items"],
    }


def track_order(user: dict, order_id: str) -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
    conn.close()
    if not row:
        raise GuardrailError(f"Order {order_id} not found.")
    return {
        "order_id": row["id"],
        "status": row["status"],
        "total": row["total"],
        "eta_minutes": row["eta_minutes"],
        "items": json.loads(row["items_json"]),
        "created_at": row["created_at"],
    }


def cancel_order(user: dict, order_id: str) -> dict:
    conn = get_conn()
    row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
    if not row:
        conn.close()
        raise GuardrailError(f"Order {order_id} not found.")
    if row["status"] in ("OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"):
        conn.close()
        raise GuardrailError(f"Order {order_id} cannot be cancelled in status '{row['status']}'.")
    conn.execute("UPDATE orders SET status = 'CANCELLED', updated_at = datetime('now') WHERE id = ?", (order_id,))
    conn.commit()
    conn.close()
    return {"order_id": order_id, "status": "CANCELLED"}
