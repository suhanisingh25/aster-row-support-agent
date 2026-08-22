"""
Basic observability for the support agent.

Provides a plain structured JSON-lines log (no dashboard, per the assignment
spec) plus a build_trace() helper that returns the same data as a dict so a
CLI (or anything else) can print it inline in --debug mode.

Never logs secrets: there are none held in this project (no LLM API key is
used by the current rule-based agent), but _redact() exists as a safety net
in case a future LLM-backed version starts passing credentials or full
prompts through here.
"""

import json
import logging
import os
from datetime import datetime, timezone

LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
LOG_PATH = os.path.join(LOG_DIR, "trace.log")

_SECRET_KEY_HINTS = ("api_key", "apikey", "token", "secret", "password")


def _redact(obj):
    """Recursively blank out any dict value whose key looks like a credential."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if any(hint in k.lower() for hint in _SECRET_KEY_HINTS):
                out[k] = "[REDACTED]"
            else:
                out[k] = _redact(v)
        return out
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    return obj


def _get_logger():
    os.makedirs(LOG_DIR, exist_ok=True)
    logger = logging.getLogger("support_agent.trace")
    if not logger.handlers:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def build_trace(session_id, user_message, history, result, error=None):
    """Assemble one turn's full trace as a plain dict."""
    trace = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "user_message": user_message,
        "conversation_history": list(history) if history else [],
        "history_turns_used": len(history),
        "retrieved_passages": result.get("retrieved", []) if result else [],
        "tool_called": result.get("tool_called") if result else None,
        "tool_arguments": result.get("tool_arguments", {}) if result else {},
        "tool_result": result.get("tool_result") if result else None,
        "sources": result.get("sources", []) if result else [],
        "final_response": result.get("response") if result else None,
        "handoff": result.get("handoff", False) if result else False,
        "conflict": result.get("conflict", False) if result else False,
        "error": str(error) if error else None,
    }
    return _redact(trace)


def log_trace(trace: dict):
    """Write one trace as a single JSON line to logs/trace.log."""
    logger = _get_logger()
    logger.info(json.dumps(trace, ensure_ascii=False, default=str))