import unittest
from unittest.mock import patch

import crates


class CratePackagingTests(unittest.TestCase):
    def test_publication_order_places_dependencies_first(self):
        order = crates.publication_order()
        self.assertEqual(order[-1], "libjs-sys")
        self.assertLess(order.index("libjs-sys-build-support"), order.index("libjs-sys-ak"))
        self.assertLess(order.index("libjs-sys-ak"), order.index("libjs-sys-engine"))
        self.assertLess(order.index("libjs-sys-engine"), order.index("libjs-sys"))
        self.assertLess(order.index("libjs-sys-wasm-jit"), order.index("libjs-sys-wasm"))

    def test_staging_is_self_contained_and_keeps_library_names(self):
        crates.stage()
        engine = crates.STAGE / "libjs-sys-engine"
        manifest = (engine / "Cargo.toml").read_text()
        self.assertIn('name = "libjs-sys-engine"', manifest)
        self.assertIn('name = "libjs_rust"', manifest)
        self.assertTrue((engine / "ladybird-assets" / "interpreter.flap").is_file())
        self.assertTrue((engine / "ladybird-assets" / "RustPanic.rs").is_file())
        crates.assert_self_contained(engine)
        wasm_jit = crates.STAGE / "libjs-sys-wasm-jit"
        self.assertTrue((wasm_jit / "ladybird-assets" / "asm" / "mod.rs").is_file())
        crates.assert_self_contained(wasm_jit)

    def test_normalize_manifest_ignores_versions_and_paths(self):
        text = 'version = "0.1.3"\nak = { path = "../libjs-sys-ak", version = "=0.1.0", package = "libjs-sys-ak" }\n'
        normalized = crates.normalize_manifest(text)
        self.assertIn('version = "0.0.0"', normalized)
        self.assertIn('version = "=0.0.0"', normalized)
        self.assertNotIn("path =", normalized)

    def test_bump_patch(self):
        self.assertEqual(crates.bump_patch("0.1.3"), "0.1.4")

    def test_workspace_order_excludes_non_distribution_crates(self):
        order = crates.publication_order()
        self.assertEqual(order[-1], "libjs-sys")
        self.assertNotIn("smoke", order)
        self.assertNotIn("libjs_embedding_headers", order)
        self.assertNotIn("libjs-build-smoke", order)
        self.assertEqual(set(order), crates.DISTRIBUTION_CRATES)

    def test_sparse_index_paths(self):
        self.assertEqual(crates.crate_index_path("a"), "1/a")
        self.assertEqual(crates.crate_index_path("ak"), "2/ak")
        self.assertEqual(crates.crate_index_path("foo"), "3/f/foo")
        self.assertEqual(crates.crate_index_path("libjs-sys"), "li/bj/libjs-sys")

    def test_skip_existing_matching_version(self):
        with patch.object(crates, "published_version", return_value={"version": {"num": "0.1.3", "checksum": "abc"}}), \
             patch.object(crates, "fetch", return_value=b"crate"), \
             patch.object(crates, "sha256_bytes", return_value="abc"), \
             patch.object(crates, "crate_source_hash_from_archive", return_value="source"):
            self.assertFalse(crates.needs_publication("libjs-sys", "0.1.3", "source"))

    def test_existing_version_with_different_sources_fails(self):
        with patch.object(crates, "published_version", return_value={"version": {"num": "0.1.3", "checksum": "abc"}}), \
             patch.object(crates, "fetch", return_value=b"crate"), \
             patch.object(crates, "sha256_bytes", return_value="abc"), \
             patch.object(crates, "crate_source_hash_from_archive", return_value="other"):
            with self.assertRaisesRegex(ValueError, "different sources"):
                crates.needs_publication("libjs-sys", "0.1.3", "source")

    def test_wait_for_crate_retries_until_available(self):
        with patch.object(crates, "crate_available", side_effect=[False, True]), \
             patch.object(crates.time, "sleep") as sleep:
            crates.wait_for_crate("libjs-sys-ak", "0.1.0", timeout=30, interval=1)
            sleep.assert_called_once_with(1)


if __name__ == "__main__":
    unittest.main()
