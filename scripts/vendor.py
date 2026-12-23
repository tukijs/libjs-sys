#!/usr/bin/env python3
"""Import the engine's Rust dependency closure from the pinned upstream Git tree."""

import hashlib
import json
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib

import build

ROOT = build.REPOSITORY
ENTRY_POINTS = [
    "AK/Rust", "Libraries/LibJS/Rust", "Libraries/LibGC/Rust",
    "Libraries/LibTextCodec/Rust", "Libraries/LibUnicode/Rust",
    "Libraries/LibRegex/Rust", "Libraries/LibRegex/Compiler/Rust",
    "Libraries/LibWasm/Engine",
]


def refresh():
    revision = json.loads((ROOT / "artifacts.lock.json").read_text())["ladybird"]
    source = ROOT / "third_party/ladybird"
    if build.output(["git", "-C", source, "rev-parse", "HEAD"]) != revision:
        raise ValueError("Prepare the pinned upstream checkout with scripts/build.py --fetch-only")

    pending = [source / name for name in ENTRY_POINTS]
    crates = set()
    while pending:
        directory = pending.pop().resolve()
        if directory in crates:
            continue
        crates.add(directory)
        manifest = tomllib.loads((directory / "Cargo.toml").read_text())
        for table in [manifest, *manifest.get("target", {}).values()]:
            for section in ["dependencies", "build-dependencies", "dev-dependencies"]:
                for dependency in table.get(section, {}).values():
                    if isinstance(dependency, dict) and "path" in dependency:
                        pending.append(directory / dependency["path"])

    paths = sorted(directory.relative_to(source.resolve()).as_posix() for directory in crates)
    paths.extend([
        "Cargo.toml", "Cargo.lock", "LICENSE", "Libraries/RustDemangle.rs",
        "Libraries/RustPanic.rs", "Libraries/LibJS/Interpreter",
        "Libraries/LibJS/Runtime/JavaScriptImplementations", "Libraries/LibWasm/Interpreter",
    ])
    entries = subprocess.check_output([
        "git", "-C", str(source), "ls-tree", "-r", revision, "--", *paths,
    ], text=True).splitlines()
    destination = ROOT / "vendor/ladybird"
    with tempfile.TemporaryDirectory(prefix="libjs-vendor-") as temporary:
        stage = Path(temporary)
        process = subprocess.Popen(
            ["git", "-C", str(source), "cat-file", "--batch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        try:
            for entry in entries:
                metadata, name = entry.split("\t", 1)
                mode, kind, object_id = metadata.split()
                if kind != "blob" or mode not in {"100644", "100755"}:
                    raise ValueError(f"Unsupported source entry: {entry}")
                process.stdin.write((object_id + "\n").encode())
                process.stdin.flush()
                header = process.stdout.readline().decode().split()
                if len(header) != 3 or header[1] != "blob":
                    raise ValueError(f"Missing source blob: {name}")
                data = process.stdout.read(int(header[2]))
                if process.stdout.read(1) != b"\n":
                    raise ValueError(f"Truncated source blob: {name}")
                output = stage / name
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(data)
        finally:
            process.stdin.close()
            if process.wait() != 0:
                raise ValueError("Git source export failed")

        subprocess.run(["git", "apply", str(ROOT / "native/fast-native.patch")],
                       cwd=stage, check=True)
        manifest_path = stage / "Cargo.toml"
        manifest = manifest_path.read_text()
        members = [path for path in paths[:len(crates)] if not path.endswith("/Flap")]
        manifest = re.sub(r"members = \[.*?\]", "members = " + json.dumps(members, indent=4),
                          manifest, count=1, flags=re.S)
        manifest_path.write_text(manifest)
        shutil.copyfile(ROOT / "native/ak_build.rs", stage / "AK/Rust/build.rs")
        shutil.rmtree(destination)
        shutil.copytree(stage, destination)

    subprocess.run(["cargo", "fmt", "--manifest-path", str(destination / "Cargo.toml"),
                    "--all"], check=True)

    files = {
        path.relative_to(destination).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(destination.rglob("*"))
        if path.is_file() and path.name != "Cargo.lock"
    }
    lock = {"ladybird": revision, "files": files}
    (ROOT / "engine.lock.json").write_text(json.dumps(lock, indent=2) + "\n")
    print(f"Imported {len(crates)} crates and {len(files)} files at {revision}")


if __name__ == "__main__":
    refresh()
