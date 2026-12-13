#!/usr/bin/env python3
"""Pin an immutable release using GitHub's authenticated asset metadata."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from release import TARGETS

ROOT = Path(__file__).resolve().parents[1]
REPO = os.environ.get("GITHUB_REPOSITORY", "tukijs/libjs-sys")
TAG_PATTERN = re.compile(r"libjs-([0-9a-f]{40})-([0-9a-f]{12})")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def fetch_release(repo, tag):
    release = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/{repo}/releases/tags/{tag}"], text=True,
    ))
    if release["tag_name"] != tag or release["draft"] or not release.get("immutable"):
        raise ValueError("release must match the requested tag and be published and immutable")
    return release


def download_metadata(repo, tag):
    return subprocess.check_output([
        "gh", "release", "download", tag, "--repo", repo,
        "--pattern", "release.json", "--output", "-",
    ])


def verified_pin(tag, release, metadata, expected_recipe=None):
    match = TAG_PATTERN.fullmatch(tag)
    if not match:
        raise ValueError("expected exact release tag")
    revision, prefix = match.groups()
    if release["tag_name"] != tag or release["draft"] or not release.get("immutable"):
        raise ValueError("release must match the requested tag and be published and immutable")

    expected = {target + suffix for target, suffix in TARGETS.items()}
    expected.update(("release.json", "SHA256SUMS"))
    assets = {}
    for asset in release["assets"]:
        name = asset["name"]
        digest = asset.get("digest") or ""
        if (name not in expected or name in assets or asset["state"] != "uploaded"
                or asset["size"] <= 0 or not digest.startswith("sha256:")
                or not SHA256_PATTERN.fullmatch(digest[7:])):
            raise ValueError(f"invalid release asset: {name}")
        assets[name] = asset
    if set(assets) != expected:
        raise ValueError("release is missing required assets")
    if (len(metadata) != assets["release.json"]["size"]
            or "sha256:" + hashlib.sha256(metadata).hexdigest() != assets["release.json"]["digest"]):
        raise ValueError("release.json does not match the immutable asset digest")

    data = json.loads(metadata)
    recipe = data["recipe"]
    if (data["schema"] != 1 or data["ladybird"] != revision
            or not SHA256_PATTERN.fullmatch(recipe) or not recipe.startswith(prefix)
            or (expected_recipe is not None and recipe != expected_recipe)):
        raise ValueError("release metadata identity mismatch")
    if set(data["assets"]) != set(TARGETS):
        raise ValueError("release metadata target matrix mismatch")

    targets = {}
    for target, suffix in sorted(TARGETS.items()):
        name = target + suffix
        entry = data["assets"][target]
        checksum = entry["sha256"]
        if (entry["filename"] != name or not SHA256_PATTERN.fullmatch(checksum)
                or assets[name]["digest"] != f"sha256:{checksum}"):
            raise ValueError(f"invalid asset {name}")
        targets[target] = {"filename": name, "sha256": checksum}
    return {
        "schema": 1, "ladybird": revision, "release": tag,
        "recipe": recipe, "targets": targets,
    }


def publication_time(release):
    return datetime.fromisoformat(release["published_at"].replace("Z", "+00:00"))


def pin(repo, tag, lock_path, expected_recipe=None, only_newer=False):
    if not TAG_PATTERN.fullmatch(tag):
        raise ValueError("expected exact release tag")
    current = json.loads(lock_path.read_text())
    release = fetch_release(repo, tag)

    # Workflow runs are serialized, but a historical rerun can still execute
    # after a later release. Never automatically move the pin backwards.
    if only_newer and current.get("release") and current["release"] != tag:
        previous = fetch_release(repo, current["release"])
        if (publication_time(previous), previous["id"]) >= (publication_time(release), release["id"]):
            print(f"Keeping newer pin {current['release']}; skipping {tag}")
            return False

    desired = verified_pin(tag, release, download_metadata(repo, tag), expected_recipe)
    if current == desired:
        print(f"Already pinned {tag}")
        return False
    lock_path.write_text(json.dumps(desired, indent=2) + "\n")
    print(f"Pinned {tag}; review and commit artifacts.lock.json")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--recipe", help="Require the exact full recipe hash")
    parser.add_argument("--only-newer", action="store_true",
                        help="Do not replace a more recently published pin")
    args = parser.parse_args()
    try:
        pin(REPO, args.tag, ROOT / "artifacts.lock.json", args.recipe, args.only_newer)
    except (ValueError, KeyError, TypeError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
