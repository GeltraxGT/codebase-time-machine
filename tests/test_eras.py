import unittest

from timemachine.eras import diff_trees, languages_from_tree, quantile_eras


def commits(n):
    return [
        {"sha": f"sha{i:03d}", "date": f"2026-01-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z"}
        for i in range(n)
    ]


class QuantileErasTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(quantile_eras([]), [])

    def test_single_commit(self):
        eras = quantile_eras([{"sha": "abc", "date": "2026-01-01T00:00:00Z"}])
        self.assertEqual(len(eras), 1)
        self.assertEqual(eras[0]["index"], 0)
        self.assertEqual(eras[0]["start"], "2026-01-01T00:00:00Z")
        self.assertEqual(eras[0]["end"], "2026-01-01T00:00:00Z")
        self.assertEqual(eras[0]["closing_sha"], "abc")
        self.assertEqual(eras[0]["commit_count"], 1)
        self.assertEqual(eras[0]["commit_shas"], ["abc"])

    def test_fewer_commits_than_max_eras(self):
        eras = quantile_eras(commits(5))
        self.assertEqual(len(eras), 5)
        self.assertTrue(all(e["commit_count"] == 1 for e in eras))

    def test_caps_at_twelve_and_near_equal(self):
        eras = quantile_eras(commits(100))
        self.assertEqual(len(eras), 12)
        counts = [e["commit_count"] for e in eras]
        self.assertEqual(sum(counts), 100)
        self.assertLessEqual(max(counts) - min(counts), 1)

    def test_sorts_by_date_regardless_of_input_order(self):
        ordered = commits(24)
        shuffled = list(reversed(ordered))
        eras = quantile_eras(shuffled)
        all_shas = [sha for era in eras for sha in era["commit_shas"]]
        self.assertEqual(all_shas, [c["sha"] for c in ordered])
        for era in eras:
            self.assertLessEqual(era["start"], era["end"])
            self.assertEqual(era["closing_sha"], era["commit_shas"][-1])
        self.assertEqual([e["index"] for e in eras], list(range(12)))

    def test_custom_max_eras(self):
        eras = quantile_eras(commits(10), max_eras=3)
        self.assertEqual([e["commit_count"] for e in eras], [4, 3, 3])


class LanguagesTest(unittest.TestCase):
    def test_extension_map_and_other(self):
        tree = [
            {"path": "main.py", "size": 100},
            {"path": "src/app.tsx", "size": 50},
            {"path": "src/util.ts", "size": 50},
            {"path": "web/index.html", "size": 30},
            {"path": "web/style.css", "size": 20},
            {"path": "README.md", "size": 10},
            {"path": "data.json", "size": 5},
            {"path": "ci.yml", "size": 5},
            {"path": "ci.yaml", "size": 5},
            {"path": "Makefile", "size": 7},
            {"path": "logo.png", "size": 1000},
            {"path": ".gitignore", "size": 3},
            {"path": "lib.dart", "size": 11},
            {"path": "main.go", "size": 12},
            {"path": "App.swift", "size": 13},
            {"path": "Program.cs", "size": 14},
            {"path": "a.cpp", "size": 15},
            {"path": "b.h", "size": 16},
            {"path": "run.sh", "size": 17},
            {"path": "pyproject.toml", "size": 18},
            {"path": "notes.txt", "size": 19},
            {"path": "x.js", "size": 21},
            {"path": "y.jsx", "size": 22},
        ]
        langs = languages_from_tree(tree)
        self.assertEqual(langs["Python"], 100)
        self.assertEqual(langs["TypeScript"], 100)
        self.assertEqual(langs["HTML"], 30)
        self.assertEqual(langs["CSS"], 20)
        self.assertEqual(langs["Markdown"], 10)
        self.assertEqual(langs["JSON"], 5)
        self.assertEqual(langs["YAML"], 10)
        self.assertEqual(langs["Other"], 7 + 1000 + 3)
        self.assertEqual(langs["Dart"], 11)
        self.assertEqual(langs["Go"], 12)
        self.assertEqual(langs["Swift"], 13)
        self.assertEqual(langs["C#"], 14)
        self.assertEqual(langs["C/C++"], 31)
        self.assertEqual(langs["Shell"], 17)
        self.assertEqual(langs["TOML"], 18)
        self.assertEqual(langs["Text"], 19)
        self.assertEqual(langs["JavaScript"], 43)

    def test_empty_and_directory_entries(self):
        self.assertEqual(languages_from_tree([]), {})
        self.assertEqual(
            languages_from_tree([{"path": "src", "size": 0, "type": "tree"}]), {}
        )


class DiffTreesTest(unittest.TestCase):
    def test_added_removed_sorted(self):
        prev = [{"path": "b.py"}, {"path": "a.py"}, {"path": "gone.py"}]
        curr = [{"path": "a.py"}, {"path": "c.py"}, {"path": "b.py"}]
        added, removed = diff_trees(prev, curr)
        self.assertEqual(added, ["c.py"])
        self.assertEqual(removed, ["gone.py"])

    def test_empty_prev(self):
        added, removed = diff_trees([], [{"path": "x.py"}])
        self.assertEqual(added, ["x.py"])
        self.assertEqual(removed, [])


if __name__ == "__main__":
    unittest.main()
