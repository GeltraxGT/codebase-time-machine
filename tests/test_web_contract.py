"""Slice B contract tests: web UI files, no external resources, and
JS/Python retrieval parity (stopwords verbatim from CONTRACT.md, BM25 +
TF-IDF fixture ranking and time-filter behaviour via Node when available).
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
HTML = WEB / "index.html"
CSS = WEB / "timemachine.css"
JS = WEB / "timemachine.js"
CONTRACT = ROOT / "CONTRACT.md"


def read(path):
    return path.read_text(encoding="utf-8")


class TestWebFilesExist(unittest.TestCase):
    def test_web_files_exist_and_nonempty(self):
        for path in (HTML, CSS, JS):
            self.assertTrue(path.is_file(), f"missing {path}")
            self.assertGreater(path.stat().st_size, 0, f"empty {path}")

    def test_html_references_local_assets_only(self):
        html = read(HTML)
        self.assertIn('href="timemachine.css"', html)
        self.assertIn('src="timemachine.js"', html)

    def test_no_external_resources(self):
        # No CDN/font/script/style loads anywhere. Links constructed at
        # runtime from index data (e.g. GitHub commit URLs) are fine and do
        # not appear as literal src=/href= attributes in these files.
        for path in (HTML, CSS, JS):
            text = read(path)
            self.assertIsNone(
                re.search(r"""(?:src|href)\s*=\s*["'](?:https?:)?//""", text),
                f"external src/href in {path.name}",
            )
            self.assertNotIn("@import", text, f"@import in {path.name}")
            self.assertIsNone(
                re.search(r"url\(\s*['\"]?(?:https?:)?//", text),
                f"external url() in {path.name}",
            )
            self.assertNotIn("cdn", text.lower(), f"CDN reference in {path.name}")

    def test_no_eval_and_index_path(self):
        js = read(JS)
        self.assertNotIn("eval(", js)
        self.assertIn("'../data/index.json'", js)

    def test_loading_skeleton_and_states_markup(self):
        html = read(HTML)
        # Immediate loading skeleton, never a blank screen.
        self.assertIn('id="loading"', html)
        self.assertIn("skeleton", html)
        self.assertIn("Loading history index", html)
        # Designed error + empty states.
        self.assertIn('id="load-error"', html)
        self.assertIn("index may not be built yet", html)
        self.assertIn('id="empty-state"', html)
        # Honest label from the contract/task.
        self.assertIn(
            "Real history only — extractive answers with citations. No LLM.", html
        )

    def test_accessibility_hooks_present(self):
        html = read(HTML)
        css = read(CSS)
        js = read(JS)
        self.assertIn('for="repo-picker"', html)
        self.assertIn('for="era-scrubber"', html)
        self.assertIn('for="ask-input"', html)
        self.assertIn('type="range"', html)
        self.assertIn('aria-live="polite"', html)
        self.assertIn("prefers-reduced-motion", css)
        self.assertIn(":focus-visible", css)
        # Not-covered copy and threshold live in the JS.
        self.assertIn("Not covered at that point in time", js)
        self.assertIn("THRESHOLD = 0.65", js)  # mirrors Python ANSWER_THRESHOLD
        # Excerpt highlighting escapes before injecting markup.
        self.assertIn("escapeHtml", js)


class TestStopwordsParity(unittest.TestCase):
    def test_js_stopwords_match_contract_exactly(self):
        contract = read(CONTRACT)
        match = re.search(
            r"copied verbatim both sides\):\s*(.+?)\.\s*\n- Score",
            contract,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "stopword list not found in CONTRACT.md")
        contract_words = [w.strip() for w in match.group(1).replace("\n", " ").split(",")]
        contract_words = [w for w in contract_words if w]

        js = read(JS)
        js_match = re.search(r"STOPWORDS\s*=\s*\[(.*?)\];", js, re.DOTALL)
        self.assertIsNotNone(js_match, "STOPWORDS array not found in timemachine.js")
        js_words = re.findall(r"'([^']+)'", js_match.group(1))

        self.assertEqual(contract_words, js_words)
        self.assertEqual(len(js_words), 30)


