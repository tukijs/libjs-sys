import unittest

import cache_keys


class CacheKeysTests(unittest.TestCase):
    def config(self):
        return {
            "target": "x86_64-unknown-linux-gnu",
            "ladybird": "old",
            "rust": "1.98.0",
            "sources": [["CMakeLists.txt", "old"]],
            "compiler": "clang 22",
            "icu_sha256": "icu",
            "icu_recipe": "build-script",
            "native_recipe": "supervisor",
            "macos_sdk": None,
        }

    def keys(self, config, workspace="/workspace", runner="ubuntu-24.04",
             native="native", smoke="smoke"):
        return cache_keys.keys(config, workspace, runner, native, smoke)

    def test_engine_snapshot_does_not_invalidate_icu(self):
        previous = self.config() | {"engine": "old"}
        updated = self.config() | {"engine": "new"}

        self.assertEqual(self.keys(previous)["icu"], self.keys(updated)["icu"])
        self.assertNotEqual(self.keys(previous)["native"], self.keys(updated)["native"])

    def test_upstream_revision_does_not_invalidate_icu(self):
        config = self.config()
        first = self.keys(config)
        config["ladybird"] = "new"
        second = self.keys(config)
        self.assertEqual(first["icu"], second["icu"])
        self.assertEqual(first["downloads"], second["downloads"])
        self.assertNotEqual(first["native"], second["native"])
        self.assertNotEqual(first["smoke"], second["smoke"])

    def test_toolchain_and_workspace_invalidate_compiled_outputs(self):
        config = self.config()
        first = self.keys(config)
        for second in (
            self.keys(config, workspace="/other"),
            self.keys(config, runner="another-runner"),
            self.keys(config | {"compiler": "clang 23"}),
            self.keys(config | {"macos_sdk": ["27", "/sdk"]}),
        ):
            for key in ("icu", "native", "smoke"):
                self.assertNotEqual(first[key], second[key])

    def test_smoke_changes_do_not_invalidate_native(self):
        config = self.config()
        first = self.keys(config)
        second = self.keys(config, smoke="updated")
        self.assertEqual(first["icu"], second["icu"])
        self.assertEqual(first["native"], second["native"])
        self.assertNotEqual(first["smoke"], second["smoke"])

    def test_native_changes_do_not_invalidate_icu(self):
        config = self.config()
        first = self.keys(config)
        second = self.keys(config | {"sources": [["CMakeLists.txt", "new"]]},
                           native="updated")
        self.assertEqual(first["icu"], second["icu"])
        self.assertNotEqual(first["native"], second["native"])
