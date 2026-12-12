import base64
import unittest

from timemachine.ingest import (
    DEFAULT_REPOS,
    _paginate,
    build_index,
    is_credential_path,
    secret_scan,
)

# Secret-shaped strings are assembled at runtime so no literal credential
# pattern ever sits in the repo source.
FAKE_GH_TOKEN = "ghp_" + "A" * 36
FAKE_AWS_KEY = "AKIA" + "1234567890ABCDEF"
FAKE_PRIVATE_KEY = "-----BEGIN " + "PRIVATE KEY-----"
FAKE_PASSWORD_LINE = 'password = "' + "hunter2hunter2" + '"'
FAKE_API_KEY_LINE = "api_key: '" + "sk-live-1234567890" + "'"


class CredentialPathTest(unittest.TestCase):
    def test_credential_paths(self):
        for path in [
            ".env", ".env.local", "config/.env.production",
            "credentials.json", "aws-credentials", "my-secret-notes.md",
            "secrets.yaml", "certs/server.pem", "keys/id.key",
            "id_rsa", "id_rsa.pub", ".ssh/id_rsa_backup",
            "service-account.json", "config/service_account_key.json",
            "SERVICE-ACCOUNT.JSON",
        ]:
            self.assertTrue(is_credential_path(path), path)

    def test_normal_paths(self):
        for path in [
            "README.md", "src/main.py", "docs/environment.md",
            "keyboard.ts", "monkey.py", "account.json", "settings.toml",
        ]:
            self.assertFalse(is_credential_path(path), path)


class SecretScanTest(unittest.TestCase):
    def test_flags_secret_shapes(self):
        for text in [
            FAKE_PRIVATE_KEY + "\nMIIB...",
            f"aws key {FAKE_AWS_KEY} here",
            f"token {FAKE_GH_TOKEN}",
            "github_pat_" + "B" * 30,
            FAKE_PASSWORD_LINE,
            FAKE_API_KEY_LINE,
            "Authorization: Bearer " + "c" * 24,
        ]:
            self.assertTrue(secret_scan(text), text[:40])

    def test_ignores_prose_and_placeholders(self):
        for text in [
            "The password reset flow emails the user a link.",
            "Tokens are refreshed hourly; secret rotation is documented.",
            "Set GITHUB_TOKEN in your environment before running ingest.",
            'api_key = "your-api-key-here"',
            'password = "<your-password>"',
            "token = get_token_from_vault()",
            "password strength meter added to signup form",
            "",
            None,
        ]:
            self.assertFalse(secret_scan(text), repr(text))


def commit(sha, date, message):
    return {
        "sha": sha,
        "html_url": f"https://github.com/GeltraxGT/demo/commit/{sha}",
        "commit": {"message": message, "author": {"date": date, "name": "GeltraxGT"}},
    }


TREES = {
    "sha1": [
        {"path": "README.md", "type": "blob", "size": 100},
        {"path": "main.py", "type": "blob", "size": 200},
        {"path": ".env", "type": "blob", "size": 50},
        {"path": "secret-notes.md", "type": "blob", "size": 60},
    ],
    "sha2": [
        {"path": "README.md", "type": "blob", "size": 120},
        {"path": "main.py", "type": "blob", "size": 220},
        {"path": "NOTES.md", "type": "blob", "size": 80},
        {"path": "docs/guide.md", "type": "blob", "size": 90},
    ],
}


def fake_api_get(path):
    if path == "/repos/GeltraxGT/demo":
        return {
            "name": "demo",
            "html_url": "https://github.com/GeltraxGT/demo",
            "created_at": "2026-01-01T00:00:00Z",
            "description": "Demo repo",
        }
    if path.startswith("/repos/GeltraxGT/demo/commits"):
        return [
            commit("sha2", "2026-01-03T10:00:00Z", "Add notes and guide"),
            commit("sha1", "2026-01-02T10:00:00Z", "Initial commit\n\nWith a body."),
            commit("sha3", "2026-01-04T10:00:00Z", f"Oops {FAKE_GH_TOKEN}"),
        ]
    if path.startswith("/repos/GeltraxGT/demo/pulls"):
        return [{
            "number": 1, "title": "Add scrubber", "body": "Scrubber PR body.",
            "state": "closed", "created_at": "2026-01-03T12:00:00Z",
            "merged_at": "2026-01-03T13:00:00Z",
            "html_url": "https://github.com/GeltraxGT/demo/pull/1",
        }, {
            "number": 2, "title": "Leaky PR", "body": FAKE_PASSWORD_LINE,
            "state": "open", "created_at": "2026-01-04T12:00:00Z",
            "merged_at": None,
            "html_url": "https://github.com/GeltraxGT/demo/pull/2",
        }]
    if path.startswith("/repos/GeltraxGT/demo/issues"):
        return [{
            "number": 3, "title": "Bug report", "body": "It broke.",
            "state": "open", "created_at": "2026-01-04T09:00:00Z",
            "html_url": "https://github.com/GeltraxGT/demo/issues/3",
        }, {
            "number": 1, "title": "Add scrubber", "body": "PR in issues list",
            "state": "closed", "created_at": "2026-01-03T12:00:00Z",
            "html_url": "https://github.com/GeltraxGT/demo/pull/1",
            "pull_request": {"url": "https://api.github.com/x"},
        }]
    if "/git/trees/" in path:
        sha = path.split("/git/trees/")[1].split("?")[0]
        if sha in TREES:
            return {"tree": TREES[sha], "truncated": False}
        raise RuntimeError("tree missing")
    if "/contents/" in path:
        name = path.split("/contents/")[1].split("?")[0]
        content = f"# {name}\nKey file contents about the scrubber."
        return {
            "content": base64.b64encode(content.encode()).decode(),
            "encoding": "base64",
        }
    raise AssertionError(f"unexpected path {path}")


