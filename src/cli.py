"""
Minimal CLI for the Aster & Row support agent.

Usage:
    python -m src.cli                      interactive REPL, single session
    python -m src.cli --debug              REPL, prints a full trace after each turn
    python -m src.cli --message "..."      single-shot, non-interactive
    python -m src.cli --message "..." --debug

In the REPL:
    /new       start a fresh session (clears conversation context)
    /debug     toggle debug trace printing on/off
    /exit      quit
"""

import argparse
import sys
import uuid

from src.agent import handle_message
from src.tracer import build_trace, log_trace


def _print_result(result, debug):
    print(f"\nAgent: {result['response']}")
    if result.get("sources"):
        cited = ", ".join(f"{s['file']}#{s['heading']}" for s in result["sources"])
        print(f"  Sources: {cited}")
    if result.get("handoff"):
        print("  [Recommending human handoff]")
    if debug:
        print("  --- trace ---")
        for k, v in result.items():
            if k == "history":
                continue
            print(f"  {k}: {v}")
        print("  -------------")


def run_single(message, debug):
    session_id = str(uuid.uuid4())
    history = []
    error = None
    try:
        result = handle_message(message, history=history)
    except Exception as e:  # never crash the CLI; log the failure and surface it
        error = e
        result = {
            "response": "Something went wrong on my end. Let me connect you with a human agent.",
            "sources": [], "tool_called": None, "tool_arguments": {},
            "handoff": True, "conflict": False,
        }
    trace = build_trace(session_id, message, history, result, error=error)
    log_trace(trace)
    _print_result(result, debug)


def run_repl(debug):
    session_id = str(uuid.uuid4())
    history = []
    print("Aster & Row support agent (type /exit to quit, /new for a new session, /debug to toggle trace)")
    while True:
        try:
            user_message = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break

        if not user_message:
            continue
        if user_message == "/exit":
            print("Goodbye.")
            break
        if user_message == "/new":
            session_id = str(uuid.uuid4())
            history = []
            print("[Started a new session -- previous context cleared]")
            continue
        if user_message == "/debug":
            debug = not debug
            print(f"[Debug trace {'on' if debug else 'off'}]")
            continue

        error = None
        try:
            result = handle_message(user_message, history=history)
        except Exception as e:
            error = e
            result = {
                "response": "Something went wrong on my end. Let me connect you with a human agent.",
                "sources": [], "tool_called": None, "tool_arguments": {},
                "handoff": True, "conflict": False,
            }

        trace = build_trace(session_id, user_message, history, result, error=error)
        log_trace(trace)

        history.append({"role": "user", "content": user_message})
        history.append({"role": "assistant", "content": result["response"]})

        _print_result(result, debug)


def main():
    parser = argparse.ArgumentParser(description="Aster & Row support agent CLI")
    parser.add_argument("--message", help="Send a single message non-interactively and exit")
    parser.add_argument("--debug", action="store_true", help="Print a full trace after each response")
    args = parser.parse_args()

    if args.message:
        run_single(args.message, args.debug)
    else:
        run_repl(args.debug)


if __name__ == "__main__":
    sys.exit(main())