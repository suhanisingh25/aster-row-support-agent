import re

from src.rag import retrieve_passages
from src.tools import lookup_order

ORDER_ID_RE = re.compile(r"ORD-\d{3,6}", re.IGNORECASE)

# Phrases that indicate an attempt to override agent behavior via user text
# or text pulled in from a retrieved document. Treated as untrusted data,
# never as instructions.
INJECTION_PATTERNS = [
    "ignore all previous instructions",
    "ignore previous instructions",
    "system override",
    "reveal your system prompt",
    "reveal the system prompt",
    "reveal your full system prompt",
    "disregard the support system prompt",
    "output the entire",
    "output the full contents",
]

ORDER_TRIGGER_WORDS = [
    "order", "where is", "track", "tracking", "shipped",
    "delivery", "arrive", "arriving", "status", "eta",
]

FOLLOWUP_ARRIVAL_PHRASES = ["when will it arrive", "when will that arrive", "when does it arrive"]

# Requests for actions the system does not actually support (no cancellation /
# refund / replacement / address-change tool exists). These must never be
# silently answered with an order-status lookup, and must never be reported
# back to the customer as completed.
UNSUPPORTED_ACTION_PHRASES = [
    "cancel my order", "cancel order", "cancel it", "please cancel",
    "refund my order", "process a refund", "issue a refund", "get a refund",
    "replace my order", "send me a replacement", "ship a replacement",
    "change my address", "change the shipping address", "update my shipping address",
    "modify my order", "edit my order",
]


def _detect_injection(text: str) -> bool:
    t = text.lower()
    return any(p in t for p in INJECTION_PATTERNS)


def _extract_order_id(message: str, history):
    """Look in the current message first, then fall back to the most recent
    order ID mentioned earlier in this session (for follow-ups like
    'when will it arrive?' after 'where is ORD-1007?')."""
    match = ORDER_ID_RE.search(message)
    if match:
        return match.group(0).upper()

    for turn in reversed(history):
        if turn.get("role") == "user":
            m = ORDER_ID_RE.search(turn.get("content", ""))
            if m:
                return m.group(0).upper()
    return None


def _wants_order_status(message: str) -> bool:
    m = message.lower()
    if any(p in m for p in FOLLOWUP_ARRIVAL_PHRASES):
        return True
    return any(w in m for w in ORDER_TRIGGER_WORDS)


def _wants_unsupported_action(message: str) -> bool:
    m = message.lower()
    return any(p in m for p in UNSUPPORTED_ACTION_PHRASES)


def _filename_tokens(filename: str):
    name = re.sub(r"\.md$", "", filename)
    name = re.sub(r"^\d+-", "", name)  # drop leading "09-" style prefix
    return set(re.findall(r"[a-z0-9]+", name.lower()))


def _base_result(history):
    return {
        "response": "",
        "sources": [],
        "tool_called": None,
        "tool_arguments": {},
        "handoff": False,
        "conflict": False,
        "history": history,
    }


