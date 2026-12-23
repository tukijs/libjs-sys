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

    def test_cached_workspace_expands_declared_members(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(build, "run") as run, \
             patch.object(build, "output", return_value=(
                 "AK/Rust/Cargo.toml\nTests/LibMedia/RustDemuxer/Cargo.toml\n"
             )):
            path = Path(directory)
            (path / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["AK/Rust", "Tests/LibMedia/*"]\n'
            )
            for member in ["AK/Rust", "Tests/LibMedia/RustDemuxer"]:
                target = path / member
                target.mkdir(parents=True)
                (target / "Cargo.toml").touch()

            build.prepare_workspace(path, "a" * 40, ["AK"])

            run.assert_called_once_with([
                "git", "-C", path, "sparse-checkout", "set", "AK",
                "AK/Rust", "Tests/LibMedia/RustDemuxer",
            ])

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

class WorkspacePreparationTests(unittest.TestCase):
    def test_cached_sparse_checkout_restores_new_workspace_member(self):
        with tempfile.TemporaryDirectory(prefix="libjs-workspace-test-") as temporary:
            repository = Path(temporary)
            subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
            member = repository / "Tests/NewLibrary/Rust"
            member.mkdir(parents=True)
            (member / "Cargo.toml").write_text(
                '[package]\nname = "workspace-test"\nversion = "0.0.0"\n'
            )
            (repository / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["Tests/NewLibrary/Rust"]\n'
            )
            subprocess.run(["git", "-C", str(repository), "add", "."], check=True)
            subprocess.run([
                "git", "-C", str(repository), "-c", "user.name=Test",
                "-c", "user.email=test@example.invalid", "commit", "--quiet", "-m", "fixture",
            ], check=True)
            revision = build.output(["git", "-C", repository, "rev-parse", "HEAD"])
            subprocess.run([
                "git", "-C", str(repository), "sparse-checkout", "set", "AK",
            ], check=True)
            self.assertFalse((member / "Cargo.toml").exists())

            build.checkout(repository, "unused", revision, ["AK"])

            self.assertTrue((member / "Cargo.toml").is_file())


if __name__ == "__main__":
    unittest.main()
