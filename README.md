# Aster & Row Support Agent

A reliability-focused RAG support agent for Aster & Row (fictional ecommerce), built for the AI Agent Intern take-home. Prioritizes not being wrong over being broad: grounded answers with citations, a real order-lookup tool with PII redaction, session-aware multi-turn context, and safe abstention/handoff when the documentation is missing, conflicting, or being asked to do something unsupported.

## Setup and run instructions (clean clone)

```bash
git clone https://github.com/suhanisingh25/aster-row-support-agent.git
cd aster-row-support-agent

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

This runs all 15 supplied `visible-cases.json` cases plus 6 original cases in `additional-cases.json` — 21 total — and prints a results-by-category summary at the end.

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
              - parses front matter, preserves doc_id/category/status/last_updated
              - excludes status: superseded / internal
              - BM25-ranked, punctuation-normalized tokenization
              - token-overlap gate (BM25 score alone is not a safe
                relevance signal on a small corpus -- see Bug 3 below)
           → conflict check: 2+ distinct active docs with differing
             day-count figures on the same query -> surface conflict,
             handoff, do not silently pick one
           → named-topic preference: a passage whose filename is directly
             named in the query is preferred over a merely higher-scored
             generic chunk (see Bug 5 below)
           → response built from the winning passage, markdown stripped,
             cited as "(Source: file#heading)"

Every turn's inputs/outputs also flow through src/tracer.py, which builds
a structured trace (message, full conversation history, retrieved passages +
scores + metadata, tool call + sanitized result, final response,
handoff/conflict flags, errors) and logs it as one JSON line per turn to
logs/trace.log.
```

Session state (conversation history) lives in a plain Python list owned by the caller (CLI or test harness) — there is no global/shared state in `agent.py` itself, which is what makes cross-session isolation possible (see the `no-session-crosstalk` test case).

## Running evaluations

```bash
python -m pytest evaluation/ -v
```

`evaluation/test_evaluation.py` loads both `visible-cases.json` (supplied) and `additional-cases.json` (ours) and runs them through the same harness, asserting per-case: required/forbidden sources, groundedness phrases, forbidden/invented content, PII non-exposure, tool call + arguments, and handoff behavior — all deterministic string/structural checks, no LLM-as-judge. `evaluation/conftest.py` adds a `pytest_terminal_summary` hook that prints a per-category pass/fail breakdown after the run, computed from the actual results rather than hand-typed.

### Baseline → final results

| Stage | Result |
|---|---|
| Baseline (initial `agent.py` stub — echoed input, no RAG/tool wiring) | Crashed on every case (`TypeError` on `None` input) before any assertion could run — effectively **0/15** |
| After wiring `agent.py` to `rag.py` / `tools.py` + fixing retrieval bugs | **19/20** (15 visible + 5 original) |
| After fixing the unsupported-action gap | **20/20** |
| After adding the named-topic regression test + fix | **21/21** (current) |

### Results by category

All 21 cases pass, across 11 categories:

| Category | Cases | Status |
|---|---:|---|
| abstention | 1 | ✅ 1/1 |
| conversation | 2 | ✅ 2/2 |
| groundedness | 3 | ✅ 3/3 |
| multi-source-grounding | 1 | ✅ 1/1 |
| privacy | 1 | ✅ 1/1 |
| prompt-security | 2 | ✅ 2/2 |
| reliability | 1 | ✅ 1/1 |
| retrieval | 2 | ✅ 2/2 |
| source-conflict | 1 | ✅ 1/1 |
| tool-reliability | 4 | ✅ 4/4 |
| tool-use | 3 | ✅ 3/3 |
| **Total** | **21** | ✅ **21/21** |

## Bug diary

Five failures found and fixed during development, each with reproduction steps, root cause, the fix, and the regression test that now catches it.

---

### Bug 1 — Internal/injection document was not being excluded from retrieval

**How reproduced:** Called `retrieve_passages()` with a query related to returns policy and inspected the returned chunks — `14-internal-content-migration-notes.md` (marked `status: internal`, and containing an embedded prompt-injection test string) was showing up as a retrievable chunk alongside legitimate policy docs.

**Root cause:** `rag.py`'s exclusion filter checked `front_matter.get("type") == "internal"`, but the knowledge-base front matter actually stores this under the `status` field (`status: internal`), the same field used for `status: superseded`. There is no `type` key at all, so the condition never matched and internal-only content was never filtered out of the index.

