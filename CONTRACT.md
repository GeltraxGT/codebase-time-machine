# Codebase Time Machine — binding contract

Crazy Concepts series, GeltraxGT only. Scrub through a repo's history and ask
questions at any point in time. Real history only: no backdating, no farming,
no fabricated eras. Index GeltraxGT repos only; never touch Geltrax69.

## Corpus

Ingested via the GitHub API (owner token) for a configured repo list
(default: `ci-healer`, `paper-to-playable`, `agent-swarm-theatre`,
`uniminute_New` — Skill-Info is deliberately excluded as too large).

Per repo, ingest collects:

- commits (sha, date, author, message, url)
- pull requests (number, title, body excerpt, state, created/merged dates, url)
- issues (number, title, body excerpt, state, created date, url; PRs excluded)
- era snapshots: at each era's closing commit, the recursive file tree
  (path + size), file count, and language byte-share approximated from file
  extensions; plus contents of key files (README and other top-level docs,
  capped per file) as searchable documents dated at that era.

## Eras

An era is a time bucket over a repo's commit span. Bucket width adapts to the
span: span ≤ 2 days → hourly buckets are NOT used; instead eras are formed by
splitting the sorted commit list into at most 12 contiguous groups with
near-equal commit counts (quantile eras), each era labelled by its date range.
This keeps young repos (born today) scrubbable and old repos readable.
Era fields: `id` (`<repo>#<n>`), `repo`, `index`, `start`, `end` (ISO dates),
`closing_sha`, `commit_count`, `tree` (list of `{path, size}`),
`file_count`, `languages` (map ext-language → bytes), `added`/`removed`
(path lists vs previous era).

## Documents and index

`data/index.json` is the single shipped artefact the web UI and CLI read:

```json
{
  "generated_at": "ISO",
  "repos": [{"name": "...", "url": "...", "created_at": "...",
             "description": "...", "eras": [era, ...]}],
  "docs": [{"id": "...", "repo": "...", "type": "commit|pr|issue|file",
            "date": "ISO", "title": "...", "text": "...", "url": "..."}]
}
```

- File documents are dated at their era end and carry the era id in `id`.
- Secret safety: credential-named files (`.env*`, `*credential*`, `*secret*`,
  `*.pem`, `*.key`, `id_rsa*`, service-account JSON) are never ingested;
  every document text passes a secret-pattern scan (private keys, AWS/GitHub/
  generic token shapes, `password=`/`api_key=` assignments) and matching
  documents are dropped, counted in the ingest report.
- Index size target < 5 MB; truncate doc text (commits 2000 chars,
  PR/issue bodies 3000, files 6000).

## Retrieval (identical in Python and JS)

- Tokenize: lowercase, split on non-alphanumeric, drop tokens < 2 chars and a
  small shared stopword list (defined once here, copied verbatim both sides):
  the, a, an, and, or, of, to, in, is, it, for, on, with, as, at, by, from,
  this, that, be, are, was, were, how, what, when, why, does, do, did.
- Score = BM25 (k1=1.5, b=0.75) over title+text (title terms ×3) combined
  with TF-IDF cosine; final = 0.6·norm(BM25) + 0.4·cosine.
- Time filter: `--at <date>` / scrubber position restricts docs to
  `date ≤ at` (inclusive, day granularity in UI, exact in CLI).
- Answers are extractive: top docs with quoted excerpts and citations
  (commit sha / PR / issue / file path + date + url). Below a score
  threshold the answer is an honest "not covered at that point in time".
- No LLM required. Optional BYO-key hook may exist, off by default, labelled.

## CLI

- `timemachine ingest [--repos a,b,c] [--out data/index.json]` — build index
  via GitHub API (token from `GITHUB_TOKEN` env; in this workspace the
  coordinator supplies it through the connector surrogate).
- `timemachine ask "<question>" [--at YYYY-MM-DD] [--repo name] [--index path]`
  — extractive cited answer. Exit codes: 0 answered, 2 not covered, 1 error.
- `timemachine eras [--repo name]` — list eras.

## Web UI (`web/`, vanilla, no external resources)

- Immediate loading skeleton, never a blank screen; designed empty/error states.
- Repo picker, timeline scrubber (range input + era ticks), era view
  (date range, commit count, file tree, languages bar, added/removed vs
  previous era), ask box answering from docs ≤ scrubber date with citations,
  honest not-covered state. Keyboard operable, `prefers-reduced-motion`
  respected, status never colour-only.
- Loads `../data/index.json`; root `index.html` redirects to `web/`.

## Slices

- A: `timemachine/ingest.py`, `timemachine/eras.py`, `timemachine/retrieval.py`
  + tests (era bucketing, retrieval ranking, time-filter correctness,
  secret-scan drops).
- B: `web/index.html`, `web/timemachine.css`, `web/timemachine.js` + UI
  contract tests (JS retrieval parity on a fixture).
- C: `timemachine/cli.py`, `timemachine/__main__.py`, `bin/timemachine`
  (executable bit preserved) + CLI tests.

Coordinator: repo, contract, PR sequencing/merging after green CI, corpus
build (`data/index.json`), Pages deploy, screenshots/GIF, README, final
verification (fresh clone, tests, CI, live 200, citation spot-check).

## Verification bar

- unittest suite green locally and in CI (Python 3.10 + 3.12).
- Citation spot-check: sampled docs verified against the GitHub API.
- UI replay/scrub/ask error-free in headless Chromium; live Pages 200.
- Honest limits in README (young repos = short history, quantile eras,
  lexical retrieval, extractive answers, Skill-Info excluded).