class BuildIndexTest(unittest.TestCase):
    def setUp(self):
        self.index, self.report = build_index(["demo"], api_get=fake_api_get)

    def test_default_repos(self):
        self.assertEqual(
            DEFAULT_REPOS,
            ["ci-healer", "paper-to-playable", "agent-swarm-theatre", "uniminute_New"],
        )

    def test_index_shape(self):
        self.assertEqual(set(self.index), {"generated_at", "repos", "docs"})
        repo = self.index["repos"][0]
        self.assertEqual(repo["name"], "demo")
        self.assertEqual(repo["url"], "https://github.com/GeltraxGT/demo")
        self.assertEqual(repo["created_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(repo["description"], "Demo repo")
        for doc in self.index["docs"]:
            self.assertEqual(
                set(doc), {"id", "repo", "type", "date", "title", "text", "url"}
            )
            self.assertIn(doc["type"], {"commit", "pr", "issue", "file"})

    def test_eras_and_trees(self):
        eras = self.index["repos"][0]["eras"]
        self.assertEqual(len(eras), 3)  # 3 commits -> 3 eras
        first, second, third = eras
        self.assertEqual(first["id"], "demo#0")
        self.assertEqual(first["repo"], "demo")
        self.assertEqual(first["closing_sha"], "sha1")
        self.assertEqual(first["commit_count"], 1)
        # Credential paths excluded from the shipped tree.
        self.assertEqual(
            [e["path"] for e in first["tree"]], ["README.md", "main.py"]
        )
        self.assertEqual(first["file_count"], 2)
        self.assertEqual(first["languages"], {"Python": 200, "Markdown": 100})
        self.assertEqual(first["added"], ["README.md", "main.py"])
        self.assertEqual(first["removed"], [])
        self.assertEqual(second["added"], ["NOTES.md", "docs/guide.md"])
        self.assertEqual(second["removed"], [])
        # Missing tree handled gracefully.
        self.assertEqual(third["tree"], [])
        self.assertEqual(third["removed"], ["NOTES.md", "README.md", "docs/guide.md", "main.py"])

    def test_docs_and_secret_drops(self):
        ids = [d["id"] for d in self.index["docs"]]
        self.assertIn("demo:commit:sha1", ids)
        self.assertIn("demo:commit:sha2", ids)
        self.assertNotIn("demo:commit:sha3", ids)   # secret in message
        self.assertIn("demo:pr:1", ids)
        self.assertNotIn("demo:pr:2", ids)           # password assignment
        self.assertIn("demo:issue:3", ids)
        self.assertNotIn("demo:issue:1", ids)        # PR excluded from issues
        # Key files: top-level README/*.md only, dated at era end.
        # Identical content across eras dedupes to the first era.
        self.assertIn("demo#0:README.md", ids)
        self.assertNotIn("demo#1:README.md", ids)
        self.assertIn("demo#1:NOTES.md", ids)
        self.assertNotIn("demo#1:docs/guide.md", ids)
        file_doc = next(d for d in self.index["docs"] if d["id"] == "demo#0:README.md")
        self.assertEqual(file_doc["type"], "file")
        self.assertEqual(file_doc["date"], "2026-01-02T10:00:00Z")
        self.assertIn("scrubber", file_doc["text"])
        commit_doc = next(d for d in self.index["docs"] if d["id"] == "demo:commit:sha1")
        self.assertEqual(commit_doc["title"], "Initial commit")

    def test_report(self):
        self.assertEqual(self.report["repos"], 1)
        self.assertEqual(self.report["eras"], 3)
        self.assertEqual(self.report["dropped_secret"], 2)
        self.assertEqual(self.report["dropped_credential_files"], 2)  # .env + secret-notes.md
        self.assertEqual(self.report["deduped_file_docs"], 1)  # unchanged README in era 1
        self.assertEqual(self.report["docs"], len(self.index["docs"]))


class PaginateTest(unittest.TestCase):
    def test_pagination_and_cap(self):
        pages = {1: list(range(100)), 2: list(range(100, 130))}

        def api_get(path):
            page = int(path.rsplit("page=", 1)[1])
            return pages.get(page, [])

        self.assertEqual(len(_paginate(api_get, "/x", cap=500)), 130)
        self.assertEqual(len(_paginate(api_get, "/x?state=all", cap=50)), 50)


if __name__ == "__main__":
    unittest.main()
