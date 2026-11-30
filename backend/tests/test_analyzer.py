"""analyzer 的最小测试：不联网、不依赖第三方库。"""

import io
import os
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import analyzer


def make_zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buffer.getvalue()


class AnalyzeTests(unittest.TestCase):
    def test_python_and_js_edges(self):
        data = make_zip({
            "repo-main/README.md": "# 文档\n",
            "repo-main/app/main.py": "from app import service\nimport lib.util\n",
            "repo-main/app/service.py": "import app.models\n",
            "repo-main/app/models.py": "VALUE = 1\n",
            "repo-main/lib/util.py": "def helper():\n    return 1\n",
            "repo-main/web/index.js": "import './util.js'\nimport 'lodash'\n",
            "repo-main/web/util.js": "export const x = 1\n",
            "repo-main/node_modules/pkg/index.js": "throw new Error()\n",
        })
        result = analyzer.analyze(data, "repo.zip")

        self.assertEqual(result["meta"]["name"], "repo")
        node_ids = {node["id"] for node in result["nodes"]}
        self.assertEqual(node_ids, {"app", "lib", "web"})
        self.assertEqual(result["meta"]["parsed"], 6)

        edges = {(edge["from"], edge["to"]) for edge in result["edges"]}
        self.assertIn(("app", "lib"), edges)
        externals = [item["name"] for item in result["meta"]["externals"]]
        self.assertIn("lodash", externals)

    def test_cycle_is_reported(self):
        data = make_zip({
            "pkg/a/x.py": "import pkg.b.y\n",
            "pkg/b/y.py": "import pkg.a.x\n",
        })
        result = analyzer.analyze(data, "pkg.zip")
        ids = {node["id"] for node in result["nodes"]}
        self.assertEqual(ids, {"pkg/a", "pkg/b"})
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["type"], "cycle")
        self.assertEqual(sorted(result["findings"][0]["nodes"]), ["pkg/a", "pkg/b"])

    def test_zip_slip_is_ignored(self):
        data = make_zip({
            "../../etc/passwd.py": "import os\n",
            "ok/main.py": "print(1)\n",
        })
        result = analyzer.analyze(data, "x.zip")
        paths = [node["example"] for node in result["nodes"]]
        self.assertTrue(paths)
        self.assertTrue(all(".." not in path for path in paths))

    def test_bad_input(self):
        with self.assertRaises(analyzer.AnalyzeError):
            analyzer.analyze(b"not a zip", "x.zip")
        with self.assertRaises(analyzer.AnalyzeError):
            analyzer.analyze(make_zip({"a.png": "x"}), "x.zip")

    def test_module_folding_keeps_graph_small(self):
        files = {}
        for i in range(40):
            files[f"svc/part{i % 12}/f{i}.py"] = f"import svc.part{(i + 1) % 12}.f{i + 1}\n"
        result = analyzer.analyze(make_zip(files), "big.zip")
        self.assertLessEqual(len(result["nodes"]), analyzer.MAX_NODES + analyzer.MAX_GROUPS)
        self.assertTrue(result["meta"]["folded"] > 0)


if __name__ == "__main__":
    unittest.main()
