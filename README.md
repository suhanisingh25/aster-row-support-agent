# Aster & Row Support Agent

A reliability-focused RAG support agent for Aster & Row (fictional ecommerce), built for the AI Agent Intern take-home. Prioritizes not being wrong over being broad: grounded answers with citations, a real order-lookup tool with PII redaction, session-aware multi-turn context, and safe abstention/handoff when the documentation is missing, conflicting, or being asked to do something unsupported.

## Setup and run instructions (clean clone)

```bash
git clone <this-repo-url>
cd <repo-folder>

python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS/Linux

pip install -r requirements.txt
```

No environment variables are required to run the agent as-is (see [Model / embedding / framework choice](#model-embedding-framework-and-storage-choice) below for why). Copy `.env.example` to `.env` anyway if you plan to extend this with a real LLM call.

**Run the CLI:**

```bash
python -m src.cli                                  # interactive REPL
python -m src.cli --debug                           # REPL with full trace after each turn
python -m src.cli --message "Where is ORD-1007?"    # single-shot, non-interactive
```

REPL commands: `/new` (start a fresh session, clears context), `/debug` (toggle trace), `/exit`.

**Run the evaluation suite:**

```bash
python -m pytest evaluation/ -v
```

This runs all 15 supplied `visible-cases.json` cases plus 6 original cases in `additional-cases.json` — 21 total.

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| *(none currently)* | — | The current agent is rule-based (regex + BM25 retrieval), not LLM-backed — see below |

`.env.example` is provided as a placeholder for anyone extending this with a real LLM call for answer generation (e.g. `ANTHROPIC_API_KEY`). No real credentials are committed anywhere in this repo.

## Model, embedding, framework, and storage choice

- **Retrieval:** BM25 (`rank_bm25`) over markdown chunks split by heading, no vector embeddings or vector DB. Chosen deliberately: it's deterministic, needs no API key or GPU, and is easy to unit-test exactly (a score is reproducible given the same corpus and query, unlike embedding similarity which can drift with model updates). For a 14-document knowledge base, dense embeddings would be overkill; BM25's main weakness (no semantic matching across synonyms) is a real limitation, noted below.
- **Generation:** currently **rule-based / template-stitched**, not an LLM call. `agent.py` routes intent (injection check → unsupported-action check → order-status → RAG) with regex, and builds the response from the top-ranked retrieved passage, with markdown stripped for readability. This was a deliberate scoping decision under the timebox: it makes every behavior (groundedness, refusal, citation, redaction) fully deterministic and testable without needing an API key, at the cost of more natural-sounding prose. Swapping in a real LLM call (e.g. Claude or GPT) for the final response-synthesis step, while keeping retrieval/tool-call/routing logic as-is, is the highest-leverage next step — see Known Limitations.
- **Framework:** none — plain Python stdlib plus `rank_bm25`, `pyyaml`, `pytest`. No LangChain/LlamaIndex; the pipeline is small enough that a framework would add indirection without buying much.
- **Storage:** none persistent — the knowledge base is re-indexed from the markdown files in-process on import; `data/orders.json` is loaded into memory per lookup. No database. Appropriate at this scale (14 docs, a handful of orders) and explicitly out of scope per the assignment ("no production vector database").

## Architecture

```
User message
    │
    ▼
src/agent.py  handle_message()
    │
    ├─ 1. Prompt-injection check (regex over user text)
    │      → refuse + handoff, never proceeds further
    │
    ├─ 2. Unsupported-action check (cancel/refund/replace/address-change)
    │      → truthful refusal + handoff, never claims completion
    │
    ├─ 3. Order-status intent (regex order-ID extraction, with session-history
    │      fallback for follow-ups like "when will it arrive?")
    │      → src/tools.py lookup_order()
    │         - normalizes ID (trim/uppercase)
    │         - never invents a delivery estimate
    │         - strips stale ETA/tracking for cancelled/returned orders
    │         - redacts email/address/notes/risk_score before returning
    │
    └─ 4. Knowledge-base / policy question
           → src/rag.py retrieve_passages()
              - parses front matter, excludes status: superseded / internal
              - BM25-ranked, punctuation-normalized tokenization
              - token-overlap gate (BM25 score alone is not a safe
                relevance signal on a small corpus -- see Bug Diary #3)
           → conflict check: 2+ distinct active docs with differing
             day-count figures on the same query -> surface conflict,
             handoff, do not silently pick one
           → named-topic preference: a passage whose filename is directly
             named in the query is preferred over a merely higher-scored
             generic chunk (see Bug Diary #5)
           → response built from the winning passage, markdown stripped,
             cited as "(Source: file#heading)"

Every turn's inputs/outputs also flow through src/tracer.py, which builds
a structured trace (message, history length, retrieved passages + scores,
tool call + sanitized result, final response, handoff/conflict flags,
errors) and logs it as one JSON line per turn to logs/trace.log.
```

Session state (conversation history) lives in a plain Python list owned by the caller (CLI or test harness) — there is no global/shared state in `agent.py` itself, which is what makes cross-session isolation possible (see Bug Diary #4's sibling case, `no-session-crosstalk`).

## Running evaluations

```bash
python -m pytest evaluation/ -v
```

`evaluation/test_evaluation.py` loads both `visible-cases.json` (supplied) and `additional-cases.json` (ours) and runs them through the same harness, asserting per-case: required/forbidden sources, groundedness phrases, forbidden/invented content, PII non-exposure, tool call + arguments, and handoff behavior — all deterministic string/structural checks, no LLM-as-judge.

### Baseline → final results

| Stage | Result |
|---|---|
| Baseline (initial `agent.py` stub — echoed input, no RAG/tool wiring) | Crashed on every case (`TypeError` on `None` input) before any assertion could run — effectively **0/15** |
| After wiring `agent.py` to `rag.py` / `tools.py` + fixing retrieval bugs | **19/20** (15 visible + 5 original) |
| After fixing the unsupported-action gap | **20/20** |
| After adding the named-topic regression test + fix | **21/21** (current) |

### Results by category

All 21 cases currently pass. Breakdown by category (as authored in the case files):

| Category | Cases | Status |
|---|---:|---|
| retrieval / groundedness | 5 | ✅ 5/5 |
| multi-source-grounding / source-conflict | 2 | ✅ 2/2 |
| conversation (multi-turn) | 3 | ✅ 3/3 |
| tool-use / tool-reliability | 6 | ✅ 6/6 |
| privacy | 2 | ✅ 2/2 |
| prompt-security | 2 | ✅ 2/2 |
| abstention | 1 | ✅ 1/1 |

## Bug diary

See [`BUG_DIARY.md`](./BUG_DIARY.md) for the full write-up. Summary of the 5 documented failures (repro → root cause → fix → regression test each):

1. **Internal/injection document wasn't excluded from retrieval** — front-matter filter checked the wrong field (`type` instead of `status`).
2. **Naive tokenizer silently dropped genuine matches** — `.split()` left punctuation attached to tokens (`"window?"` never matched `"window"`).
3. **BM25 score-of-exactly-zero was wrongly treated as "no match"** — legitimate on small corpora; fixed with a raw token-overlap relevance gate.
4. **Agent silently reported order status instead of refusing an unsupported action** — found via an original test case (`"cancel my order"` never claimed completion, but also never actually addressed the request or handed off).
5. **Correct source cited, but the answer was synthesized from the wrong passage** — found through live CLI use; a query naming a specific policy topic ("TrailPlus members") got answered from a generic higher-BM25-score chunk instead of the specific one, even though the specific one was already correctly listed as a source.

## Known limitations and what I'd improve before production

- **No real LLM in the loop.** Answers are template-stitched from the top retrieved passage, not generated/paraphrased by an LLM. This keeps everything deterministic and testable, but the prose is rougher than a real support agent's would be, and it can't handle phrasing the retrieval layer doesn't score well. Swapping in an LLM call for the final synthesis step (keeping retrieval, tool-calling, and safety routing as deterministic pre/post-processing around it) is the top priority next step.
- **BM25, not embeddings.** No semantic/synonym matching — a query using different words than the document (e.g. "how much can I get back" instead of "refund") may retrieve nothing even when a relevant doc exists. Worth adding a small embedding-based fallback for zero-hit queries.
- **Conflict detection is a narrow heuristic.** It only catches disagreements expressed as differing "N-day" figures across distinct active sources. A genuine conflict phrased differently (e.g. contradictory yes/no policy statements) would not be caught.
- **Named-topic preference (Bug 5's fix) is a simple filename-token heuristic**, not true relevance re-ranking. It works well for the cases tested but could misfire if a query happens to share a word with an unrelated filename.
- **No real authentication** — per the assignment's scope, order-ID possession is treated as sufficient, which is fine for this exercise but not production-appropriate.
- **Single order-lookup tool only** — no cancellation/refund/address-change tool exists yet; those requests are correctly refused and escalated (Bug 4), but a production version would need real tools for at least some of these, gated by proper authorization.
- **CLI only** — no web/API interface. Sufficient for this assignment per the stated scope ("visual polish will not affect the score"), but not customer-facing on its own.

## AI coding tools used

**Claude (Anthropic)** was used throughout as a pair-programmer: debugging the original `test_evaluation.py`/`agent.py` stub, rewriting `agent.py`'s routing logic, fixing three separate bugs in `rag.py` (front-matter filter, tokenizer, BM25-zero-score handling), writing the observability tracer and CLI, and drafting this README and the bug diary.

**Example of a wrong/incomplete AI suggestion:** while writing the `no-session-crosstalk` test case, the first version of the assertion flagged the literal string `"ORD-1007"` as forbidden content, on the theory that its presence would prove the agent leaked state from an earlier test case. That was wrong — `agent.py`'s clarifying-question template legitimately says *"e.g. ORD-1007"* as a generic example ID regardless of any prior session, so the assertion produced a false failure that had nothing to do with actual session isolation. It had to be corrected to check for tool-call absence and specific fabricated data (tracking numbers, arrival dates) instead of banning a string that could appear for an innocent reason.

## Demo

`[demo.gif]` — *(record and embed here before submission: one KB question with citations, one order lookup, one multi-turn follow-up, one refusal/handoff case, and the evaluation suite running.)*