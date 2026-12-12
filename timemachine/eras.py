"""Era bucketing and tree helpers for Codebase Time Machine.

Pure functions, stdlib only. See CONTRACT.md for the binding shapes.
"""

from __future__ import annotations

# Extension -> language label, per the Slice A spec. Unknown or missing
# extensions fall back to "Other".
EXTENSION_LANGUAGES = {
    "py": "Python",
    "js": "JavaScript",
    "jsx": "JavaScript",
    "ts": "TypeScript",
    "tsx": "TypeScript",
    "html": "HTML",
    "css": "CSS",
    "dart": "Dart",
    "go": "Go",
    "md": "Markdown",
    "json": "JSON",
    "yml": "YAML",
    "yaml": "YAML",
    "swift": "Swift",
    "cs": "C#",
    "cpp": "C/C++",
    "c": "C/C++",
    "h": "C/C++",
    "sh": "Shell",
    "toml": "TOML",
    "txt": "Text",
}

OTHER_LANGUAGE = "Other"


def quantile_eras(commits, max_eras=12):
    """Split commits into at most ``max_eras`` contiguous near-equal groups.

    ``commits`` is a list of dicts with at least ``sha`` and ``date`` (ISO
    string), in any order. Commits are sorted by ``(date, sha)`` so the
    result is deterministic, then split into ``min(max_eras, len(commits))``
    groups whose sizes differ by at most one (earlier groups absorb the
    remainder). Empty input returns ``[]``.

    Each era dict has: ``index``, ``start`` (first commit's date), ``end``
    (last commit's date), ``closing_sha`` (last commit in the group),
    ``commit_count`` and ``commit_shas`` (in date order).
    """
    if not commits or max_eras < 1:
        return []
    ordered = sorted(commits, key=lambda c: (c.get("date") or "", c.get("sha") or ""))
    groups = min(max_eras, len(ordered))
    base, remainder = divmod(len(ordered), groups)
    eras = []
    pos = 0
    for index in range(groups):
        size = base + (1 if index < remainder else 0)
        chunk = ordered[pos:pos + size]
        pos += size
        eras.append({
            "index": index,
            "start": chunk[0].get("date"),
            "end": chunk[-1].get("date"),
            "closing_sha": chunk[-1].get("sha"),
            "commit_count": len(chunk),
            "commit_shas": [c.get("sha") for c in chunk],
        })
    return eras


def _language_for_path(path):
    basename = (path or "").rsplit("/", 1)[-1]
    if "." not in basename:
        return OTHER_LANGUAGE
    stem, _, ext = basename.rpartition(".")
    if not stem:  # dotfile such as ".gitignore": no real extension
        return OTHER_LANGUAGE
    return EXTENSION_LANGUAGES.get(ext.lower(), OTHER_LANGUAGE)


def languages_from_tree(tree):
    """Return ``{language: total_bytes}`` for a tree of ``{path, size}``.

    Language is approximated from the file extension (see
    ``EXTENSION_LANGUAGES``); unknown or missing extensions count as
    "Other". Entries marked as directories (``type == "tree"``) are
    skipped. The result is ordered by bytes descending, then name, for
    deterministic output.
    """
    totals = {}
    for entry in tree or []:
        if entry.get("type") == "tree":
            continue
        size = entry.get("size") or 0
        try:
            size = int(size)
        except (TypeError, ValueError):
            size = 0
        language = _language_for_path(entry.get("path") or "")
        totals[language] = totals.get(language, 0) + size
    return dict(sorted(totals.items(), key=lambda kv: (-kv[1], kv[0])))


def diff_trees(prev_tree, curr_tree):
    """Return ``(added_paths, removed_paths)`` between two trees, sorted."""
    prev_paths = {e.get("path") for e in prev_tree or [] if e.get("path")}
    curr_paths = {e.get("path") for e in curr_tree or [] if e.get("path")}
    return sorted(curr_paths - prev_paths), sorted(prev_paths - curr_paths)
