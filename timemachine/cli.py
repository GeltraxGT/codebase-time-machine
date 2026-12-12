"""Command-line interface for Codebase Time Machine (Slice C).

Subcommands:
    timemachine ingest [--repos a,b,c] [--out data/index.json] [--owner NAME]
    timemachine ask "<question>" [--at YYYY-MM-DD] [--repo NAME]
                    [--index data/index.json] [--limit N]
    timemachine eras [--repo NAME] [--index data/index.json]

Exit codes: 0 success / answered, 2 ask not covered at that point in
time, 1 any error (including running with no arguments, which prints
help). ``--help`` exits 0.

Slice A modules (``timemachine.ingest`` / ``timemachine.retrieval``) are
imported lazily inside the subcommand handlers, so ``--help`` and
``eras`` work even before Slice A is merged, and tests can inject fake
modules through ``sys.modules``.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_INDEX = "data/index.json"
DEFAULT_OWNER = "GeltraxGT"
# Fallback only if Slice A's ingest module lacks DEFAULT_REPOS;
# mirrors the default corpus in CONTRACT.md.
_FALLBACK_REPOS = ["ci-healer", "paper-to-playable", "agent-swarm-theatre",
                   "uniminute_New"]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CliError(Exception):
    """An expected, user-facing error: message to stderr, exit 1."""


class _ParserExit(Exception):
    """Raised instead of SystemExit so main() can return the code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that never raises SystemExit.

    argparse normally exits 2 on bad arguments; this CLI's contract is
    exit 1 for errors and 2 only for "ask: not covered", so parse
    errors are funnelled back to main() as CliError.
    """

    def error(self, message):
        raise CliError(message)

    def exit(self, status=0, message=None):
        if message:
            stream = sys.stderr if status else sys.stdout
            stream.write(message)
        raise _ParserExit(status)


def _build_parser():
    parser = _Parser(
        prog="timemachine",
        description="Scrub through a repo's history and ask questions "
                    "at any point in time.",
        epilog="Exit codes: 0 answered/success, 2 ask not covered at "
               "that point in time, 1 error (no arguments prints this "
               "help and exits 1).",
    )
    sub = parser.add_subparsers(dest="command", metavar="command")

    p_ingest = sub.add_parser(
        "ingest",
        help="build data/index.json from the GitHub API",
        description="Build the index via the GitHub API "
                    "(token from the GITHUB_TOKEN environment).",
    )
    p_ingest.add_argument(
        "--repos", metavar="a,b,c", default=None,
        help="comma-separated repo names (default: the configured corpus)")
    p_ingest.add_argument(
        "--out", metavar="PATH", default=DEFAULT_INDEX,
        help=f"where to write the index (default: {DEFAULT_INDEX})")
    p_ingest.add_argument(
        "--owner", metavar="NAME", default=DEFAULT_OWNER,
        help=f"GitHub owner to ingest from (default: {DEFAULT_OWNER})")

    p_ask = sub.add_parser(
        "ask",
        help="ask a question, answered extractively with citations",
        description="Answer a question from documents at or before --at, "
                    "with citations. Exit 2 when not covered.",
    )
    p_ask.add_argument("question", help="the question to ask")
    p_ask.add_argument(
        "--at", metavar="YYYY-MM-DD", default=None,
        help="only consider documents dated on or before this date")
    p_ask.add_argument(
        "--repo", metavar="NAME", default=None,
        help="restrict to a single repo")
    p_ask.add_argument(
        "--index", metavar="PATH", default=DEFAULT_INDEX,
        help=f"index file to read (default: {DEFAULT_INDEX})")
    p_ask.add_argument(
        "--limit", metavar="N", type=int, default=5,
        help="maximum cited results (default: 5)")

    p_eras = sub.add_parser(
        "eras",
        help="list repos and their eras",
        description="List each repo's eras: date range, commits, files, "
                    "top languages.",
    )
    p_eras.add_argument(
        "--repo", metavar="NAME", default=None,
        help="only show this repo")
    p_eras.add_argument(
        "--index", metavar="PATH", default=DEFAULT_INDEX,
        help=f"index file to read (default: {DEFAULT_INDEX})")

    return parser


def _load_slice_a_module(name):
    """Import a Slice A module, honouring sys.modules injection.

    Tests (and only tests) place fakes in sys.modules; checking there
    first keeps that reliable even though the real module may not
    exist yet in this clone.
    """
    module = sys.modules.get(name)
    if module is not None:
        return module
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise CliError(
            f"{name} is not available ({exc}); "
            "the ingest/retrieval modules have not been merged yet"
        ) from exc


def _load_index(path):
    """Load and minimally validate an index JSON file."""
    index_path = Path(path)
    if not index_path.is_file():
        raise CliError(
            f"index not found: {path} "
            "(run `timemachine ingest` first, or pass --index)")
    try:
        raw = index_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CliError(f"could not read index {path}: {exc}") from exc
    try:
        index = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CliError(
            f"index is corrupt (not valid JSON): {path} ({exc})") from exc
    if not isinstance(index, dict) \
            or not isinstance(index.get("repos"), list) \
            or not isinstance(index.get("docs"), list):
        raise CliError(
            f"index is corrupt (missing repos/docs lists): {path}")
    return index


def _validate_at(at):
    if at is None:
        return None
    if not _DATE_RE.match(at):
        raise CliError(f"invalid --at date {at!r}: expected YYYY-MM-DD")
    try:
        datetime.strptime(at, "%Y-%m-%d")
    except ValueError:
        raise CliError(f"invalid --at date {at!r}: not a real calendar date")
    return at


# ---------------------------------------------------------------------------
# Formatting helpers (pure functions, unit-tested directly)
# ---------------------------------------------------------------------------

def _format_score(score):
    if isinstance(score, (int, float)):
        return f"{score:.3f}"
    return str(score) if score is not None else "-"


def format_answer(result, question=None, at=None, repo=None):
    """Render a retrieval.answer() result as cited plain text."""
    results = (result or {}).get("results") or []
    if not (result or {}).get("answered") or not results:
        lines = ["Not covered at that point in time."]
        hints = ["try broader terms"]
        if at:
            hints.append(f"a later --at date (currently {at})")
        if repo:
            hints.append(f"dropping --repo {repo}")
        lines.append("Hint: " + ", ".join(hints) + ".")
        return "\n".join(lines)

    lines = []
    if question:
        scope = []
        if at:
            scope.append(f"at {at}")
        if repo:
            scope.append(f"in {repo}")
        suffix = f" ({', '.join(scope)})" if scope else ""
        lines.append(f"Q: {question}{suffix}")
        lines.append("")
    for position, hit in enumerate(results, start=1):
        doc = hit.get("doc") or {}
        doc_type = doc.get("type") or "doc"
        title = doc.get("title") or doc.get("id") or "(untitled)"
        lines.append(
            f"{position}. {_format_score(hit.get('score'))} "
            f"[{doc_type}] {title}")
        meta = " · ".join(
            str(part) for part in (doc.get("date"), doc.get("repo")) if part)
        if meta:
            lines.append(f"   {meta}")
        excerpt = (hit.get("excerpt") or doc.get("text") or "").strip()
        if excerpt:
            for excerpt_line in excerpt.splitlines():
                lines.append(f"   {excerpt_line}")
        if doc.get("url"):
            lines.append(f"   {doc['url']}")
        lines.append("")
    return "\n".join(lines).rstrip("\n")


def _top_languages(languages, limit=3):
    if not isinstance(languages, dict) or not languages:
        return "-"
    ranked = sorted(
        ((name, size) for name, size in languages.items()
         if isinstance(size, (int, float))),
        key=lambda item: (-item[1], item[0]),
    )
    if not ranked:
        return ", ".join(sorted(languages)[:limit])
    total = sum(size for _, size in ranked)
    parts = []
    for name, size in ranked[:limit]:
        if total > 0:
            parts.append(f"{name} ({round(100 * size / total)}%)")
        else:
            parts.append(str(name))
    return ", ".join(parts)


def format_eras(index, repo=None):
    """Render the repos/eras listing. Raises ValueError for unknown repo."""
    repos = (index or {}).get("repos") or []
    if repo is not None:
        selected = [r for r in repos if r.get("name") == repo]
        if not selected:
            available = ", ".join(
                str(r.get("name")) for r in repos) or "(none)"
            raise ValueError(
                f"unknown repo: {repo} (available: {available})")
        repos = selected
    if not repos:
        return "No repos in index."

    lines = []
    for entry in repos:
        eras = entry.get("eras") or []
        noun = "era" if len(eras) == 1 else "eras"
        lines.append(f"{entry.get('name', '(unnamed)')} — {len(eras)} {noun}")
        for position, era in enumerate(eras):
            era_index = era.get("index", position)
            start = era.get("start") or "?"
            end = era.get("end") or "?"
            commits = era.get("commit_count", "?")
            files = era.get("file_count")
            if files is None:
                files = len(era.get("tree") or [])
            lines.append(
                f"  era {era_index}: {start}..{end} · {commits} commits "
                f"· {files} files · {_top_languages(era.get('languages'))}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------

def _count(value, fallback):
    """Report fields may be counts or collections; normalise to a count."""
    if isinstance(value, bool):
        return fallback
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple, dict)):
        return len(value)
    return fallback


def _report_value(report, *keys):
    for key in keys:
        if key in report:
            return report[key]
    return None


def _cmd_ingest(args):
    ingest = _load_slice_a_module("timemachine.ingest")

    if args.repos is not None:
        repos = [name.strip() for name in args.repos.split(",")
                 if name.strip()]
        if not repos:
            raise CliError("--repos was given but names no repos")
    else:
        repos = list(getattr(ingest, "DEFAULT_REPOS", None)
                     or _FALLBACK_REPOS)

    build_index = getattr(ingest, "build_index", None)
    if build_index is None:
        raise CliError("timemachine.ingest has no build_index()")
    try:
        index, report = build_index(repos, owner=args.owner)
    except CliError:
        raise
    except Exception as exc:  # API/network/expected ingest failures
        raise CliError(f"ingest failed: {exc}") from exc
    report = report or {}

    out_path = Path(args.out)
    try:
        if out_path.parent and str(out_path.parent) not in ("", "."):
            out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(index, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
    except OSError as exc:
        raise CliError(f"could not write index {args.out}: {exc}") from exc

    index_repos = index.get("repos") or [] if isinstance(index, dict) else []
    repo_count = _count(_report_value(report, "repos", "repo_count"),
                        len(index_repos))
    era_count = _count(
        _report_value(report, "eras", "era_count"),
        sum(len(r.get("eras") or []) for r in index_repos))
    doc_count = _count(
        _report_value(report, "docs", "doc_count", "documents"),
        len(index.get("docs") or []) if isinstance(index, dict) else 0)
    dropped = _count(
        _report_value(report, "dropped", "dropped_docs",
                      "documents_dropped", "dropped_documents",
                      "secret_dropped", "skipped"),
        0)
    print(f"Ingested {repo_count} repos, {era_count} eras, "
          f"{doc_count} docs ({dropped} dropped).")
    print(f"Wrote {args.out}")
    return 0


def _cmd_ask(args):
    at = _validate_at(args.at)
    if args.limit < 1:
        raise CliError(f"invalid --limit {args.limit}: must be at least 1")
    index = _load_index(args.index)
    retrieval = _load_slice_a_module("timemachine.retrieval")
    answer = getattr(retrieval, "answer", None)
    if answer is None:
        raise CliError("timemachine.retrieval has no answer()")
    try:
        result = answer(index, args.question, at=at, repo=args.repo,
                        limit=args.limit)
    except CliError:
        raise
    except Exception as exc:
        raise CliError(f"ask failed: {exc}") from exc
    print(format_answer(result, question=args.question, at=at,
                        repo=args.repo))
    if result and result.get("answered") and result.get("results"):
        return 0
    return 2


def _cmd_eras(args):
    index = _load_index(args.index)
    try:
        print(format_eras(index, repo=args.repo))
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    return 0


_HANDLERS = {"ingest": _cmd_ingest, "ask": _cmd_ask, "eras": _cmd_eras}


def main(argv=None):
    """CLI entry point. Returns the process exit code."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _ParserExit as exc:  # --help and friends
        return exc.code
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        parser.print_usage(sys.stderr)
        return 1

    if not getattr(args, "command", None):
        parser.print_help()
        return 1

    try:
        return _HANDLERS[args.command](args)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
