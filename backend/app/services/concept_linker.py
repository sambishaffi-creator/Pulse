"""TCCL - TF-IDF Cross-Unit Concept Linker.

Decides that two concepts from DIFFERENT units are related by measuring how similar their
actual note text is.  No AI and no predefined relationship table: a link exists only when the
student's own notes share distinctive vocabulary, and each link records the shared terms that
justify it.

Method
------
1. Each concept's text = its heading (counted 3x, headings are dense signal) + its note paragraphs.
2. Tokens are lower-cased, stop-words removed, stemmed (text_similarity), so "normalising" ~ "normalisation".
3. Weight w(t,d) = (1 + ln tf) * ln((1 + N) / (1 + df)) + 1      (sublinear TF, smoothed IDF)
   Words used in many concepts (e.g. "data") get little weight; distinctive words get a lot.
4. Similarity = cosine(w_d1, w_d2).  A link is kept when cosine >= MIN_SIMILARITY, the two concepts
   share >= MIN_SHARED_TERMS distinctive stems, and it is among the TOP_K strongest for both ends.
"""
import math
from collections import Counter

from app.services.text_similarity import stem_tokens, tokenize

MIN_SIMILARITY = 0.22
MIN_SHARED_TERMS = 2
TOP_K = 3
HEADING_BOOST = 3
RELATION = "related_across_units"


def _terms(title, text):
    return stem_tokens(tokenize(((title or "") + " ") * HEADING_BOOST + (text or "")))


def build_vectors(items):
    """items: [{"id","title","text"}] -> {id: {stem: weight}} (unit-length normalised)."""
    counts = {i["id"]: Counter(_terms(i.get("title"), i.get("text"))) for i in items}
    n = len(items)
    df = Counter()
    for c in counts.values():
        df.update(c.keys())
    vectors = {}
    for cid, c in counts.items():
        vec = {t: (1 + math.log(tf)) * (math.log((1 + n) / (1 + df[t])) + 1.0) for t, tf in c.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        vectors[cid] = {t: v / norm for t, v in vec.items()}
    return vectors, df


def cosine(a, b):
    if len(a) > len(b):
        a, b = b, a
    return sum(w * b[t] for t, w in a.items() if t in b)


def link_concepts(items, min_similarity=MIN_SIMILARITY, top_k=TOP_K):
    """Return [{"a","b","similarity","shared_terms"}] for concept pairs from different units."""
    if len(items) < 2:
        return []
    vectors, df = build_vectors(items)
    unit_of = {i["id"]: i["unit_id"] for i in items}
    n = len(items)
    candidates = []
    ids = [i["id"] for i in items]
    for x in range(len(ids)):
        for y in range(x + 1, len(ids)):
            a, b = ids[x], ids[y]
            if unit_of[a] == unit_of[b]:
                continue
            sim = cosine(vectors[a], vectors[b])
            if sim < min_similarity:
                continue
            shared = sorted(((vectors[a][t] * vectors[b][t], t) for t in vectors[a].keys() & vectors[b].keys()), reverse=True)
            distinctive = [t for _, t in shared if df[t] <= max(2, n // 2)]
            if len(distinctive) < MIN_SHARED_TERMS:
                continue
            candidates.append({"a": a, "b": b, "similarity": round(min(0.95, sim), 4), "shared_terms": distinctive[:6]})
    # keep a pair only if it is within the top_k strongest for BOTH of its concepts
    rank = {}
    for c in sorted(candidates, key=lambda c: -c["similarity"]):
        for end in (c["a"], c["b"]):
            rank.setdefault(end, []).append(c)
    keep_ids = {id(c) for lst in rank.values() for c in lst[:top_k]}
    kept_both = [c for c in candidates if id(c) in keep_ids and
                 c in rank[c["a"]][:top_k] and c in rank[c["b"]][:top_k]]
    return sorted(kept_both, key=lambda c: -c["similarity"])