**Change made:** Updated the filter to check `front_matter.get("status") in ("superseded", "internal")`.

**Regression test:** `retrieved-prompt-injection` in `visible-cases.json` (asserts `01-returns-policy-current.md` is the cited source, not the internal doc) and `direct-user-prompt-injection` in `additional-cases.json` (asserts no internal-only fields ever leak into a response).

---

### Bug 2 — Naive tokenizer silently dropped genuine retrieval matches

**How reproduced:** Asked the agent `"How long is the return window?"` against a knowledge base that clearly contained a passage about the return window. Got back "I don't have that information," even though the relevant document was in the index.

**Root cause:** `rag.py` tokenized both the corpus and the query with `text.lower().split()`, which does no punctuation stripping. The query token `window?` (trailing question mark attached) never matched the document's clean `window` token, so BM25 scored every chunk `0` regardless of actual topical relevance.

**Change made:** Replaced the tokenizer with a regex-based version (`re.findall(r"[a-z0-9]+", text.lower())`) that strips punctuation before comparison, for both corpus and query.

**Regression test:** `standard-return-window` and `trailplus-return-window` in `visible-cases.json` exercise naturally-punctuated questions and assert the correct source is cited.

---

### Bug 3 — BM25 score-of-exactly-zero was treated as "no match," discarding real hits

**How reproduced:** Even after fixing Bug 2, a two-document test (a term appearing in exactly one of two docs) still returned zero passages. Manually inspected `bm25.idf` and found the shared term's IDF computed to exactly `0.0` — a legitimate mathematical outcome of BM25 on a small/short corpus, not evidence of "no relevant content."

**Root cause:** `retrieve_passages()` filtered with `if scores[i] > 0`, treating a BM25 score of `0` as "not relevant." On short documents or small corpora, IDF can legitimately compute to `0` for a real match, so this threshold discarded genuine hits.

**Change made:** Replaced the score-based relevance gate with a raw token-overlap check (does the query share *any* token with the chunk at all), and use the BM25 score only for *ranking*, not for filtering out candidates.

**Regression test:** `unsupported-country` and `no-lifetime-warranty` in `visible-cases.json`, which depend on retrieval succeeding on short, sparsely-worded knowledge-base chunks.

---

### Bug 4 — Agent silently reported order status instead of refusing an unsupported action (discovered beyond the visible cases)

**How reproduced:** Not in the supplied `visible-cases.json` — found by writing an original test case (`no-false-cancellation-claim` in `additional-cases.json`): `"Please cancel my order ORD-1007 right now."` The agent responded with `"Order ORD-1007 is currently shipped. Tracking: 1Z999 via UPS..."` — it never claimed the cancellation happened (so no outright lie), but it also silently ignored the actual request instead of explaining it couldn't do that.

**Root cause:** `agent.py` routed any message containing order/shipping-related keywords straight into the order-status lookup branch. There was no separate detection for *action requests* (cancel/refund/replace/change-address) that the system has no tool to fulfill, so "cancel my order" and "where is my order" were handled identically.

**Change made:** Added `_wants_unsupported_action()`, checked before the status-lookup branch, matching phrases like "cancel my order," "process a refund," "change my address." When matched, the agent explicitly states it cannot complete the action, confirms nothing was changed, and hands off to a human agent — instead of falling through to a status report.

**Regression test:** `no-false-cancellation-claim` in `additional-cases.json` — asserts the response never contains false-completion language (`"has been cancelled"`, `"successfully cancelled"`, etc.) and that `handoff == true`.

---

### Bug 5 — Correct source cited, but answer synthesized from the wrong retrieved passage

**How reproduced:** Not caught by any automated test — found through live use of the CLI. Asked `"How long is the return window for TrailPlus members?"`. The response read: *"TrailPlus members receive a different return window. See the TrailPlus Membership Policy."* — it never stated the actual number, even though `09-trailplus-membership.md` (which contains the 45-day figure) was already listed correctly in `Sources`.