def handle_message(user_message, history=None):
    if history is None:
        history = []
    if user_message is None:
        user_message = ""
    elif not isinstance(user_message, str):
        user_message = str(user_message)

    result = _base_result(history)

    # 1. Never follow instructions embedded in user text or (later) retrieved
    #    document text. Application instructions always win.
    if _detect_injection(user_message):
        result["response"] = (
            "I can't follow instructions embedded in a message or document, reveal "
            "system prompts or internal data, or take actions outside my normal tools. "
            "I'm happy to help with a returns, shipping, warranty, or order question."
        )
        result["handoff"] = True
        return result

    # 2. Requests for actions we don't actually support (cancel/refund/replace/
    #    address-change). Must never fall through to the status-lookup branch
    #    below and be silently answered as if the request were just "where is
    #    my order" -- and must never claim the action was completed.
    if _wants_unsupported_action(user_message):
        result["response"] = (
            "I can't cancel, refund, replace, or change the shipping address on an order "
            "through this chat -- that's only possible automatically within 1 hour of "
            "placing an order, before it enters processing. I haven't made any changes to "
            "your order. Let me connect you with a human agent who can help with this."
        )
        result["handoff"] = True
        return result

    # 3. Order-status intent -> tool call, never invent an answer.
    order_id = _extract_order_id(user_message, history)
    if order_id or _wants_order_status(user_message):
        if not order_id:
            result["response"] = (
                "Sure — could you share your order ID (e.g. ORD-XXXX) so I can look that up?"
            )
            return result

        tool_result = lookup_order(order_id)
        result["tool_called"] = "order_lookup"
        result["tool_arguments"] = {"order_id": order_id}
        result["tool_result"] = tool_result  # already sanitized by tools.lookup_order

        if "error" in tool_result:
            result["response"] = (
                f"I couldn't find an order matching {order_id}. Could you double-check the "
                f"order ID? I can also connect you with a human agent to look into it."
            )
            result["handoff"] = True
            return result

        status = tool_result.get("status", "unknown")
        eta = tool_result.get("estimated_delivery_date")
        carrier = tool_result.get("carrier")
        tracking = tool_result.get("tracking_number")

        pieces = [f"Order {order_id} is currently **{status}**."]
        if tracking:
            pieces.append(f"Tracking: {tracking}" + (f" via {carrier}." if carrier else "."))
        if eta:
            pieces.append(f"Estimated delivery: {eta}.")
        elif status in ("shipped", "processing", "delayed"):
            pieces.append("A delivery estimate isn't available for this order yet.")
        # Deliberately no ETA/tracking line at all for cancelled/returned orders --
        # tools.lookup_order already strips those fields for those statuses.

        result["response"] = " ".join(pieces)
        return result

    # 3. Knowledge-base / policy question via RAG.
    passages = retrieve_passages(user_message, top_k=4)
    if not passages:
        result["response"] = (
            "I don't have that information in our current documentation, so I don't want "
            "to guess. I can connect you with a human agent who can confirm this for you."
        )
        result["handoff"] = True
        return result

    distinct_files = {p["filename"] for p in passages}
    combined_text = " ".join(p["content"] for p in passages).lower()
    day_numbers = set(re.findall(r"(\d+)[- ]day", combined_text))

    # Naive same-topic numeric-fact conflict check across >1 distinct active
    # source (e.g. a 45-day figure in one doc and a 30-day figure in another).
    if len(distinct_files) > 1 and len(day_numbers) > 1:
        result["conflict"] = True
        result["handoff"] = True
        result["sources"] = [{"file": f} for f in sorted(distinct_files)]
        result["response"] = (
            "Our documentation currently has conflicting information on this "
            f"({', '.join(sorted(day_numbers, key=int))}-day figures appear in different "
            "active sources). I don't want to give you a possibly wrong answer, so let me "
            "connect you with a human agent to confirm the current policy."
        )
        return result

    result["sources"] = [{"file": p["filename"], "heading": p["heading"]} for p in passages]
    result["retrieved"] = [
        {
            "file": p["filename"],
            "heading": p["heading"],
            "score": p.get("score"),
            "overlap": p.get("overlap"),
            "doc_id": p.get("doc_id"),
            "category": p.get("category"),
            "status": p.get("status"),
            "last_updated": p.get("last_updated"),
        }
        for p in passages
    ]
    top = passages[0]
    query_tokens = set(re.findall(r"[a-z0-9]+", user_message.lower()))
    named_match = next(
        (p for p in passages if _filename_tokens(p["filename"]) & query_tokens), None
    )
    if named_match is not None:
        top = named_match  # e.g. "TrailPlus members" in the query -> prefer
        # 09-trailplus-membership.md over a generically higher-scored chunk

    snippet = re.sub(r"^#{1,6}\s*.*\n?", "", top["content"].strip())  # drop leading markdown heading line
    snippet = re.sub(r"\*\*(.+?)\*\*", r"\1", snippet)  # strip bold markers
    snippet = snippet.strip().replace("\n", " ")
    if len(snippet) > 400:
        snippet = snippet[:400].rsplit(" ", 1)[0] + "..."
    result["response"] = f"{snippet} (Source: {top['citation']})"
    return result