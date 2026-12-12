#!/usr/bin/env python3
"""Publish an immutable release only after verifying every uploaded asset."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

from release import TARGETS


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)


def api(*args):
    return json.loads(gh("api", *args))


def pages(endpoint):
    # Listing releases with authentication also includes drafts. API errors must
    # propagate, rather than being mistaken for a missing release.
    return [item for page in api(endpoint, "--paginate", "--slurp") for item in page]


def find_release(repo, tag):
    matches = [r for r in pages(f"repos/{repo}/releases?per_page=100")
               if r["tag_name"] == tag]
    if len(matches) > 1:
        raise RuntimeError(f"multiple releases for {tag}; refusing to modify them")
    return matches[0] if matches else None


def release_status(repo, tag):
    release = find_release(repo, tag)
    if release is None:
        return "absent"
    return "draft" if release["draft"] else "published"


def require_draft(repo, release_id, tag):
    release = api(f"repos/{repo}/releases/{release_id}")
    if release["tag_name"] != tag or not release["draft"] or release.get("immutable"):
        raise RuntimeError(f"{tag} is no longer a mutable draft")
    return release


def local_assets(directory):
    names = {target + suffix for target, suffix in TARGETS.items()}
    names.update(("release.json", "SHA256SUMS"))
    if {p.name for p in directory.iterdir()} != names:
        raise RuntimeError("release directory does not contain exactly the required assets")
    expected = {}
    for name in sorted(names):
        path = directory / name
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"invalid release asset: {name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        expected[name] = (path.stat().st_size, f"sha256:{digest}")
    return expected


def missing_assets(remote, expected):
    """Accept identical uploaded assets; never overwrite or delete an asset."""
    seen = set()
    for asset in remote:
        name = asset["name"]
        if name not in expected or name in seen:
            raise RuntimeError(f"unexpected or duplicate draft asset: {name}")
        seen.add(name)
        if asset["state"] != "uploaded" or (asset["size"], asset.get("digest")) != expected[name]:
            raise RuntimeError(
                f"draft asset {name} differs or is incomplete; inspect and remove the "
                "unpublished draft before rebuilding. Published releases must never be changed."
            )
    return sorted(set(expected) - seen)


def publish(repo, tag, revision, recipe, commit, directory):
    existing = find_release(repo, tag)
    if existing is not None and not existing["draft"]:
        print(f"{tag} is already published; skipping without changes")
        return

    expected = local_assets(directory)
    if existing is None:
        notes = (
            f"Ladybird: https://github.com/LadybirdBrowser/ladybird/commit/{revision}. "
            f"Recipe SHA-256: {recipe}. Native static dependencies only; "
            "compile the matching Rust LibJS crates separately."
        )
        existing = api(
            f"repos/{repo}/releases", "--method", "POST",
            "-f", f"tag_name={tag}", "-f", f"target_commitish={commit}",
            "-f", f"name=LibJS native archives {revision}", "-f", f"body={notes}",
            "-F", "draft=true", "-F", "prerelease=true",
        )
    release_id = existing["id"]
    endpoint = f"repos/{repo}/releases/{release_id}"
    require_draft(repo, release_id, tag)
    assets_endpoint = f"{endpoint}/assets?per_page=100"
    missing = missing_assets(pages(assets_endpoint), expected)
    for name in missing:
        require_draft(repo, release_id, tag)
        # No --clobber. A failed upload leaves the release unpublished.
        gh("release", "upload", tag, str(directory / name), "--repo", repo)

    require_draft(repo, release_id, tag)
    if missing_assets(pages(assets_endpoint), expected):
        raise RuntimeError("incomplete remote asset set; refusing to publish")

    # This is the final mutation. Do not upload, edit assets, or delete the tag
    # after publication. GitHub locks the release and assets when enabled.
    require_draft(repo, release_id, tag)
    published = api(endpoint, "--method", "PATCH", "-F", "draft=false")
    if published["draft"] or published["tag_name"] != tag:
        raise RuntimeError("GitHub did not confirm publication")
    print(f"Published {tag}; immutable={published.get('immutable')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status")
    status.add_argument("tag")
    release = sub.add_parser("publish")
    release.add_argument("tag")
    release.add_argument("revision")
    release.add_argument("recipe")
    release.add_argument("commit")
    release.add_argument("directory", type=Path)
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    if args.command == "status":
        print(release_status(repo, args.tag))
    else:
        publish(repo, args.tag, args.revision, args.recipe, args.commit, args.directory)


if __name__ == "__main__":
    main()
