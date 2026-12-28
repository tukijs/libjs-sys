import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import publish


class PublicationTests(unittest.TestCase):
    def test_published_release_is_never_modified(self):
        with patch.object(publish, "find_release", return_value={"draft": False}), \
             patch.object(publish, "api") as api, patch.object(publish, "gh") as gh:
            publish.publish("owner/repo", "tag", "rev", "recipe", "commit", Path("missing"))
            api.assert_not_called()
            gh.assert_not_called()

    def test_status_lookup_propagates_errors(self):
        with patch.object(publish, "pages", side_effect=RuntimeError("API failure")):
            with self.assertRaisesRegex(RuntimeError, "API failure"):
                publish.release_status("owner/repo", "tag")

    def test_matching_asset_is_reused(self):
        remote = [{"name": "a", "state": "uploaded", "size": 1, "digest": "sha256:x"}]
        self.assertEqual(publish.missing_assets(remote, {
            "a": (1, "sha256:x"), "b": (2, "sha256:y"),
        }), ["b"])

    def test_asset_mismatch_or_incomplete_upload_is_rejected(self):
        for state, digest in [("uploaded", "sha256:wrong"), ("starter", "sha256:x")]:
            with self.subTest(state=state, digest=digest):
                remote = [{"name": "a", "state": state, "size": 1, "digest": digest}]
                with self.assertRaises(RuntimeError):
                    publish.missing_assets(remote, {"a": (1, "sha256:x")})

    def test_unexpected_remote_asset_is_rejected(self):
        with self.assertRaises(RuntimeError):
            publish.missing_assets([{"name": "extra"}], {})

    def test_incomplete_local_matrix_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                publish.local_assets(Path(directory))

    def test_draft_guard_rejects_publication_between_steps(self):
        with patch.object(publish, "api", return_value={"tag_name": "tag", "draft": False}):
            with self.assertRaises(RuntimeError):
                publish.require_draft("owner/repo", 1, "tag")

    def test_upload_and_verify_precede_final_publication(self):
        draft = {"id": 1, "tag_name": "tag", "draft": True}
        remote = [{"name": "a", "state": "uploaded", "size": 1, "digest": "sha256:x"}]
        with patch.object(publish, "find_release", return_value=draft), \
             patch.object(publish, "local_assets", return_value={"a": (1, "sha256:x")}), \
             patch.object(publish, "require_draft"), \
             patch.object(publish, "pages", side_effect=[[], remote]) as pages, \
             patch.object(publish, "gh") as gh, \
             patch.object(publish, "api", return_value={"tag_name": "tag", "draft": False}) as api:
            def finalize(*args):
                self.assertEqual(pages.call_count, 2)
                gh.assert_called_once_with(
                    "release", "upload", "tag", str(Path("dist") / "a"), "--repo", "owner/repo"
                )
                return {"tag_name": "tag", "draft": False}
            api.side_effect = finalize
            publish.publish("owner/repo", "tag", "rev", "recipe", "commit", Path("dist"))
            api.assert_called_once_with("repos/owner/repo/releases/1", "--method", "PATCH", "-F", "draft=false")

    def test_missing_remote_asset_prevents_publication(self):
        draft = {"id": 1, "tag_name": "tag", "draft": True}
        with patch.object(publish, "find_release", return_value=draft), \
             patch.object(publish, "local_assets", return_value={"a": (1, "sha256:x")}), \
             patch.object(publish, "require_draft"), \
             patch.object(publish, "pages", return_value=[]), \
             patch.object(publish, "gh"), patch.object(publish, "api") as api:
            with self.assertRaisesRegex(RuntimeError, "incomplete remote"):
                publish.publish("owner/repo", "tag", "rev", "recipe", "commit", Path("dist"))
            api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
