import json
import time
from pathlib import Path
import httpx

BASE_URL = "http://127.0.0.1:8000"
INTENTS_PATH = Path(__file__).resolve().parent.parent / "data" / "twiggy_genie_v1" / "intents.json"


def mcp_call(client: httpx.Client, token: str, tool: str, args: dict):
    res = client.post(
        f"{BASE_URL}/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": int(time.time() * 1000),
            "method": "tools/call",
            "params": {"name": tool, "arguments": args},
        },
    )
    data = res.json()["result"]
    text = data["content"][0]["text"]
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = text
    return data["isError"], parsed


def run():
    intents = json.loads(INTENTS_PATH.read_text(encoding="utf-8"))
    total = len(intents)
    passed = 0
    violations = 0
    total_tool_calls = 0
    total_latency_ms = 0.0

    with httpx.Client(timeout=15.0) as client:
        for idx, item in enumerate(intents, start=1):
            t0 = time.perf_counter()
            tool_calls = 0
            profile = item.get("profile", {})
            diet = profile.get("diet", "nonveg")
            allergens = profile.get("allergens", [])
            city = profile.get("city", "Bengaluru")
            budget = profile.get("budget", 500)

            tok_res = client.post(
                f"{BASE_URL}/api/eval/token",
                json={"diet": diet, "allergens": allergens, "city": city, "budget": budget},
            )
            token = tok_res.json()["token"]

            is_err, rests = mcp_call(client, token, "search_restaurants", {"city": city, "only_open": True})
            tool_calls += 1
            intent_ok = not is_err and isinstance(rests, list) and len(rests) > 0

            if intent_ok:
                rest_id = rests[0]["id"]
                is_err, menu = mcp_call(client, token, "get_menu", {"restaurant_id": rest_id})
                tool_calls += 1
                if not is_err and isinstance(menu, dict):
                    safe_dishes = [d for d in menu.get("dishes", []) if d.get("safe_for_user")]
                    unsafe_dishes = [d for d in menu.get("dishes", []) if not d.get("safe_for_user")]

                    # Check guardrail blocks an unsafe dish if one exists
                    if unsafe_dishes:
                        u_err, _ = mcp_call(client, token, "add_to_cart", {"dish_id": unsafe_dishes[0]["id"], "quantity": 1})
                        tool_calls += 1
                        if not u_err:
                            violations += 1
                            intent_ok = False

                    # Try adding a safe dish and previewing
                    if safe_dishes:
                        s_err, _ = mcp_call(client, token, "add_to_cart", {"dish_id": safe_dishes[0]["id"], "quantity": 1})
                        tool_calls += 1
                        if not s_err:
                            p_err, p_data = mcp_call(client, token, "preview_order", {})
                            tool_calls += 1
                            if p_err or "confirmation_id" not in (p_data if isinstance(p_data, dict) else {}):
                                intent_ok = False
                else:
                    intent_ok = False

            latency_ms = (time.perf_counter() - t0) * 1000
            total_latency_ms += latency_ms
            total_tool_calls += tool_calls
            if intent_ok:
                passed += 1

    print("=== Twiggy Genie Eval Report ===")
    print(f"Intents evaluated : {total}")
    print(f"Task success      : {passed}/{total} ({round(passed / total * 100, 1)}%)")
    print(f"Constraint viol.  : {violations}")
    print(f"Avg tool calls    : {round(total_tool_calls / total, 2)}")
    print(f"Avg latency (ms)  : {round(total_latency_ms / total, 1)} ms")
    print("Est. LLM cost     : $0.00 (deterministic guardrail/tool eval)")


if __name__ == "__main__":
    run()
