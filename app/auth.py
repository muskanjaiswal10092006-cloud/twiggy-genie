import os
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import jwt, JWTError
from passlib.context import CryptContext
from app.db import get_conn

SECRET_KEY = os.getenv("JWT_SECRET", "twiggy-genie-dev-secret-change-in-prod")
ALGORITHM = "HS256"
TOKEN_EXPIRE_HOURS = 72

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

CITY_COORDS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return pwd_context.verify(password, hashed)


def create_access_token(user_id: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": user_id, "exp": expire}, SECRET_KEY, algorithm=ALGORITHM)


def get_user_by_token(token: str) -> Optional[dict]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = payload.get("sub")
        if not user_id:
            return None
    except JWTError:
        return None

    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    conn.close()
    if not row:
        return None
    user = dict(row)
    user["allergens"] = json.loads(user["allergens"])
    return user


def create_user(
    email: str,
    password: str,
    diet: str = "nonveg",
    allergens: Optional[list[str]] = None,
    city: str = "Bengaluru",
    budget: float = 500.0,
    address: str = "Default Address",
) -> dict:
    user_id = f"U{uuid.uuid4().hex[:10].upper()}"
    lat, lng = CITY_COORDS.get(city, (12.9716, 77.5946))
    allergens_norm = [a.strip().lower() for a in (allergens or []) if a.strip()]

    conn = get_conn()
    conn.execute(
        """
        INSERT INTO users (id, email, password_hash, diet, allergens, city, budget, lat, lng, address)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, email.lower(), hash_password(password), diet, json.dumps(allergens_norm), city, budget, lat, lng, address),
    )
    conn.commit()
    conn.close()

    return {
        "id": user_id,
        "email": email.lower(),
        "diet": diet,
        "allergens": allergens_norm,
        "city": city,
        "budget": budget,
        "lat": lat,
        "lng": lng,
        "address": address,
    }
