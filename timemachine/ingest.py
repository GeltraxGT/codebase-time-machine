"""GitHub ingest for Codebase Time Machine (GeltraxGT only).

Builds the contract ``data/index.json`` shape from the GitHub API.
Credential-named files are never ingested (excluded from era trees and
key-file docs, counted in the report) and every document passes a
secret-pattern scan before it can enter the index.
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from .eras import diff_trees, languages_from_tree, quantile_eras

DEFAULT_REPOS = ["ci-healer", "paper-to-playable", "agent-swarm-theatre", "uniminute_New"]
DEFAULT_OWNER = "GeltraxGT"

COMMIT_CAP = 500
PR_CAP = 500
ISSUE_CAP = 500
MAX_KEY_FILES_PER_ERA = 6
COMMIT_TEXT_CAP = 2000
BODY_TEXT_CAP = 3000
FILE_TEXT_CAP = 6000


# --------------------------------------------------------------------------
# Secret safety
# --------------------------------------------------------------------------

def is_credential_path(path):
    """True for credential-named paths, which are never ingested.

    Matches (case-insensitive): ``.env*`` basenames, any path containing
    ``credential`` or ``secret``, ``*.pem``, ``*.key``, ``id_rsa*``
    basenames, and service-account JSON files.
    """
    if not path:
        return False
    lowered = str(path).lower()
    basename = lowered.rsplit("/", 1)[-1]
    if basename.startswith(".env"):
        return True
    if "credential" in lowered or "secret" in lowered:
        return True
    if basename.endswith((".pem", ".key")):
        return True
    if basename.startswith("id_rsa"):
        return True
    if basename.endswith(".json") and (
        "service-account" in basename
        or "service_account" in basename
        or "serviceaccount" in basename
    ):
        return True
    return False


_SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PGP |DSA )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                       # AWS access key id
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),             # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),           # GitHub fine-grained PAT
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),           # Slack tokens
    re.compile(r"(?i)\bauthorization\s*[:=]\s*bearer\s+[A-Za-z0-9._\-]{16,}"),
]

_GENERIC_ASSIGNMENT = re.compile(
    r"(?i)\b(?:password|passwd|api[_-]?key|secret|access[_-]?token|auth[_-]?token|token)"
    r"\s*[:=]\s*(['\"])((?:(?!\1).){8,})\1"
)

_PLACEHOLDER_HINTS = (
    "example", "placeholder", "your-", "your_", "<", ">", "xxxx",
    "changeme", "change-me", "redacted", "dummy", "sample",
)


def secret_scan(text):
    """True if ``text`` contains a secret-like pattern.

    Flags private-key headers, AWS/GitHub/Slack token shapes, bearer
    headers, and quoted ``password=``/``api_key=``-style assignments with
    a value of 8+ chars. Plain prose or code that merely mentions
    passwords/tokens without assigning a literal value is not flagged,
    and obvious placeholder values (``your-api-key``, ``<...>``,
    ``example``...) are ignored.
    """
    if not text:
        return False
    for pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            return True
    for match in _GENERIC_ASSIGNMENT.finditer(text):
        value = match.group(2).lower()
        if any(hint in value for hint in _PLACEHOLDER_HINTS):
            continue
        return True
    return False


# --------------------------------------------------------------------------
# GitHub API access
# --------------------------------------------------------------------------

def _default_api_get(path):
    """GET https://api.github.com<path> as parsed JSON (stdlib urllib)."""
    request = urllib.request.Request(
        "https://api.github.com" + path,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "codebase-time-machine",
            **(
                {"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]}
                if os.environ.get("GITHUB_TOKEN") else {}
            ),
        },
    )
    with urllib.request.urlopen(request) as response:
        return json.loads(response.read().decode("utf-8"))


def _paginate(api_get, base_path, cap):
    """Collect list pages (per_page=100) until a short page or ``cap``."""
    items = []
    page = 1
    while len(items) < cap:
        separator = "&" if "?" in base_path else "?"
        batch = api_get(f"{base_path}{separator}per_page=100&page={page}")
        if not isinstance(batch, list) or not batch:
            break
        items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return items[:cap]


def _truncate(text, cap):
    return (text or "")[:cap]


def _first_line(text):
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


# --------------------------------------------------------------------------
# Index building
# --------------------------------------------------------------------------

