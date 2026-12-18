from __future__ import annotations

import ast
import importlib.util
import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RepositoryCiContractTests(unittest.TestCase):
    def test_marketplace_plugin_and_changelog_versions_match(self):
        metadata = (ROOT / "metadata.yaml").read_text(encoding="utf-8")
        metadata_match = re.search(r"(?m)^version:\s*([^\s#]+)", metadata)
        self.assertIsNotNone(metadata_match, "metadata.yaml must declare a version")

        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        plugin_versions = []
        for node in tree.body:
            if not isinstance(node, ast.ClassDef) or node.name != "ZhutianPlugin":
                continue
            for decorator in node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Name)
                    and decorator.func.id == "register"
                    and len(decorator.args) >= 4
                ):
                    continue
                plugin_versions.append(ast.literal_eval(decorator.args[3]))

        self.assertEqual(len(plugin_versions), 1, "expected one AstrBot plugin registration")
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        changelog_match = re.search(r"(?m)^##\s+([^\s]+)", changelog)
        self.assertIsNotNone(changelog_match, "CHANGELOG.md must start with a version entry")
        self.assertEqual(plugin_versions[0], metadata_match.group(1))
        self.assertEqual(changelog_match.group(1), metadata_match.group(1))

    def test_every_packaged_json_file_is_parseable(self):
        files = sorted((ROOT / "data").rglob("*.json"))
        self.assertTrue(files, "expected packaged game data under data/")
        for path in files:
            with self.subTest(path=path.relative_to(ROOT)):
                json.loads(path.read_text(encoding="utf-8-sig"))

    def test_full_suite_shards_cover_each_test_module_once(self):
        script = ROOT / "tests" / "run_pytest_shard.py"
        spec = importlib.util.spec_from_file_location("ci_pytest_shard", script)
        self.assertIsNotNone(spec)
        self.assertIsNotNone(spec.loader)
        shard_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shard_module)

        shards = shard_module.build_shards(8)
        actual = [path for shard in shards for path, _weight in shard]
        expected = sorted(
            (ROOT / "tests").rglob("test_*.py"), key=lambda item: item.as_posix()
        )
        self.assertEqual(sorted(actual, key=lambda item: item.as_posix()), expected)
        self.assertEqual(len(actual), len(set(actual)))
        self.assertTrue(all(shards), "every matrix job must receive test modules")

    def test_parked_draft_files_are_outside_the_required_test_glob(self):
        parked = sorted((ROOT / "tests").glob("draft_test_*.py"))
        self.assertEqual(
            {path.name for path in parked},
            {
                "draft_test_faction_residual.py",
                "draft_test_gongfa_consumer_parity.py",
                "draft_test_sect_archive_parity.py",
                "draft_test_sect_pet_parity.py",
            },
        )
        active = {path for shard in self._shards() for path, _weight in shard}
        self.assertTrue(all(path not in active for path in parked))

    @staticmethod
    def _shards():
        import importlib.util

        script = ROOT / "tests" / "run_pytest_shard.py"
        spec = importlib.util.spec_from_file_location("ci_shard_plan", script)
        if spec is None or spec.loader is None:
            raise AssertionError("could not load pytest shard planner")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.build_shards(8)


if __name__ == "__main__":
    unittest.main()
