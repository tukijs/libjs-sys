#!/usr/bin/env python3
"""Check the complete release matrix and produce release checksums and metadata."""
import hashlib
import json
from pathlib import Path
import sys
import tarfile
import zipfile

TARGETS = {
    "aarch64-apple-darwin": ".tar.gz",
    "x86_64-apple-darwin": ".tar.gz",
    "x86_64-unknown-linux-gnu": ".tar.gz",
    "aarch64-unknown-linux-gnu": ".tar.gz",
    "x86_64-pc-windows-msvc": ".zip",
}
def main():
    root, revision, recipe = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    engine = hashlib.sha256((Path(__file__).resolve().parents[1] / "engine.lock.json").read_bytes()).hexdigest()
    checksums = []
    assets = {}
    expected = {target + suffix for target, suffix in TARGETS.items()}
    if {p.name for p in root.iterdir()} != expected:
        raise SystemExit("release matrix is incomplete or contains unexpected assets")
    for target, suffix in sorted(TARGETS.items()):
        name = target + suffix
        path = root / name
        if suffix == ".zip":
            with zipfile.ZipFile(path) as z:
                manifest = json.loads(z.read("manifest.json"))
        else:
            with tarfile.open(path) as tar:
                manifest = json.load(tar.extractfile("manifest.json"))
        if manifest.get("engine") != engine:
            raise SystemExit(f"engine snapshot mismatch: {name}")
        if (manifest["ladybird"], manifest["recipe"], manifest["target"]) != (revision, recipe, target):
            raise SystemExit(f"metadata mismatch: {name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        assets[target] = {"filename": name, "sha256": digest, "build": manifest["build"]}
        checksums.append(f"{digest}  {name}")
    (root / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    (root / "release.json").write_text(json.dumps({
        "schema": 1, "ladybird": revision, "recipe": recipe, "engine": engine, "assets": assets,
    }, indent=2) + "\n")
if __name__ == "__main__":
    main()
