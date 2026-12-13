import hashlib
import io
import json
import tarfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from crate_release import bump_version, needs_publication, recipe_identity


class CrateReleaseTests(unittest.TestCase):
    def test_bump_does_not_change_recipe(self):
        manifest = '[package]\nname = "libjs-sys"\nversion = "0.1.9"\n'
        updated = bump_version(manifest)
        self.assertIn('version = "0.1.10"', updated)
        inputs = "a" * 64
        self.assertEqual(recipe_identity(manifest, inputs), recipe_identity(updated, inputs))
        self.assertNotEqual(recipe_identity(manifest, inputs), recipe_identity(updated, "b" * 64))
        self.assertNotEqual(recipe_identity(manifest, inputs), recipe_identity(updated + 'links = "libjs"\n', inputs))

    def test_missing_version(self):
        with patch("crate_release.fetch", side_effect=HTTPError("url", 404, "not found", None, None)):
            self.assertTrue(needs_publication("0.1.1", {}))

    def test_registry_error_is_not_missing_version(self):
        with patch("crate_release.fetch", side_effect=HTTPError("url", 503, "unavailable", None, None)):
            with self.assertRaises(HTTPError):
                needs_publication("0.1.1", {})

    def test_existing_version_and_pin_collision(self):
        lock = {"release": "libjs-example"}
        payload = json.dumps(lock).encode()
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            info = tarfile.TarInfo("libjs-sys-0.1.1/artifacts.lock.json")
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        package = buffer.getvalue()
        metadata = json.dumps({"version": {"checksum": hashlib.sha256(package).hexdigest()}}).encode()
        with patch("crate_release.fetch", side_effect=[metadata, package]):
            self.assertFalse(needs_publication("0.1.1", lock))
        with patch("crate_release.fetch", side_effect=[metadata, package]):
            with self.assertRaisesRegex(ValueError, "different native pin"):
                needs_publication("0.1.1", {"release": "other"})