def build_index(repos, api_get=None, owner=DEFAULT_OWNER):
    """Build ``(index, report)`` for ``repos`` under ``owner``.

    ``api_get(path)`` returns parsed JSON for a GitHub API path such as
    ``/repos/{owner}/{repo}/commits``; the default uses urllib against
    api.github.com with ``GITHUB_TOKEN`` from the environment if set.

    Per repo: metadata, commits (paginated, capped at 500), PRs and
    issues (state=all, PRs excluded from issues), quantile eras, and per
    era the closing commit's recursive tree (credential paths excluded),
    languages, added/removed vs the previous era, and key-file docs
    (top-level README*/*.md, max 6 per era). Every doc is secret-scanned;
    drops are counted in the report:
    ``{repos, docs, dropped_secret, dropped_credential_files, eras}``
    where ``dropped_credential_files`` counts credential paths excluded
    from era trees (per era occurrence).
    """
    if api_get is None:
        api_get = _default_api_get

    report = {
        "repos": 0,
        "docs": 0,
        "dropped_secret": 0,
        "dropped_credential_files": 0,
        "deduped_file_docs": 0,
        "eras": 0,
    }
    index_repos = []
    docs = []
    seen_file_docs = set()

    def add_doc(doc):
        if secret_scan((doc.get("title") or "") + "\n" + (doc.get("text") or "")):
            report["dropped_secret"] += 1
            return
        if doc.get("type") == "file":
            # Identical key-file content across eras is one document, dated
            # at the first era it appeared (eras are processed in order).
            # This keeps date<=at semantics and stops unchanged READMEs
            # from dominating every answer.
            key = (doc.get("repo"), doc.get("title"), hash(doc.get("text") or ""))
            if key in seen_file_docs:
                report["deduped_file_docs"] += 1
                return
            seen_file_docs.add(key)
        docs.append(doc)

    for repo in repos:
        base = f"/repos/{owner}/{repo}"
        meta = api_get(base) or {}
        repo_url = meta.get("html_url") or f"https://github.com/{owner}/{repo}"

        raw_commits = _paginate(api_get, f"{base}/commits", COMMIT_CAP)
        commits = []
        for raw in raw_commits:
            commit = raw.get("commit") or {}
            author = commit.get("author") or {}
            committer = commit.get("committer") or {}
            message = commit.get("message") or ""
            sha = raw.get("sha") or ""
            date = author.get("date") or committer.get("date") or ""
            commits.append({"sha": sha, "date": date, "message": message})
            add_doc({
                "id": f"{repo}:commit:{sha}",
                "repo": repo,
                "type": "commit",
                "date": date,
                "title": _truncate(_first_line(message), 200),
                "text": _truncate(message, COMMIT_TEXT_CAP),
                "url": raw.get("html_url") or f"{repo_url}/commit/{sha}",
            })

        for raw in _paginate(api_get, f"{base}/pulls?state=all", PR_CAP):
            number = raw.get("number")
            add_doc({
                "id": f"{repo}:pr:{number}",
                "repo": repo,
                "type": "pr",
                "date": raw.get("created_at") or "",
                "title": _truncate(raw.get("title") or "", 200),
                "text": _truncate(raw.get("body") or "", BODY_TEXT_CAP),
                "url": raw.get("html_url") or f"{repo_url}/pull/{number}",
            })

        for raw in _paginate(api_get, f"{base}/issues?state=all", ISSUE_CAP):
            if "pull_request" in raw:  # issues endpoint also returns PRs
                continue
            number = raw.get("number")
            add_doc({
                "id": f"{repo}:issue:{number}",
                "repo": repo,
                "type": "issue",
                "date": raw.get("created_at") or "",
                "title": _truncate(raw.get("title") or "", 200),
                "text": _truncate(raw.get("body") or "", BODY_TEXT_CAP),
                "url": raw.get("html_url") or f"{repo_url}/issues/{number}",
            })

        eras = []
        prev_tree = []
        for era in quantile_eras(commits):
            closing_sha = era["closing_sha"]
            tree = []
            try:
                payload = api_get(f"{base}/git/trees/{closing_sha}?recursive=1")
            except Exception:
                payload = None
            if isinstance(payload, dict):
                for entry in payload.get("tree") or []:
                    if entry.get("type") not in (None, "blob"):
                        continue
                    path = entry.get("path") or ""
                    if not path:
                        continue
                    if is_credential_path(path):
                        report["dropped_credential_files"] += 1
                        continue
                    tree.append({"path": path, "size": entry.get("size") or 0})
            tree.sort(key=lambda e: e["path"])
            added, removed = diff_trees(prev_tree, tree)
            prev_tree = tree

            eras.append({
                "id": f"{repo}#{era['index']}",
                "repo": repo,
                "index": era["index"],
                "start": era["start"],
                "end": era["end"],
                "closing_sha": closing_sha,
                "commit_count": era["commit_count"],
                "tree": tree,
                "file_count": len(tree),
                "languages": languages_from_tree(tree),
                "added": added,
                "removed": removed,
            })

            key_files = sorted(
                (
                    e["path"] for e in tree
                    if "/" not in e["path"]
                    and (e["path"].lower().startswith("readme")
                         or e["path"].lower().endswith(".md"))
                ),
                key=lambda p: (not p.lower().startswith("readme"), p.lower()),
            )[:MAX_KEY_FILES_PER_ERA]
            for path in key_files:
                if is_credential_path(path):  # already filtered; belt and braces
                    continue
                try:
                    payload = api_get(
                        f"{base}/contents/{urllib.parse.quote(path, safe='')}"
                        f"?ref={closing_sha}"
                    )
                except Exception:
                    continue
                if not isinstance(payload, dict) or not payload.get("content"):
                    continue
                try:
                    content = base64.b64decode(payload["content"]).decode(
                        "utf-8", errors="replace"
                    )
                except (ValueError, TypeError):
                    continue
                add_doc({
                    "id": f"{repo}#{era['index']}:{path}",
                    "repo": repo,
                    "type": "file",
                    "date": era["end"],
                    "title": path,
                    "text": _truncate(content, FILE_TEXT_CAP),
                    "url": f"{repo_url}/blob/{closing_sha}/{path}",
                })

        report["repos"] += 1
        report["eras"] += len(eras)
        index_repos.append({
            "name": meta.get("name") or repo,
            "url": repo_url,
            "created_at": meta.get("created_at") or "",
            "description": meta.get("description") or "",
            "eras": eras,
        })

    docs.sort(key=lambda d: (d.get("date") or "", d.get("repo") or "", d.get("id") or ""))
    report["docs"] = len(docs)
    index = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "repos": index_repos,
        "docs": docs,
    }
    return index, report
