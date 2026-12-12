import unittest

from timemachine.retrieval import STOPWORDS, Retriever, answer, tokenize


def doc(id, title, text, date="2026-01-01T00:00:00Z", repo="ci-healer", type="commit"):
    return {
        "id": id, "repo": repo, "type": type, "date": date,
        "title": title, "text": text, "url": f"https://example.test/{id}",
    }


DOCS = [
    doc("d1", "Add timeline scrubber",
        "The scrubber lets you drag through eras and see the file tree change.",
        date="2026-01-02T10:00:00Z"),
    doc("d2", "Fix pagination bug",
        "Commits endpoint pagination dropped the last page of results.",
        date="2026-01-03T10:00:00Z"),
    doc("d3", "Retrieval ranking",
        "BM25 scoring with title boost ranks the scrubber docs first.",
        date="2026-01-10T10:00:00Z"),
    doc("d4", "Other repo scrubber",
        "A scrubber in another repository entirely.",
        date="2026-01-02T12:00:00Z", repo="paper-to-playable"),
]


class TokenizeTest(unittest.TestCase):
    def test_stopwords_verbatim(self):
        self.assertEqual(
            STOPWORDS,
            frozenset(
                "the a an and or of to in is it for on with as at by from "
                "this that be are was were how what when why does do did".split()
            ),
        )

    def test_tokenize_rules(self):
        self.assertEqual(
            tokenize("How does the BM25-scoring work? A x-ray of eras!"),
            ["bm25", "scoring", "work", "ray", "eras"],
        )
        self.assertEqual(tokenize(""), [])
        self.assertEqual(tokenize(None), [])


class RetrieverTest(unittest.TestCase):
    def setUp(self):
        self.retriever = Retriever(DOCS)

    def test_ranks_relevant_doc_first(self):
        results = self.retriever.search("pagination commits endpoint")
        self.assertEqual(results[0]["doc"]["id"], "d2")
        self.assertGreater(results[0]["score"], 0)
        self.assertIn("pagination", results[0]["excerpt"].lower())

    def test_title_boost(self):
        docs = [
            doc("title-hit", "Scrubber design", "Some unrelated body text here."),
            doc("body-hit", "Unrelated heading", "The scrubber appears once in body."),
        ]
        results = Retriever(docs).search("scrubber")
        self.assertEqual(results[0]["doc"]["id"], "title-hit")

    def test_time_filter_excludes_future_docs(self):
        results = self.retriever.search("scrubber", at="2026-01-05")
        ids = [r["doc"]["id"] for r in results]
        self.assertIn("d1", ids)
        self.assertNotIn("d3", ids)  # dated 2026-01-10

    def test_time_filter_date_only_is_inclusive_of_that_day(self):
        results = self.retriever.search("scrubber", at="2026-01-02")
        ids = [r["doc"]["id"] for r in results]
        self.assertIn("d1", ids)  # 2026-01-02T10:00, same day as `at`
        self.assertIn("d4", ids)

    def test_time_filter_full_iso_is_exact(self):
        results = self.retriever.search("scrubber", at="2026-01-02T11:00:00Z")
        ids = [r["doc"]["id"] for r in results]
        self.assertIn("d1", ids)       # 10:00 <= 11:00
        self.assertNotIn("d4", ids)    # 12:00 > 11:00

    def test_repo_filter(self):
        results = self.retriever.search("scrubber", repo="paper-to-playable")
        self.assertEqual([r["doc"]["id"] for r in results], ["d4"])

    def test_limit_and_empty_query(self):
        self.assertEqual(len(self.retriever.search("scrubber", limit=1)), 1)
        self.assertEqual(self.retriever.search("the and of"), [])
        self.assertEqual(self.retriever.search("nonexistentterm"), [])

    def test_excerpt_window(self):
        long_text = ("filler words here. " * 40) + "needleterm appears now. " + ("more filler. " * 40)
        results = Retriever([doc("x", "T", long_text)]).search("needleterm")
        excerpt = results[0]["excerpt"]
        self.assertIn("needleterm", excerpt)
        self.assertLessEqual(len(excerpt), 245)
        self.assertNotIn("\n", excerpt)


class AnswerTest(unittest.TestCase):
    def test_answered_with_citations(self):
        result = answer({"docs": DOCS}, "how does pagination work")
        self.assertTrue(result["answered"])
        self.assertEqual(result["results"][0]["doc"]["id"], "d2")

    def test_not_covered_when_no_match(self):
        result = answer({"docs": DOCS}, "quantum chromodynamics lattice")
        self.assertFalse(result["answered"])
        self.assertEqual(result["results"], [])

    def test_not_covered_before_docs_existed(self):
        result = answer({"docs": DOCS}, "scrubber", at="2025-12-31")
        self.assertFalse(result["answered"])
        self.assertEqual(result["results"], [])

    def test_below_threshold_is_not_covered(self):
        # A single common term buried in a long unrelated doc scores low.
        docs = [doc("weak", "Release notes", ("alpha beta gamma delta " * 60) + "scrubber")]
        result = answer(docs, "scrubber quantum lattice chromodynamics")
        self.assertFalse(result["answered"])


if __name__ == "__main__":
    unittest.main()