NODE_FIXTURE = r"""
const tm = require(process.argv[1]);
const docs = [
  {id: 'r#1', repo: 'r', type: 'commit', date: '2026-01-05T10:00:00Z',
   title: 'Add cache layer',
   text: 'cache cache eviction policy for sessions', url: 'https://example.invalid/c1'},
  {id: 'r#2', repo: 'r', type: 'pr', date: '2026-02-01T10:00:00Z',
   title: 'Cache warming',
   text: 'warm the cache on startup', url: 'https://example.invalid/p2'},
  {id: 'r#3', repo: 'r', type: 'issue', date: '2026-01-03T10:00:00Z',
   title: 'Login bug',
   text: 'session cookie expires early', url: 'https://example.invalid/i3'},
  {id: 'other#1', repo: 'other', type: 'commit', date: '2026-01-04T10:00:00Z',
   title: 'Cache eviction everywhere',
   text: 'cache eviction cache eviction', url: 'https://example.invalid/o1'}
];
const out = {
  threshold: tm.THRESHOLD,
  stopwords: tm.STOPWORDS,
  tokens: tm.tokenize('The Quick, brown-fox! a I/O 42 x cache'),
  // Time filter: the February PR and the other repo must not leak in.
  atJan: tm.searchDocs(docs, 'cache eviction', '2026-01-31', 'r', 8)
    .map(h => ({id: h.id, score: h.score, matched: h.matchedTerms})),
  // Same query later: February PR becomes visible.
  atFeb: tm.searchDocs(docs, 'cache', '2026-02-28', 'r', 8).map(h => h.id),
  // Repo filter off: other repo's strong match ranks first.
  allRepos: tm.searchDocs(docs, 'cache eviction', '2026-01-31', null, 8).map(h => h.id),
  // No lexical overlap -> no hits (UI shows not-covered).
  uncovered: tm.searchDocs(docs, 'quantum blockchain', '2026-02-28', 'r', 8),
  // Stopword-only query -> no hits.
  stopOnly: tm.searchDocs(docs, 'what is the', '2026-02-28', 'r', 8),
  // Inclusive day granularity: doc dated exactly at `at` is included.
  inclusive: tm.searchDocs(docs, 'cache warming', '2026-02-01', 'r', 8).map(h => h.id),
  escaped: tm.escapeHtml('<script>alert("x")</script>'),
  // Weak match: lone query term buried in one long doc. norm(BM25) gives
  // the top candidate the full 0.6, so the score must land just above 0.6
  // but below the 0.65 not-covered threshold (Python measured ~0.601).
  weak: (() => {
    const filler = Array.from({length: 200}, (_, i) => 'filler' + i).join(' ');
    const weakDocs = [{id: 'w#1', repo: 'r', type: 'file', date: '2026-01-10',
      title: 'Big readme', text: 'zebra ' + filler, url: ''}];
    for (let i = 0; i < 9; i++) {
      weakDocs.push({id: 'w#' + (i + 2), repo: 'r', type: 'commit',
        date: '2026-01-10', title: 'unrelated ' + i,
        text: 'nothing relevant here ' + i, url: ''});
    }
    const hits = tm.searchDocs(weakDocs, 'zebra', '2026-01-31', 'r', 8);
    return hits.length ? hits[0].score : null;
  })()
};
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "node not available for JS parity tests")
class TestJsRetrievalParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        proc = subprocess.run(
            ["node", "-e", NODE_FIXTURE, str(JS)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode != 0:
            raise AssertionError(f"node fixture failed: {proc.stderr}")
        cls.out = json.loads(proc.stdout)

    def test_threshold_and_stopwords_exposed(self):
        self.assertEqual(self.out["threshold"], 0.65)
        self.assertEqual(len(self.out["stopwords"]), 30)
        self.assertEqual(self.out["stopwords"][:3], ["the", "a", "an"])

    def test_tokenize_rules(self):
        # Lowercase, split on non-alphanumeric, drop <2 chars and stopwords.
        self.assertEqual(
            self.out["tokens"], ["quick", "brown", "fox", "42", "cache"]
        )

    def test_time_and_repo_filter_and_ranking(self):
        at_jan = self.out["atJan"]
        self.assertEqual([h["id"] for h in at_jan], ["r#1"])
        self.assertGreaterEqual(at_jan[0]["score"], 0.65)
        self.assertEqual(sorted(at_jan[0]["matched"]), ["cache", "eviction"])

    def test_later_era_sees_more_docs(self):
        self.assertEqual(sorted(self.out["atFeb"]), ["r#1", "r#2"])

    def test_all_repos_scope(self):
        self.assertEqual(self.out["allRepos"][0], "other#1")
        self.assertIn("r#1", self.out["allRepos"])
        self.assertNotIn("r#2", self.out["allRepos"])  # still time-filtered

    def test_not_covered_cases(self):
        self.assertEqual(self.out["uncovered"], [])
        self.assertEqual(self.out["stopOnly"], [])

    def test_inclusive_day_granularity(self):
        self.assertIn("r#2", self.out["inclusive"])

    def test_weak_match_below_not_covered_threshold(self):
        # Top candidate always earns 0.6 from max-normalised BM25; a lone
        # term in a long doc adds almost no cosine, so it stays < 0.65.
        self.assertIsNotNone(self.out["weak"])
        self.assertGreater(self.out["weak"], 0.6)
        self.assertLess(self.out["weak"], 0.65)

    def test_escape_html(self):
        self.assertEqual(
            self.out["escaped"],
            "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;",
        )


if __name__ == "__main__":
    unittest.main()
