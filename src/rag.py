import glob
import re
import yaml
from rank_bm25 import BM25Okapi

def parse_markdown_files():
    chunks = []
    for filepath in glob.glob("knowledge-base/*.md"):
        filename = filepath.replace("\\", "/").split("/")[-1]
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()

        yaml_match = re.match(r"^---\n(.*?)\n---\n(.*)", content, re.DOTALL)
        if not yaml_match:
            continue

        front_matter = yaml.safe_load(yaml_match.group(1))
        body = yaml_match.group(2)

        # Exclude superseded policies or internal developer migration notes.
        # NOTE: front matter uses `status: internal` (same field as `status: superseded`),
        # not a separate `type` field -- the old check here never actually matched
        # 14-internal-content-migration-notes.md, so its injection text was being retrieved.
        if front_matter.get("status") in ("superseded", "internal"):
            continue

        sections = re.split(r"\n(?=##?\s)", body)
        for sec in sections:
            header_match = re.search(r"^##?\s+(.*)", sec)
            heading = header_match.group(1).strip() if header_match else "Overview"
            clean_heading = re.sub(r"[^\w\s-]", "", heading.lower()).replace(" ", "-")

            chunks.append({
                "filename": filename,
                "heading": heading,
                "citation": f"{filename}#{clean_heading}",
                "content": sec.strip(),
                # Preserved front-matter metadata, per the assignment's requirement
                # to "preserve useful metadata from the document front matter" --
                # previously this was read only to apply the filter above, then discarded.
                "doc_id": front_matter.get("doc_id"),
                "category": front_matter.get("category"),
                "status": front_matter.get("status"),
                "last_updated": str(front_matter.get("last_updated")) if front_matter.get("last_updated") is not None else None,
            })

    return chunks

def _tokenize(text: str):
    # Strip punctuation so "window?" matches "window", "days." matches "days", etc.
    # Plain .split() left trailing punctuation attached to tokens, which silently
    # zeroed out BM25 scores for almost any naturally-phrased question.
    return re.findall(r"[a-z0-9]+", text.lower())


chunks = parse_markdown_files()
corpus = [_tokenize(c["content"]) for c in chunks]
bm25 = BM25Okapi(corpus) if corpus else None

def retrieve_passages(query: str, top_k: int = 3):
    if not bm25:
        return []
    tokenized_query = _tokenize(query)
    if not tokenized_query:
        return []

    scores = bm25.get_scores(tokenized_query)

    # BM25's IDF can legitimately be 0 (or tie at 0) on small corpora / short
    # documents even when a query term genuinely appears in a chunk, so
    # "score > 0" is not a safe signal for "nothing relevant." Use raw token
    # overlap as the real relevance gate, and BM25 score only for ranking.
    query_set = set(tokenized_query)
    overlaps = [len(query_set & set(_tokenize(c["content"]))) for c in chunks]

    if not any(overlaps):
        return []

    ranked = sorted(
        range(len(chunks)), key=lambda i: (scores[i], overlaps[i]), reverse=True
    )[:top_k]
    results = []
    for i in ranked:
        if overlaps[i] > 0 or scores[i] > 0:
            chunk = dict(chunks[i])
            chunk["score"] = round(float(scores[i]), 4)
            chunk["overlap"] = overlaps[i]
            results.append(chunk)
    return results