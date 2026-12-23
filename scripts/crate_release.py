#!/usr/bin/env python3
"""Version and recipe identities for the native release workflow."""
import argparse
import hashlib
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "Cargo.toml"
VERSION_LINE = re.compile(r'(?m)^version = "([0-9]+)\.([0-9]+)\.([0-9]+)"$')


def replace_version(manifest, replacement):
    result, count = VERSION_LINE.subn(replacement, manifest)
    if count != 1:
        raise ValueError("expected exactly one stable package version in Cargo.toml")
    return result


def recipe_identity(manifest, inputs):
    if not re.fullmatch(r"[0-9a-f]{64}", inputs):
        raise ValueError("invalid native recipe inputs hash")
    # Version bumps must not change the native recipe identity.
    normalized = replace_version(manifest, 'version = "0.0.0"')
    return hashlib.sha256((inputs + "\n" + normalized).encode()).hexdigest()


def bump_version(manifest):
    def increment(match):
        major, minor, patch = map(int, match.groups())
        return f'version = "{major}.{minor}.{patch + 1}"'
    return replace_version(manifest, increment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    recipe = sub.add_parser("recipe")
    recipe.add_argument("inputs")
    sub.add_parser("bump")
    args = parser.parse_args()
    manifest = MANIFEST.read_text()
    if args.command == "recipe":
        print(recipe_identity(manifest, args.inputs))
    elif args.command == "bump":
        MANIFEST.write_text(bump_version(manifest))
        print("Prepared libjs-sys " + tomllib.loads(MANIFEST.read_text())["package"]["version"])


if __name__ == "__main__":
    main()
