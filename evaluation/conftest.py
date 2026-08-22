"""
Adds a "Results by category" summary section to the pytest output, so the
evaluation suite reports categories (retrieval, groundedness, tool-use,
privacy, multi-turn, etc.) separately, not just one overall pass/fail count
-- per the assignment's evaluation-suite requirements.

Each test in test_evaluation.py tags itself with its case's category via
request.node.user_properties; this hook reads that back out after the run.
"""

from collections import defaultdict


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    counts = defaultdict(lambda: {"passed": 0, "failed": 0})

    for outcome in ("passed", "failed"):
        for report in terminalreporter.stats.get(outcome, []):
            category = None
            for name, value in getattr(report, "user_properties", []):
                if name == "category":
                    category = value
            if category is None:
                continue
            counts[category][outcome] += 1

    if not counts:
        return

    terminalreporter.section("Results by category")
    total_passed = total_all = 0
    for category in sorted(counts):
        c = counts[category]
        total = c["passed"] + c["failed"]
        total_passed += c["passed"]
        total_all += total
        marker = "OK" if c["failed"] == 0 else "!!"
        terminalreporter.write_line(f"  [{marker}] {category:35s} {c['passed']}/{total} passed")
    terminalreporter.write_line(f"\n  TOTAL: {total_passed}/{total_all} passed across {len(counts)} categories")