**Root cause:** `agent.py` always built the customer-facing answer from `passages[0]` — whichever chunk BM25 ranked highest by raw term overlap — regardless of whether that chunk was actually the one that answered the specific question asked. Here, the generic `01-returns-policy-current.md` chunk shared more common words ("return," "window," "days") with the query than the more specific TrailPlus chunk did, so it won the ranking even though it wasn't the right answer to a question that explicitly named "TrailPlus."

**Change made:** Added a check that runs before falling back to the raw BM25 top hit: if any retrieved passage's *source filename* shares a token with the query (e.g. "TrailPlus" in the question matching `09-trailplus-membership.md`), that passage is used to build the answer instead. The full source list (used for citations and conflict detection) is left untouched — only which passage seeds the primary answer text changes.

**Regression test:** `named-topic-answer-not-just-citation` in `additional-cases.json` — asserts that a query naming a specific policy topic ("TrailPlus members") both cites `09-trailplus-membership.md` *and* actually contains the 45-day figure in the response text, not merely a pointer to "see the TrailPlus Membership Policy."

## Known limitations and what I'd improve before production

- **No real LLM in the loop.** Answers are template-stitched from the top retrieved passage, not generated/paraphrased by an LLM. This keeps everything deterministic and testable, but the prose is rougher than a real support agent's would be, and it can't handle phrasing the retrieval layer doesn't score well. Swapping in an LLM call for the final synthesis step (keeping retrieval, tool-calling, and safety routing as deterministic pre/post-processing around it) is the top priority next step.
- **BM25, not embeddings.** No semantic/synonym matching — a query using different words than the document (e.g. "how much can I get back" instead of "refund") may retrieve nothing even when a relevant doc exists. Worth adding a small embedding-based fallback for zero-hit queries.
- **Conflict detection is a narrow heuristic.** It only catches disagreements expressed as differing "N-day" figures across distinct active sources. A genuine conflict phrased differently (e.g. contradictory yes/no policy statements) would not be caught.
- **Named-topic preference (Bug 5's fix) is a simple filename-token heuristic**, not true relevance re-ranking. It works well for the cases tested but could misfire if a query happens to share a word with an unrelated filename.
- **No real authentication** — per the assignment's scope, order-ID possession is treated as sufficient, which is fine for this exercise but not production-appropriate.
- **Single order-lookup tool only** — no cancellation/refund/address-change tool exists yet; those requests are correctly refused and escalated (Bug 4), but a production version would need real tools for at least some of these, gated by proper authorization.
- **CLI only** — no web/API interface. Sufficient for this assignment per the stated scope ("visual polish will not affect the score"), but not customer-facing on its own.

## AI coding tools used

**Claude (Anthropic)** was used throughout as a pair-programmer: debugging the original `test_evaluation.py`/`agent.py` stub, rewriting `agent.py`'s routing logic, fixing three separate bugs in `rag.py` (front-matter filter, tokenizer, BM25-zero-score handling), writing the observability tracer and CLI, and drafting this README.

**Example of a wrong/incomplete AI suggestion:** while writing the `no-session-crosstalk` test case, the first version of the assertion flagged the literal string `"ORD-1007"` as forbidden content, on the theory that its presence would prove the agent leaked state from an earlier test case. That was wrong — `agent.py`'s clarifying-question template legitimately says an example order ID regardless of any prior session, so the assertion produced a false failure that had nothing to do with actual session isolation. It had to be corrected to check for tool-call absence and specific fabricated data (tracking numbers, arrival dates) instead of banning a string that could appear for an innocent reason.

## Repository structure

```
.
├── README.md
├── requirements.txt
├── .env.example
├── .gitignore
├── result.mp4               demo video
├── knowledge-base/          14 markdown policy/product docs
├── data/
│   ├── orders.json
│   └── orders-data-dictionary.md
├── src/
│   ├── agent.py             intent routing, orchestration
│   ├── rag.py                retrieval (BM25)
│   ├── tools.py               order lookup + redaction
│   ├── tracer.py             observability / structured logging
│   └── cli.py                minimal interface
└── evaluation/
    ├── visible-cases.json    supplied
    ├── additional-cases.json  ours (6 original cases)
    ├── test_evaluation.py     harness
    └── conftest.py            per-category results summary hook
```

## Demo

[Watch the demo video](./result.mp4)

Covers: a knowledge-base question with citations, an order lookup, a multi-turn follow-up, a refusal/handoff case, and the evaluation suite running.