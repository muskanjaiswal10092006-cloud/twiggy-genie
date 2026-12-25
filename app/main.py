import uuid
from typing import Any, Optional
from fastapi import FastAPI, HTTPException, Header, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.db import init_db, get_conn
from app.auth import create_user, create_access_token, get_user_by_token, verify_password
from app import services

init_db()

app = FastAPI(title="Twiggy Genie API & MCP Server", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# -------------------- Auth helpers --------------------
def require_user(authorization: Optional[str] = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    user = get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


# -------------------- Request models --------------------
class SignupRequest(BaseModel):
    email: str
    password: str
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: float = 500.0
    address: str = "Default Address"


class LoginRequest(BaseModel):
    email: str
    password: str


class EvalTokenRequest(BaseModel):
    diet: str = "nonveg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: float = 500.0


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = 1


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_over_budget: bool = False


# -------------------- Health --------------------
@app.get("/health")
def health():
    return {"status": "ok", "service": "twiggy-genie"}


# -------------------- Required Eval Token Endpoint --------------------
@app.post("/api/eval/token")
def eval_token(body: EvalTokenRequest):
    if body.diet not in ("veg", "jain", "eggetarian", "nonveg"):
        raise HTTPException(status_code=400, detail="diet must be one of: veg, jain, eggetarian, nonveg")
    email = f"eval_{uuid.uuid4().hex[:10]}@twiggy.test"
    user = create_user(
        email=email,
        password=uuid.uuid4().hex,
        diet=body.diet,
        allergens=body.allergens,
        city=body.city,
        budget=body.budget,
        address=f"Test Address, {body.city}",
    )
    token = create_access_token(user["id"])
    return {"token": token, "user": user}


# -------------------- Auth endpoints --------------------
@app.post("/api/auth/signup")
def signup(body: SignupRequest):
    try:
        user = create_user(
            email=body.email,
            password=body.password,
            diet=body.diet,
            allergens=body.allergens,
            city=body.city,
            budget=body.budget,
            address=body.address,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not create user: {e}")
    return {"token": create_access_token(user["id"]), "user": user}


@app.post("/api/auth/login")
def login(body: LoginRequest):
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE email = ?", (body.email.lower(),)).fetchone()
    conn.close()
    if not row or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    return {"token": create_access_token(row["id"]), "user_id": row["id"]}


@app.get("/api/me")
def me(user: dict = Depends(require_user)):
    return {k: v for k, v in user.items() if k != "password_hash"}


# -------------------- Commerce REST API --------------------
@app.get("/api/restaurants")
def list_restaurants(
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    min_rating: Optional[float] = None,
    only_open: bool = False,
    user: dict = Depends(require_user),
):
    return {"restaurants": services.search_restaurants(user, city, cuisine, min_rating, only_open)}


@app.get("/api/restaurants/{restaurant_id}/menu")
def restaurant_menu(
    restaurant_id: str,
    max_price: Optional[float] = None,
    max_eta: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
    user: dict = Depends(require_user),
):
    try:
        return services.get_menu(user, restaurant_id, max_price, max_eta, min_spice, max_spice)
    except services.GuardrailError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/cart/items")
def api_add_to_cart(body: AddToCartRequest, user: dict = Depends(require_user)):
    try:
        return services.add_to_cart(user, body.dish_id, body.quantity)
    except services.GuardrailError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/cart")
def api_view_cart(user: dict = Depends(require_user)):
    return services.view_cart(user)


@app.post("/api/orders/preview")
def api_preview_order(user: dict = Depends(require_user)):
    try:
        return services.preview_order(user)
    except services.GuardrailError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/orders/place")
def api_place_order(body: PlaceOrderRequest, user: dict = Depends(require_user)):
    try:
        return services.place_order(user, body.confirmation_id, body.confirm_over_budget)
    except services.GuardrailError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/orders/{order_id}")
def api_track_order(order_id: str, user: dict = Depends(require_user)):
    try:
        return services.track_order(user, order_id)
    except services.GuardrailError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/orders/{order_id}/cancel")
def api_cancel_order(order_id: str, user: dict = Depends(require_user)):
    try:
        return services.cancel_order(user, order_id)
    except services.GuardrailError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/orders/{order_id}/advance")
def api_advance_order(order_id: str, user: dict = Depends(require_user)):
    """Order-status simulator: advances PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED."""
    conn = get_conn()
    row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Order not found")
    cur = row["status"]
    if cur == "CANCELLED":
        conn.close()
        raise HTTPException(status_code=400, detail="Order is cancelled")
    idx = services.ORDER_STAGES.index(cur)
    nxt = services.ORDER_STAGES[min(idx + 1, len(services.ORDER_STAGES) - 1)]
    conn.execute("UPDATE orders SET status = ?, updated_at = datetime('now') WHERE id = ?", (nxt, order_id))
    conn.commit()
    conn.close()
    return {"order_id": order_id, "previous_status": cur, "status": nxt}


# -------------------- MCP Tool Definitions --------------------
MCP_TOOLS = [
    {
        "name": "search_restaurants",
        "description": "Search restaurants by city, cuisine, minimum rating, and open status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "city": {"type": "string"},
                "cuisine": {"type": "string"},
                "min_rating": {"type": "number"},
                "only_open": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "get_menu",
        "description": "Get menu for a restaurant with ETA and safety flags for the current user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "restaurant_id": {"type": "string"},
                "max_price": {"type": "number"},
                "max_eta": {"type": "integer"},
                "min_spice": {"type": "integer"},
                "max_spice": {"type": "integer"},
            },
            "required": ["restaurant_id"],
        },
    },
    {
        "name": "add_to_cart",
        "description": "Add a dish to the user's cart. Enforces diet, allergen, and open-restaurant guardrails.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dish_id": {"type": "string"},
                "quantity": {"type": "integer", "default": 1},
            },
            "required": ["dish_id"],
        },
    },
    {
        "name": "view_cart",
        "description": "View the current user's cart with subtotal and ETA.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "preview_order",
        "description": "Preview the cart and issue a single-use, expiring confirmation_id required by place_order.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "place_order",
        "description": "Place an order using a valid confirmation_id from preview_order.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "confirmation_id": {"type": "string"},
                "confirm_over_budget": {"type": "boolean", "default": False},
            },
            "required": ["confirmation_id"],
        },
    },
    {
        "name": "track_order",
        "description": "Track an existing order by order_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}},
            "required": ["order_id"],
        },
    },
    {
        "name": "cancel_order",
        "description": "Cancel an order if it has not yet gone out for delivery.",
        "inputSchema": {
            "type": "object",
            "properties": {"order_id": {"type": "string"}},
            "required": ["order_id"],
        },
    },
]


