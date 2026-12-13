import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pin
from release import TARGETS

REVISION = "a" * 40
RECIPE = "b" * 64
TAG = f"libjs-{REVISION}-{RECIPE[:12]}"
OLD_TAG = f"libjs-{'c' * 40}-{'d' * 12}"


def fixture():
    assets = {}
    remote = []
    for target, suffix in TARGETS.items():
        filename = target + suffix
        digest = hashlib.sha256(filename.encode()).hexdigest()
        assets[target] = {"filename": filename, "sha256": digest, "build": {}}
        remote.append({
            "name": filename, "state": "uploaded", "size": 1,
            "digest": f"sha256:{digest}",
        })
    metadata = json.dumps({
        "schema": 1, "ladybird": REVISION, "recipe": RECIPE, "assets": assets,
    }).encode()
    for name, contents in (("release.json", metadata), ("SHA256SUMS", b"checksums")):
        remote.append({
            "name": name, "state": "uploaded", "size": len(contents),
            "digest": "sha256:" + hashlib.sha256(contents).hexdigest(),
        })
    release = {
        "tag_name": TAG, "draft": False, "immutable": True, "id": 2,
        "published_at": "2026-12-13T00:00:00Z", "assets": remote,
    }
    return release, metadata


class PinTests(unittest.TestCase):
    def test_complete_immutable_release(self):
        release, metadata = fixture()
        lock = pin.verified_pin(TAG, release, metadata, RECIPE)
        self.assertEqual(lock["release"], TAG)
        self.assertEqual(lock["ladybird"], REVISION)
        self.assertEqual(lock["recipe"], RECIPE)
        self.assertEqual(list(lock["targets"]), sorted(TARGETS))

    def test_mutable_or_draft_release_is_rejected(self):
        for key, value in (("immutable", False), ("draft", True)):
            release, metadata = fixture()
            release[key] = value
            with self.assertRaises(ValueError):
                pin.verified_pin(TAG, release, metadata)

    def test_incomplete_or_mismatched_assets_are_rejected(self):
        for change in ("missing", "duplicate", "digest", "state"):
            with self.subTest(change=change):
                release, metadata = fixture()
                if change == "missing":
                    release["assets"].pop()
                elif change == "duplicate":
                    release["assets"].append(release["assets"][0])
                elif change == "digest":
                    release["assets"][0]["digest"] = "sha256:" + "0" * 64
                else:
                    release["assets"][0]["state"] = "starter"
                with self.assertRaises(ValueError):
                    pin.verified_pin(TAG, release, metadata)

    def test_metadata_digest_and_expected_recipe_are_verified(self):
        release, metadata = fixture()
        with self.assertRaises(ValueError):
            pin.verified_pin(TAG, release, metadata + b" ")
        with self.assertRaises(ValueError):
            pin.verified_pin(TAG, release, metadata, "f" * 64)

    def test_initial_pin_and_idempotent_retry(self):
        release, metadata = fixture()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifacts.lock.json"
            path.write_text(json.dumps({"release": None}))
            with patch.object(pin, "fetch_release", return_value=release), \
                 patch.object(pin, "download_metadata", return_value=metadata):
                self.assertTrue(pin.pin("owner/repo", TAG, path, RECIPE, True))
                before = path.read_bytes()
                self.assertFalse(pin.pin("owner/repo", TAG, path, RECIPE, True))
                self.assertEqual(path.read_bytes(), before)

    def test_automatic_pin_advances_older_release(self):
        release, metadata = fixture()
        previous = {"published_at": "2026-12-12T00:00:00Z", "id": 1}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifacts.lock.json"
            path.write_text(json.dumps({"release": OLD_TAG}))
            with patch.object(pin, "fetch_release", side_effect=[release, previous]), \
                 patch.object(pin, "download_metadata", return_value=metadata):
                self.assertTrue(pin.pin("owner/repo", TAG, path, RECIPE, True))
            self.assertEqual(json.loads(path.read_text())["release"], TAG)

    def test_stale_retry_does_not_roll_back_pin(self):
        release, metadata = fixture()
        previous = {"published_at": "2026-12-14T00:00:00Z", "id": 3}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifacts.lock.json"
            path.write_text(json.dumps({"release": OLD_TAG}))
            before = path.read_bytes()
            with patch.object(pin, "fetch_release", side_effect=[release, previous]), \
                 patch.object(pin, "download_metadata") as download:
                self.assertFalse(pin.pin("owner/repo", TAG, path, RECIPE, True))
                download.assert_not_called()
            self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
