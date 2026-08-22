import json
import re

ALLOWED_FIELDS = {
    "order_id", "status", "carrier", "tracking_number", 
    "estimated_delivery_date", "items"
}

def lookup_order(raw_order_id: str) -> dict:
    if not raw_order_id:
        return {"error": "Missing order ID."}

    clean_id = re.sub(r"\s+", "", raw_order_id).upper()

    try:
        with open("data/orders.json", "r") as f:
            orders = json.load(f)
    except Exception:
        return {"error": "Order database file not found."}

    order = orders.get(clean_id)
    if not order:
        return {"error": f"Order {clean_id} not found."}

    # Privacy Filter: Exclude emails, addresses, internal notes, risk scores
    safe_order = {k: v for k, v in order.items() if k in ALLOWED_FIELDS}

    # Hide stale delivery dates for inactive order states
    if safe_order.get("status") in ["cancelled", "returned"]:
        safe_order.pop("estimated_delivery_date", None)
        safe_order.pop("tracking_number", None)

    return safe_order