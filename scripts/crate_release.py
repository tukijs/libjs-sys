#!/usr/bin/env python3
"""Version and registry checks for the native release workflow."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import tomllib
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "Cargo.toml"
LOCK = ROOT / "artifacts.lock.json"
VERSION_LINE = re.compile(r'(?m)^version = "([0-9]+)\.([0-9]+)\.([0-9]+)"$')


def replace_version(manifest, replacement):
    result, count = VERSION_LINE.subn(replacement, manifest)
    if count != 1:
        raise ValueError("expected exactly one stable package version in Cargo.toml")
    return result


def recipe_identity(manifest, inputs):
    if not re.fullmatch(r"[0-9a-f]{64}", inputs):
        raise ValueError("invalid native recipe inputs hash")
    # A crate publication changes only package.version; it must not invalidate
    # the native archive identity and cause a fresh release every week.
    normalized = replace_version(manifest, 'version = "0.0.0"')
    return hashlib.sha256((inputs + "\n" + normalized).encode()).hexdigest()


def bump_version(manifest):
    def increment(match):
        major, minor, patch = map(int, match.groups())
        return f'version = "{major}.{minor}.{patch + 1}"'
    return replace_version(manifest, increment)


def fetch(url):
    request = Request(url, headers={
        "User-Agent": "tukijs/libjs-sys release workflow (https://github.com/tukijs/libjs-sys)",
        "Cache-Control": "no-cache",
    })
    with urlopen(request, timeout=60) as response:
        return response.read()


def needs_publication(version, lock):
    try:
        data = json.loads(fetch(f"https://crates.io/api/v1/crates/libjs-sys/{version}"))
    except HTTPError as error:
        if error.code == 404:
            return True
        raise

    # A retry after a successful upload must not publish or bump again. Check
    # the actual packaged pin instead of silently accepting a version collision.
    package = fetch(f"https://static.crates.io/crates/libjs-sys/libjs-sys-{version}.crate")
    if hashlib.sha256(package).hexdigest() != data["version"]["checksum"]:
        raise ValueError("published crate checksum does not match registry metadata")
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as archive:
        member = archive.extractfile(f"libjs-sys-{version}/artifacts.lock.json")
        if member is None or json.load(member) != lock:
            raise ValueError("published version has a different native pin; refusing to skip")
    print(f"libjs-sys {version} is already published with this native pin")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    recipe = sub.add_parser("recipe")
    recipe.add_argument("inputs")
    sub.add_parser("bump")
    sub.add_parser("registry")
    args = parser.parse_args()
    manifest = MANIFEST.read_text()
    if args.command == "recipe":
        print(recipe_identity(manifest, args.inputs))
    elif args.command == "bump":
        MANIFEST.write_text(bump_version(manifest))
        print("Prepared libjs-sys " + tomllib.loads(MANIFEST.read_text())["package"]["version"])
    else:
        version = tomllib.loads(manifest)["package"]["version"]
        publish = needs_publication(version, json.loads(LOCK.read_text()))
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"publish={str(publish).lower()}", file=output)


if __name__ == "__main__":
    main()
