# Codebase Time Machine

**Crazy Concepts series (GeltraxGT) — scrub through a repo's history and ask
questions at any point in time.**

Pick a repository, drag the timeline to an era, see what the repo looked like
then (file tree, languages, what was added/removed), and ask what was true at
that point. Answers are extractive — quoted excerpts from commits, pull
requests, issues and key files dated **on or before** the era you picked, each
with a citation link. Nothing from the future leaks in, and when the record
doesn't cover a question, it says so instead of inventing an answer.

**Live:** https://geltraxgt.github.io/codebase-time-machine/

![Codebase Time Machine home](docs/screenshots/home.png)

![Scrubbing through Agent Swarm Theatre eras](docs/screenshots/scrub.gif)

![Cited answer cards](docs/screenshots/ask-latest.png)

## How it works

```
GitHub API ──ingest──▶ data/index.json ──▶ web UI (scrub + ask)
   commits, PRs,        eras + docs        CLI (ask / eras)
   issues, trees,
   key files
```

- **Eras.** Each repo's commits are split into at most 12 contiguous
  *quantile eras* (near-equal commit counts), so even a repo born today is
  scrubbable. Each era carries the recursive file tree at its closing
  commit, language byte-share from file extensions, and added/removed paths
  versus the previous era.
- **Documents.** Commits, PRs, issues, and top-level key files
  (README / `*.md` per era, deduplicated when unchanged across eras) become
  searchable documents with real dates and URLs.
- **Retrieval.** Hybrid BM25 (k1=1.5, b=0.75, title terms ×3) + TF-IDF
  cosine, `0.6·norm(BM25) + 0.4·cosine`, implemented identically in Python
  and JavaScript (shared stopword list, parity-tested). A time filter
  restricts documents to `date ≤ at`. Below the answer threshold (0.65 —
  see `timemachine/retrieval.py` for why a lower one could never trigger)
  the answer is an honest "not covered at that point in time".
- **Secret safety.** Credential-named files (`.env*`, `*credential*`,
  `*secret*`, `*.pem`, `*.key`, `id_rsa*`, service-account JSON) are never
  ingested — not even listed in era trees — and every document passes a
  secret-pattern scan; matching documents are dropped and counted.
- **No LLM.** Answers quote the record. An optional bring-your-own-key hook
  is allowed by the contract but not included.

## Corpus (shipped `data/index.json`, built 2026-12-12)

GeltraxGT repos only. Skill-Info is deliberately excluded as too large.

| Repo | Eras | Docs | Commits / PRs / Issues / Files | History span | Files at latest era |
| --- | ---: | ---: | --- | --- | ---: |
| ci-healer | 12 | 32 | 20 / 5 / 3 / 4 | 2026-12-12 | 37 |
| paper-to-playable | 10 | 21 | 10 / 4 / 3 / 4 | 2026-12-12 | 32 |
| agent-swarm-theatre | 12 | 24 | 14 / 4 / 3 / 3 | 2026-12-12 | 41 |
| uniminute_New | 6 | 9 | 6 / 0 / 0 / 3 | 2026-12-06 | 129 |

Total: **4 repos, 40 eras, 86 documents, ~0.2 MB index.** Ingest report:
0 documents dropped by the secret scan, 2 credential files excluded,
63 unchanged key-file duplicates deduplicated.

## Quickstart

```bash
git clone https://github.com/GeltraxGT/codebase-time-machine.git
cd codebase-time-machine

./bin/timemachine eras --repo ci-healer
./bin/timemachine ask "why does CI Healer never auto-merge?" --repo ci-healer
./bin/timemachine ask "what does Uniminute deliver?" --repo uniminute_New --at 2026-12-06
./bin/timemachine ask "what does Uniminute deliver?" --repo uniminute_New --at 2026-12-05
# → Not covered at that point in time. (exit 2 — the repo did not exist yet)

# Rebuild the corpus from the GitHub API (token optional, raises rate limits):
GITHUB_TOKEN=... ./bin/timemachine ingest --repos ci-healer,paper-to-playable,agent-swarm-theatre,uniminute_New

# Web UI locally:
python3 -m http.server 8000   # then open http://localhost:8000/web/
```

Exit codes: `0` answered/success, `2` not covered at that point in time,
`1` error. `python3 -m timemachine` works too.

## Tests

```bash
python3 -m unittest discover -s tests -v   # 74 tests, no network
```

Era bucketing, retrieval ranking/time-filter, secret-scan drops, ingest
against a fake API, CLI exit codes, and web contract tests including
Node-based JS retrieval parity. CI runs Python 3.10 + 3.12.

## Honest limits

- **Young repos, short history.** Three of the four corpus repos were born
  on 2026-12-12; their eras are slices of a single day. The machine gets
  more interesting as the repos age — re-run `ingest` to refresh.
- **Day granularity in the UI.** Eras on the same calendar day share the
  same answer set (the scrubber's "at" is the era's end date). The Python
  retriever supports exact timestamps; the CLI `--at` takes a date.
- **Lexical retrieval, extractive answers.** It quotes the best-matching
  record; it does not understand or summarise. Weak matches are refused
  rather than dressed up.
- **Key files only.** File documents are top-level README/`*.md` per era,
  capped at 6,000 chars; source code itself is represented by trees,
  languages and commit messages, not full-text indexed.
- **Caps.** Ingest caps commits/PRs/issues per repo (500 each) and doc
  text lengths, keeping the index small enough to ship statically.
- **Skill-Info excluded** from the default corpus (tens of thousands of
  files); pass `--repos` to build a different corpus.

## What it could become

- A daily scheduled re-ingest so the timeline grows on its own.
- Era diffs of key files (README then vs now, side by side).
- "Architecture at era N" diagrams generated from the tree.
- Decision archaeology: link answers to the PR/issue discussion that
  decided them (sibling of Decision Memory).
- More corpus repos as GeltraxGT grows, with per-repo index shards.

## Series

Part of the Crazy Concepts series under GeltraxGT: CI Healer (#3),
Paper-to-Playable (#4), Agent Swarm Theatre (#5), and the parallel slate
this repo shipped with (Agent Arena, Agent Factory, Decision Memory,
Repo Pet, …). Real history only — no backdating, no farming.

MIT licence. See `CONTRACT.md` for the binding design.
