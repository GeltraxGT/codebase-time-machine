"""CLI tests (Slice C). No network: Slice A modules are faked via
sys.modules, and the index is a fixture written to a temp dir.

Exit-code contract under test: 0 answered/success, 2 ask not covered,
1 error — including no arguments (prints help, exits 1) and bad
arguments. ``--help`` exits 0.
"""

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from timemachine import cli  # noqa: E402


def fixture_index():
    return {
        "generated_at": "2026-12-12T00:00:00Z",
        "repos": [
            {
                "name": "ci-healer",
                "url": "https://github.com/GeltraxGT/ci-healer",
                "created_at": "2026-12-10T00:00:00Z",
                "description": "Self-healing CI agent",
                "eras": [
                    {
                        "id": "ci-healer#0", "repo": "ci-healer", "index": 0,
                        "start": "2026-12-10", "end": "2026-12-11",
                        "closing_sha": "abc123", "commit_count": 7,
                        "tree": [{"path": "README.md", "size": 100}],
                        "file_count": 12,
                        "languages": {"Python": 800, "Markdown": 200},
                        "added": ["README.md"], "removed": [],
                    },
                    {
                        "id": "ci-healer#1", "repo": "ci-healer", "index": 1,
                        "start": "2026-12-11", "end": "2026-12-12",
                        "closing_sha": "def456", "commit_count": 5,
                        "tree": [], "file_count": 20,
                        "languages": {"Python": 900, "JavaScript": 100},
                        "added": [], "removed": [],
                    },
                ],
            },
            {
                "name": "paper-to-playable",
                "url": "https://github.com/GeltraxGT/paper-to-playable",
                "created_at": "2026-12-11T00:00:00Z",
                "description": "Papers to demos",
                "eras": [
                    {
                        "id": "paper-to-playable#0",
                        "repo": "paper-to-playable", "index": 0,
                        "start": "2026-12-11", "end": "2026-12-12",
                        "closing_sha": "999aaa", "commit_count": 3,
                        "tree": [], "file_count": 9,
                        "languages": {"JavaScript": 500},
                        "added": [], "removed": [],
                    },
                ],
            },
        ],
        "docs": [
            {
                "id": "ci-healer:commit:abc123", "repo": "ci-healer",
                "type": "commit", "date": "2026-12-11",
                "title": "Diagnose failing workflows from real logs",
                "text": "The healer reads workflow logs and opens fix PRs.",
                "url": "https://github.com/GeltraxGT/ci-healer/commit/abc123",
            },
        ],
    }


ANSWERED = {
    "answered": True,
    "results": [
        {
            "doc": fixture_index()["docs"][0],
            "score": 0.87654,
            "excerpt": "reads workflow logs and opens fix PRs",
        },
    ],
}
NOT_COVERED = {"answered": False, "results": []}


