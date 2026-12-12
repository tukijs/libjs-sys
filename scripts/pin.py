#!/usr/bin/env python3
"""Pin an immutable release using GitHub's authenticated asset metadata."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from release import TARGETS

ROOT = Path(__file__).resolve().parents[1]
REPO = "tukijs/libjs-sys"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    args = parser.parse_args()
    match = re.fullmatch(r"libjs-([0-9a-f]{40})-([0-9a-f]{12})", args.tag)
    if not match:
        parser.error("expected exact release tag")
    revision, prefix = match.groups()
    release = json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/releases/tags/{args.tag}"], text=True))
    if release["draft"] or not release.get("immutable"):
        raise SystemExit("release must be published and immutable")
    data = json.loads(subprocess.check_output(["gh", "release", "download", args.tag, "--repo", REPO,
                                               "--pattern", "release.json", "--output", "-"], text=True))
    recipe = data["recipe"]
    if data["schema"] != 1 or data["ladybird"] != revision or not re.fullmatch(r"[0-9a-f]{64}", recipe) or not recipe.startswith(prefix):
        raise SystemExit("release metadata identity mismatch")
    assets = {a["name"]: a for a in release["assets"]}
    targets = {}
    for target, suffix in TARGETS.items():
        name = target + suffix
        entry = data["assets"][target]
        checksum = entry["sha256"]
        if entry["filename"] != name or not re.fullmatch(r"[0-9a-f]{64}", checksum) or assets[name].get("digest") != f"sha256:{checksum}" or assets[name]["state"] != "uploaded":
            raise SystemExit(f"invalid asset {name}")
        targets[target] = {"filename": name, "sha256": checksum}
    (ROOT / "artifacts.lock.json").write_text(json.dumps({
        "schema": 1, "ladybird": revision, "release": args.tag, "recipe": recipe, "targets": targets,
    }, indent=2) + "\n")
    print(f"Pinned {args.tag}; review and commit artifacts.lock.json")

if __name__ == "__main__":
    main()
