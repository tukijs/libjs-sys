import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build


class GitFetchTests(unittest.TestCase):
    def test_retry_after_interrupted_transfer(self):
        error = subprocess.CalledProcessError(128, ["git", "fetch"])
        with patch.object(build, "run", side_effect=[error, None]) as run, \
             patch.object(build.time, "sleep") as sleep:
            build.git_network(Path("sources"), "fetch", "origin", "revision")
            self.assertEqual(run.call_count, 2)
            first, second = run.call_args_list
            self.assertEqual(first.args[0], ["git", "-C", Path("sources"), "fetch", "origin", "revision"])
            self.assertEqual(second.args[0], ["git", "-C", Path("sources"),
                                             "-c", "http.version=HTTP/1.1", "fetch", "origin", "revision"])
            self.assertEqual(first.kwargs["timeout"], 900)
            sleep.assert_called_once_with(5)

    def test_retry_is_bounded_and_propagates_failure(self):
        error = subprocess.TimeoutExpired(["git", "fetch"], 900)
        with patch.object(build, "run", side_effect=error) as run, \
             patch.object(build.time, "sleep") as sleep:
            with self.assertRaises(subprocess.TimeoutExpired):
                build.git_network(Path("sources"), "fetch", "origin", "revision")
            self.assertEqual(run.call_count, 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 10])

    def test_partial_clone_fetches_exact_revision(self):
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(build, "run") as run, \
             patch.object(build, "git_network") as network, \
             patch.object(build, "output", return_value=revision):
            path = Path(directory) / "sources"
            build.checkout(path, "https://example.com/repo.git", revision, ["AK"])
            commands = [call.args[0] for call in run.call_args_list]
            self.assertIn(["git", "-C", path, "config", "--local",
                           "remote.origin.promisor", "true"], commands)
            self.assertIn(["git", "-C", path, "config", "--local",
                           "remote.origin.partialclonefilter", "blob:none"], commands)
            network.assert_any_call(path, "fetch", "--depth=1", "--filter=blob:none", "origin", revision)
            network.assert_any_call(path, "checkout", "--detach", "FETCH_HEAD")

    def test_cached_revision_needs_no_network(self):
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(build, "run") as run, \
             patch.object(build, "git_network") as network, \
             patch.object(build, "output", return_value=revision):
            path = Path(directory)
            (path / ".git").mkdir()
            build.checkout(path, "https://example.com/repo.git", revision, ["AK"])
            run.assert_not_called()
            network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