def _run_mcp_tool(user: dict, name: str, args: dict[str, Any]) -> Any:
    if name == "search_restaurants":
        return services.search_restaurants(
            user,
            city=args.get("city"),
            cuisine=args.get("cuisine"),
            min_rating=args.get("min_rating"),
            only_open=bool(args.get("only_open", False)),
        )
    if name == "get_menu":
        return services.get_menu(
            user,
            restaurant_id=args["restaurant_id"],
            max_price=args.get("max_price"),
            max_eta=args.get("max_eta"),
            min_spice=args.get("min_spice"),
            max_spice=args.get("max_spice"),
        )
    if name == "add_to_cart":
        return services.add_to_cart(user, dish_id=args["dish_id"], quantity=int(args.get("quantity", 1)))
    if name == "view_cart":
        return services.view_cart(user)
    if name == "preview_order":
        return services.preview_order(user)
    if name == "place_order":
        return services.place_order(
            user,
            confirmation_id=args.get("confirmation_id", ""),
            confirm_over_budget=bool(args.get("confirm_over_budget", False)),
        )
    if name == "track_order":
        return services.track_order(user, order_id=args["order_id"])
    if name == "cancel_order":
        return services.cancel_order(user, order_id=args["order_id"])
    raise services.GuardrailError(f"Unknown tool: {name}")


# -------------------- MCP Streamable HTTP Endpoint --------------------
@app.post("/mcp")
async def mcp_endpoint(request: Request, user: dict = Depends(require_user)):
    import json as _json
    body = await request.json()
    req_id = body.get("id")
    method = body.get("method")
    params = body.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "twiggy-genie-mcp", "version": "1.0.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            data = _run_mcp_tool(user, name, args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": _json.dumps(data, ensure_ascii=False)}],
                    "isError": False,
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(e)}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }

# -------------------- Genie Web App --------------------
from fastapi.responses import FileResponse
from pathlib import Path

@app.get("/")
def serve_genie_ui():
    return FileResponse(Path(__file__).resolve().parent / "static" / "index.html")