class FakeModules:
    """Inject fake timemachine.ingest / timemachine.retrieval modules."""

    def __init__(self):
        self.saved = {}
        self.ingest_calls = []
        self.answer_calls = []

    def install(self, answer_result=ANSWERED, build_result=None,
                build_error=None):
        for name in ("timemachine.ingest", "timemachine.retrieval"):
            self.saved[name] = sys.modules.get(name)

        retrieval = types.ModuleType("timemachine.retrieval")

        def answer(index, query, at=None, repo=None, limit=5):
            self.answer_calls.append(
                {"index": index, "query": query, "at": at,
                 "repo": repo, "limit": limit})
            return answer_result

        retrieval.answer = answer
        sys.modules["timemachine.retrieval"] = retrieval

        ingest = types.ModuleType("timemachine.ingest")
        ingest.DEFAULT_REPOS = ["ci-healer", "paper-to-playable"]

        def build_index(repos, api_get=None, owner="GeltraxGT"):
            self.ingest_calls.append({"repos": list(repos), "owner": owner})
            if build_error is not None:
                raise build_error
            if build_result is not None:
                return build_result
            return fixture_index(), {"repos": 2, "eras": 3,
                                     "docs": 1, "dropped": 4}

        ingest.build_index = build_index
        sys.modules["timemachine.ingest"] = ingest
        return self

    def restore(self):
        for name, module in self.saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.index_path = Path(self.tmp.name) / "index.json"
        self.index_path.write_text(json.dumps(fixture_index()),
                                   encoding="utf-8")
        self.fakes = FakeModules().install()
        self.addCleanup(self.fakes.restore)

    def run_cli(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = cli.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()


class TestHelpAndUsage(CliTestCase):
    def test_no_args_prints_help_and_exits_1(self):
        code, out, _ = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("usage:", out)
        for word in ("ingest", "ask", "eras"):
            self.assertIn(word, out)

    def test_help_exits_0(self):
        code, out, _ = self.run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("usage:", out)

    def test_subcommand_help_exits_0(self):
        for sub in ("ingest", "ask", "eras"):
            code, out, _ = self.run_cli([sub, "--help"])
            self.assertEqual(code, 0, sub)
            self.assertIn("usage:", out)

    def test_unknown_subcommand_exits_1(self):
        code, _, err = self.run_cli(["frobnicate"])
        self.assertEqual(code, 1)
        self.assertIn("error:", err)


class TestAsk(CliTestCase):
    def test_answered_exits_0_with_citations(self):
        code, out, _ = self.run_cli(
            ["ask", "how does it heal CI?", "--index", str(self.index_path),
             "--at", "2026-12-12", "--repo", "ci-healer", "--limit", "3"])
        self.assertEqual(code, 0)
        self.assertIn("0.877", out)                       # score
        self.assertIn("[commit]", out)                    # type
        self.assertIn("Diagnose failing workflows", out)  # title
        self.assertIn("2026-12-11", out)                  # date
        self.assertIn("ci-healer", out)                   # repo
        self.assertIn("reads workflow logs", out)         # excerpt
        self.assertIn("https://github.com/GeltraxGT/ci-healer/commit/abc123",
                      out)                                # url
        call = self.fakes.answer_calls[0]
        self.assertEqual(call["query"], "how does it heal CI?")
        self.assertEqual(call["at"], "2026-12-12")
        self.assertEqual(call["repo"], "ci-healer")
        self.assertEqual(call["limit"], 3)
        self.assertEqual(call["index"]["repos"][0]["name"], "ci-healer")

    def test_not_covered_exits_2(self):
        self.fakes.restore()
        self.fakes = FakeModules().install(answer_result=NOT_COVERED)
        self.addCleanup(self.fakes.restore)
        code, out, _ = self.run_cli(
            ["ask", "quantum blockchain?", "--index", str(self.index_path),
             "--at", "2026-01-01"])
        self.assertEqual(code, 2)
        self.assertIn("Not covered at that point in time.", out)
        self.assertIn("Hint:", out)

    def test_missing_index_exits_1(self):
        code, _, err = self.run_cli(
            ["ask", "anything?", "--index",
             str(Path(self.tmp.name) / "nope.json")])
        self.assertEqual(code, 1)
        self.assertIn("index not found", err)
        self.assertEqual(self.fakes.answer_calls, [])

    def test_corrupt_index_exits_1(self):
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        code, _, err = self.run_cli(
            ["ask", "anything?", "--index", str(bad)])
        self.assertEqual(code, 1)
        self.assertIn("corrupt", err)

    def test_bad_at_format_exits_1(self):
        for bad_at in ("12/12/2026", "2026-13-01", "2026-02-30", "yesterday"):
            code, _, err = self.run_cli(
                ["ask", "anything?", "--index", str(self.index_path),
                 "--at", bad_at])
            self.assertEqual(code, 1, bad_at)
            self.assertIn("--at", err)
        self.assertEqual(self.fakes.answer_calls, [])

    def test_bad_limit_exits_1(self):
        code, _, err = self.run_cli(
            ["ask", "anything?", "--index", str(self.index_path),
             "--limit", "0"])
        self.assertEqual(code, 1)
        self.assertIn("--limit", err)


class TestEras(CliTestCase):
    def test_lists_all_repos_and_eras(self):
        code, out, _ = self.run_cli(["eras", "--index", str(self.index_path)])
        self.assertEqual(code, 0)
        self.assertIn("ci-healer", out)
        self.assertIn("paper-to-playable", out)
        self.assertIn("era 0: 2026-12-10..2026-12-11", out)
        self.assertIn("7 commits", out)
        self.assertIn("12 files", out)
        self.assertIn("Python (80%)", out)
        self.assertIn("Markdown (20%)", out)
        self.assertIn("era 1: 2026-12-11..2026-12-12", out)

    def test_repo_filter(self):
        code, out, _ = self.run_cli(
            ["eras", "--index", str(self.index_path),
             "--repo", "paper-to-playable"])
        self.assertEqual(code, 0)
        self.assertIn("paper-to-playable", out)
        self.assertNotIn("ci-healer —", out)

    def test_unknown_repo_exits_1_listing_available(self):
        code, _, err = self.run_cli(
            ["eras", "--index", str(self.index_path), "--repo", "nope"])
        self.assertEqual(code, 1)
        self.assertIn("unknown repo: nope", err)
        self.assertIn("ci-healer", err)
        self.assertIn("paper-to-playable", err)

    def test_missing_index_exits_1(self):
        code, _, err = self.run_cli(
            ["eras", "--index", str(Path(self.tmp.name) / "nope.json")])
        self.assertEqual(code, 1)
        self.assertIn("index not found", err)


class TestIngest(CliTestCase):
    def test_ingest_writes_index_and_prints_summary(self):
        out_path = Path(self.tmp.name) / "nested" / "deep" / "index.json"
        code, out, _ = self.run_cli(
            ["ingest", "--repos", "ci-healer, paper-to-playable",
             "--out", str(out_path), "--owner", "GeltraxGT"])
        self.assertEqual(code, 0)
        self.assertTrue(out_path.is_file())
        written = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(written["repos"][0]["name"], "ci-healer")
        self.assertIn("2 repos", out)
        self.assertIn("3 eras", out)
        self.assertIn("1 docs", out)
        self.assertIn("4 dropped", out)
        self.assertIn(str(out_path), out)
        self.assertEqual(self.fakes.ingest_calls,
                         [{"repos": ["ci-healer", "paper-to-playable"],
                           "owner": "GeltraxGT"}])

    def test_ingest_defaults_to_default_repos(self):
        out_path = Path(self.tmp.name) / "index.json"
        code, _, _ = self.run_cli(["ingest", "--out", str(out_path)])
        self.assertEqual(code, 0)
        self.assertEqual(self.fakes.ingest_calls[0]["repos"],
                         ["ci-healer", "paper-to-playable"])
        self.assertEqual(self.fakes.ingest_calls[0]["owner"], "GeltraxGT")

    def test_ingest_error_exits_1_without_traceback(self):
        self.fakes.restore()
        self.fakes = FakeModules().install(
            build_error=RuntimeError("GitHub API said no"))
        self.addCleanup(self.fakes.restore)
        code, _, err = self.run_cli(
            ["ingest", "--out", str(Path(self.tmp.name) / "index.json")])
        self.assertEqual(code, 1)
        self.assertIn("GitHub API said no", err)
        self.assertNotIn("Traceback", err)


class TestFormattingHelpers(unittest.TestCase):
    def test_format_answer_not_covered(self):
        text = cli.format_answer(NOT_COVERED, at="2026-01-01",
                                 repo="ci-healer")
        self.assertIn("Not covered at that point in time.", text)
        self.assertIn("2026-01-01", text)
        self.assertIn("ci-healer", text)

    def test_format_answer_answered_but_empty_is_not_covered(self):
        text = cli.format_answer({"answered": True, "results": []})
        self.assertIn("Not covered at that point in time.", text)

    def test_format_eras_unknown_repo_raises(self):
        with self.assertRaises(ValueError) as ctx:
            cli.format_eras(fixture_index(), repo="nope")
        self.assertIn("ci-healer", str(ctx.exception))

    def test_format_eras_empty_index(self):
        self.assertEqual(cli.format_eras({"repos": [], "docs": []}),
                         "No repos in index.")


class TestEntryPoints(unittest.TestCase):
    def test_bin_timemachine_exists_and_is_executable(self):
        script = REPO_ROOT / "bin" / "timemachine"
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        self.assertTrue(script.stat().st_mode & stat.S_IXUSR)

    def test_module_entry_point_help(self):
        proc = subprocess.run(
            [sys.executable, "-m", "timemachine", "--help"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("usage:", proc.stdout)

    def test_bin_script_help(self):
        proc = subprocess.run(
            [str(REPO_ROOT / "bin" / "timemachine"), "--help"],
            cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("usage:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
