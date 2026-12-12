"""Lexical retrieval for Codebase Time Machine (mirrored in JS, Slice B).

Score = 0.6 * norm(BM25) + 0.4 * TF-IDF cosine, where BM25 uses
k1=1.5, b=0.75 over title terms (x3) + text terms, norm(BM25) is the
BM25 score divided by the maximum BM25 score in the candidate set, and
the cosine uses tf*idf vectors with idf = ln((N+1)/(df+1)) + 1.
BM25 idf is the non-negative form ln(1 + (N - df + 0.5)/(df + 0.5)).
Candidates are docs passing the repo/time filters that share at least
one query term. The JS implementation must reproduce these formulas,
the stopword list and the answer threshold exactly.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import datetime, timezone

# Verbatim from CONTRACT.md; copied identically on the JS side.
STOPWORDS = frozenset([
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for",
    "on", "with", "as", "at", "by", "from", "this", "that", "be", "are",
    "was", "were", "how", "what", "when", "why", "does", "do", "did",
])

BM25_K1 = 1.5
BM25_B = 0.75
TITLE_WEIGHT = 3

# Top final score below this is an honest "not covered". Note the top
# candidate always earns the full 0.6 BM25 component (norm divides by
# the candidate max), so any threshold <= 0.6 could never trigger; the
# cosine term has to do the discriminating. Empirically a lone query
# term buried in a long unrelated doc scores ~0.60, a single exact-term
# body match ~0.69, and title/multi-term matches 0.73+. 0.65 sits in
# the gap: weak partial overlap is not covered, real matches answer.
ANSWER_THRESHOLD = 0.65

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text):
    """Lowercase, split on non-alphanumeric, drop <2 chars and stopwords."""
    if not text:
        return []
    return [
        tok for tok in _TOKEN_RE.findall(text.lower())
        if len(tok) >= 2 and tok not in STOPWORDS
    ]


def _parse_datetime(value):
    """Parse an ISO date/datetime to an aware datetime, or None."""
    if not value:
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:  # YYYY-MM-DD
            return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _within_time(doc_date, at):
    """True if doc_date <= at (inclusive).

    A date-only ``at`` (YYYY-MM-DD) means the end of that day, so any doc
    dated that day counts. A full ISO ``at`` compares exactly.
    """
    if at is None:
        return True
    at_text = str(at).strip()
    if len(at_text) == 10:
        return str(doc_date or "")[:10] <= at_text
    at_dt = _parse_datetime(at_text)
    doc_dt = _parse_datetime(doc_date)
    if at_dt is None or doc_dt is None:
        return str(doc_date or "") <= at_text
    return doc_dt <= at_dt


def _excerpt(text, query_terms, width=240):
    """~``width`` chars around the first matching term, single-line-ish."""
    collapsed = re.sub(r"\s+", " ", text or "").strip()
    if not collapsed:
        return ""
    lower = collapsed.lower()
    first = None
    for term in query_terms:
        match = re.search(r"\b" + re.escape(term) + r"\b", lower)
        if match and (first is None or match.start() < first):
            first = match.start()
    if first is None:
        snippet = collapsed[:width]
        return snippet + ("…" if len(collapsed) > width else "")
    start = max(0, first - width // 3)
    end = min(len(collapsed), start + width)
    start = max(0, end - width)
    snippet = collapsed[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(collapsed):
        snippet += "…"
    return snippet


class Retriever:
    """BM25 + TF-IDF cosine retriever over contract-shaped docs.

    Docs are dicts ``{id, repo, type, date, title, text, url}``.
    """

    def __init__(self, docs):
        self.docs = list(docs or [])
        self._term_freqs = []
        self._doc_lengths = []
        doc_freq = Counter()
        for doc in self.docs:
            tokens = tokenize(doc.get("title")) * TITLE_WEIGHT + tokenize(doc.get("text"))
            freqs = Counter(tokens)
            self._term_freqs.append(freqs)
            self._doc_lengths.append(len(tokens))
            for term in freqs:
                doc_freq[term] += 1
        self._doc_freq = doc_freq
        self._avg_length = (
            sum(self._doc_lengths) / len(self._doc_lengths)
            if self._doc_lengths else 0.0
        )

    def _bm25_idf(self, term):
        n = len(self.docs)
        df = self._doc_freq.get(term, 0)
        return math.log(1.0 + (n - df + 0.5) / (df + 0.5))

    def _tfidf_idf(self, term):
        n = len(self.docs)
        df = self._doc_freq.get(term, 0)
        return math.log((n + 1) / (df + 1)) + 1.0

    def search(self, query, at=None, repo=None, limit=5):
        """Return ``[{doc, score, excerpt}]`` sorted by score descending.

        ``at`` restricts to docs dated <= at (inclusive; date-only means
        end of that day). ``repo`` restricts to one repo name.
        """
        query_terms = tokenize(query)
        if not query_terms or not self.docs or limit < 1:
            return []
        query_freqs = Counter(query_terms)
        query_vector = {
            term: count * self._tfidf_idf(term)
            for term, count in query_freqs.items()
        }
        query_norm = math.sqrt(sum(v * v for v in query_vector.values()))

        candidates = []  # (doc_index, bm25, cosine)
        for idx, doc in enumerate(self.docs):
            if repo is not None and doc.get("repo") != repo:
                continue
            if not _within_time(doc.get("date"), at):
                continue
            freqs = self._term_freqs[idx]
            if not any(term in freqs for term in query_freqs):
                continue
            length = self._doc_lengths[idx]
            length_norm = (
                1.0 - BM25_B + BM25_B * (length / self._avg_length)
                if self._avg_length else 1.0
            )
            bm25 = 0.0
            dot = 0.0
            for term in query_freqs:
                tf = freqs.get(term, 0)
                if not tf:
                    continue
                bm25 += self._bm25_idf(term) * (
                    tf * (BM25_K1 + 1.0) / (tf + BM25_K1 * length_norm)
                )
                dot += query_vector[term] * tf * self._tfidf_idf(term)
            doc_norm = math.sqrt(sum(
                (tf * self._tfidf_idf(term)) ** 2 for term, tf in freqs.items()
            ))
            cosine = dot / (query_norm * doc_norm) if query_norm and doc_norm else 0.0
            candidates.append((idx, bm25, cosine))

        if not candidates:
            return []
        max_bm25 = max(bm25 for _, bm25, _ in candidates)
        results = []
        for idx, bm25, cosine in candidates:
            norm_bm25 = bm25 / max_bm25 if max_bm25 > 0 else 0.0
            score = 0.6 * norm_bm25 + 0.4 * cosine
            doc = self.docs[idx]
            results.append({
                "doc": doc,
                "score": score,
                "excerpt": _excerpt(doc.get("text") or doc.get("title"), query_terms),
            })
        results.sort(key=lambda r: (-r["score"], str(r["doc"].get("id") or "")))
        return results[:limit]


def answer(index, query, at=None, repo=None, limit=5, threshold=ANSWER_THRESHOLD):
    """Extractive answer over an index dict, doc list, or Retriever.

    Returns ``{answered, results, threshold}``. When there are no
    results or the top score is below ``threshold`` the answer is an
    honest not-covered: ``answered`` is False and ``results`` is empty
    (weak matches are never presented as an answer).
    """
    if isinstance(index, Retriever):
        retriever = index
    elif isinstance(index, dict):
        retriever = Retriever(index.get("docs") or [])
    else:
        retriever = Retriever(index or [])
    results = retriever.search(query, at=at, repo=repo, limit=limit)
    if not results or results[0]["score"] < threshold:
        return {"answered": False, "results": [], "threshold": threshold}
    return {"answered": True, "results": results, "threshold": threshold}
