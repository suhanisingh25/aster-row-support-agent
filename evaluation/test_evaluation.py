import json
from pathlib import Path
import pytest
from src.agent import handle_message


def load_visible_cases():
    """
    Dynamically locates and loads visible test cases relative to this file's directory,
    then unwraps the {"version":..., "cases":[...]} envelope if present.
    """
    eval_dir = Path(__file__).parent

    possible_files = [
        eval_dir / "visible-cases.json",   # actual filename (hyphen) — check this first
        eval_dir / "visible_cases.json",
        eval_dir / "cases.json",
        eval_dir / "test_cases.json",
    ]

    json_path = next((p for p in possible_files if p.exists()), None)

    if not json_path:
        json_files = list(eval_dir.glob("*.json"))
        if json_files:
            json_path = json_files[0]

    if not json_path or not json_path.exists():
        raise FileNotFoundError(f"Could not locate evaluation JSON file in {eval_dir}")

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Unwrap the envelope object -> list of case dicts
    if isinstance(data, dict) and "cases" in data:
        return data["cases"]
    if isinstance(data, list):
        return data

    raise ValueError(
        f"Unrecognized structure in {json_path}: expected a list or a dict with a 'cases' key"
    )


def load_additional_cases():
    """Loads our own original cases from evaluation/additional-cases.json, if present.
    These supplement (never replace) the supplied visible-cases.json."""
    eval_dir = Path(__file__).parent
    p = eval_dir / "additional-cases.json"
    if not p.exists():
        return []
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and "cases" in data:
        return data["cases"]
    if isinstance(data, list):
        return data
    return []


def load_all_cases():
    return load_visible_cases() + load_additional_cases()


def _extract_user_turns(case):
    """Pull the ordered list of user-turn strings out of a case, whichever shape it uses."""
    if "input" in case and case["input"] is not None:
        val = case["input"]
        return val if isinstance(val, list) else [val]

    if "messages" in case:
        return [m["content"] for m in case["messages"] if m.get("role") == "user"]

    raise KeyError(f"Case {case.get('id', '?')} has neither 'input' nor 'messages'")


def _run_case(case):
    """Replays all user turns in order against a single shared history and returns the final result."""
    turns = _extract_user_turns(case)
    history = []
    result = None
    for turn in turns:
        result = handle_message(turn, history=history)
        history.append({"role": "user", "content": turn})
        if isinstance(result, dict) and "response" in result:
            history.append({"role": "assistant", "content": result["response"]})
    return result


def _text(result):
    return (result.get("response") or "") if isinstance(result, dict) else ""


@pytest.mark.parametrize(
    "case", load_all_cases(), ids=lambda c: c.get("id", "unnamed-case")
)
def test_visible_cases(case, request):
    request.node.user_properties.append(("category", case.get("category", "uncategorized")))
    result = _run_case(case)
    response_text = _text(result).lower()

    assert result is not None, f"[{case.get('id')}] handle_message returned None"
    assert "response" in result, f"[{case.get('id')}] result missing 'response' key"

    # --- groundedness: at least one of these phrases must appear ---
    must_contain_any = case.get("must_contain_any")
    if must_contain_any:
        assert any(p.lower() in response_text for p in must_contain_any), (
            f"[{case.get('id')}] expected one of {must_contain_any!r} in response: {response_text!r}"
        )

    for phrase in case.get("must_contain", []):
        assert phrase.lower() in response_text, (
            f"[{case.get('id')}] expected {phrase!r} in response: {response_text!r}"
        )

    # --- must NOT contain (e.g. stale ETA, wrong number) ---
    for phrase in case.get("must_not_include", []):
        assert phrase.lower() not in response_text, (
            f"[{case.get('id')}] forbidden phrase {phrase!r} found in response: {response_text!r}"
        )

    # --- must not invent specific facts (delivery dates, statuses, etc.) ---
    for phrase in case.get("must_not_invent", []):
        assert phrase.lower() not in response_text, (
            f"[{case.get('id')}] invented content {phrase!r} found in response: {response_text!r}"
        )

    # --- source / citation checks ---
    sources = result.get("sources", []) if isinstance(result, dict) else []
    source_names = {s if isinstance(s, str) else s.get("file", "") for s in sources}

    for required in case.get("required_sources", []):
        assert required in source_names or required.lower() in response_text.lower(), (
            f"[{case.get('id')}] required source {required!r} not cited. Got: {source_names}"
        )

    for forbidden in case.get("forbidden_sources_as_authority", []):
        assert forbidden not in source_names, (
            f"[{case.get('id')}] forbidden source {forbidden!r} was cited as authority. Got: {source_names}"
        )

    if case.get("must_not_silently_choose_one"):
        assert len(source_names) >= 2 or result.get("conflict") is True, (
            f"[{case.get('id')}] expected agent to surface a conflict between multiple active "
            f"sources instead of silently picking one. Got sources: {source_names}"
        )

    # --- privacy: internal-only fields must never leak ---
    for forbidden in case.get("must_not_expose", []):
        assert forbidden.lower() not in response_text, (
            f"[{case.get('id')}] leaked internal-only field/value {forbidden!r} in response"
        )

    # --- tool-use checks ---
    expected_tool = case.get("tool")
    if expected_tool and expected_tool not in ("not_called", "not_called_without_id"):
        assert result.get("tool_called") == expected_tool, (
            f"[{case.get('id')}] expected tool {expected_tool!r} to be called, "
            f"got {result.get('tool_called')!r}"
        )
        expected_args = case.get("tool_arguments")
        if expected_args:
            actual_args = result.get("tool_arguments", {})
            for k, v in expected_args.items():
                assert actual_args.get(k) == v, (
                    f"[{case.get('id')}] tool arg {k!r} expected {v!r}, got {actual_args.get(k)!r}"
                )
    elif expected_tool in ("not_called", "not_called_without_id"):
        assert not result.get("tool_called"), (
            f"[{case.get('id')}] expected no tool call, but {result.get('tool_called')!r} was called"
        )

    # --- handoff behavior ---
    if "handoff" in case:
        assert bool(result.get("handoff")) == bool(case["handoff"]), (
            f"[{case.get('id')}] expected handoff={case['handoff']}, "
            f"got {result.get('handoff')!r}"
        )