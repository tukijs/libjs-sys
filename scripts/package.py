#!/usr/bin/env python3
"""Package an exact native build and validate it by linking a fresh Rust consumer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile

import build

ROOT = build.REPOSITORY
ARCHIVES = {
    "lagom-gc": "Libraries/LibGC",
    "lagom-threading": "Libraries/LibThreading",
    "lagom-core": "Libraries/LibCore",
    "lagom-textcodec": "Libraries/LibTextCodec",
    "lagom-unicode": "Libraries/LibUnicode",
    "lagom-ak": "AK",
    "mimalloc": "_deps/mimalloc-build",
    "zmij": "_deps/zmij-build",
    "simdutf": "_deps/simdutf-build/src",
}
ICU = ("icui18n", "icuuc", "icudata")
HEADER_SUFFIXES = {".h", ".hh", ".hpp", ".hxx", ".inc", ".inl", ".def"}

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def archive_name(name, windows):
    return f"{name}.lib" if windows else f"lib{name}.a"

def copy_archive(source, destination):
    if not source.is_file():
        raise SystemExit(f"missing static archive: {source}")
    with source.open("rb") as stream:
        if stream.read(8) != b"!<arch>\n":
            raise SystemExit(f"not a regular static archive: {source}")
    shutil.copyfile(source, destination)

def headers(source, destination, exclude=()):
    if not source.is_dir():
        return
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if any(part in exclude for part in relative.parts):
            continue
        if path.is_file() and path.suffix.lower() in HEADER_SUFFIXES:
            output = destination / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, output)

def notices(stage, native):
    dest = stage / "licenses"
    dest.mkdir()
    shutil.copyfile(ROOT / "LICENSE", dest / "MIT-build-recipes.txt")
    shutil.copyfile(ROOT / "THIRD_PARTY_NOTICES.md", dest / "THIRD_PARTY_NOTICES.md")
    sources = {
        "ladybird": ROOT / "third_party/ladybird",
        "mimalloc": native / "build/_deps/mimalloc-src",
        "fast_float": native / "build/_deps/fast_float-src",
        "simdutf": native / "build/_deps/simdutf-src",
        "zmij": native / "build/_deps/zmij-src",
    }
    for name, source in sources.items():
        candidates = [p for p in source.iterdir() if p.is_file() and p.name.lower().startswith(("license", "copying", "notice", "copyright"))]
        if not candidates:
            raise SystemExit(f"no license found for {name}")
        for path in candidates:
            shutil.copyfile(path, dest / f"{name}-{path.name}")
    # ICU's full license includes data licenses; Unix bootstrap removes its sources.
    icu_archive = ROOT / "target/libjs-downloads" / f"icu4c-{build.ICU_VERSION}-sources.tgz"
    with tarfile.open(icu_archive) as archive:
        matches = [m for m in archive.getmembers() if m.isfile() and m.name.split("/")[-1].lower() in {"license", "license.txt"} and len(m.name.split("/")) == 2]
        if not matches:
            raise SystemExit("ICU license missing from source archive")
        for member in matches:
            (dest / ("icu-" + Path(member.name).name)).write_bytes(archive.extractfile(member).read())

def pack(stage, output, windows):
    if windows:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(stage).as_posix())
    else:
        with tarfile.open(output, "w:gz") as tar:
            for p in sorted(stage.rglob("*")):
                if p.is_file():
                    tar.add(p, arcname=p.relative_to(stage).as_posix())

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--recipe", required=True)
    parser.add_argument("--local-only", action="store_true", help="stage native libraries without a release smoke test")
    args = parser.parse_args()
    target = build.host_target()
    if target != args.target:
        raise SystemExit(f"runner target {target} does not match {args.target}")
    native = Path(os.environ.get("TUKI_LIBJS_NATIVE_DIR", ROOT / "target/libjs-native")) / target
    config = json.loads((native / "configuration.json").read_text())
    if config["ladybird"] != args.revision or config["target"] != target:
        raise SystemExit("build metadata does not match requested release")
    windows = target.endswith("windows-msvc")
    stage = ROOT / "target/package" / target
    shutil.rmtree(stage, ignore_errors=True)
    lib = stage / "lib"
    lib.mkdir(parents=True)
    for name, directory in ARCHIVES.items():
        filename = archive_name(name, windows)
        copy_archive(native / "build" / directory / filename, lib / filename)
    for name in ICU:
        filename = archive_name(name, windows)
        copy_archive(native / "icu/lib" / filename, lib / filename)
    if windows:
        compiler = os.environ.get("TUKI_LIBJS_CLANG", "clang-cl")
        builtins = Path(subprocess.check_output([compiler, "--print-file-name=clang_rt.builtins-x86_64.lib"], text=True).strip())
        copy_archive(builtins, lib / builtins.name)
        # Include LLVM license for the redistributed compiler-rt archive.
    headers(ROOT / "third_party/ladybird/AK", stage / "include/ladybird/AK")
    headers(ROOT / "third_party/ladybird/Libraries", stage / "include/ladybird/Libraries")
    headers(ROOT / "third_party/llvm/libc", stage / "include/llvm-libc")
    headers(native / "build", stage / "include/generated", ("_deps", "CMakeFiles", "Testing", "target"))
    for name in ("mimalloc", "fast_float", "simdutf", "zmij"):
        dep = native / "build/_deps" / (name + "-src")
        headers(dep / "include", stage / "include/dependencies" / name)
        if name == "zmij":
            headers(dep, stage / "include/dependencies" / name, (".git", "test", "tests", "examples"))
    headers(native / "icu/include", stage / "include/icu")
    notices(stage, native)
    llvm_license = ROOT / "third_party/llvm/LICENSE.TXT"
    if not llvm_license.is_file():
        raise SystemExit("missing LLVM license")
    shutil.copyfile(llvm_license, stage / "licenses/LLVM-LICENSE.TXT")

    # Use the staged archives rather than the CMake archive search paths. The support
    # library exists only to give the test VM a LibCore event loop.
    env = os.environ | {
        "RUSTUP_TOOLCHAIN": config["rust"],
        "LIBJS_PACKAGE_LIB": str(lib.resolve()),
        "LIBJS_SMOKE_SUPPORT": str((native / "build").resolve()),
        "CARGO_TARGET_DIR": str((ROOT / "target/smoke").resolve()),
    }
    if not args.local_only:
        subprocess.run(["cargo", "+" + config["rust"], "run", "--release", "--manifest-path", str(ROOT / "smoke/Cargo.toml")],
                       cwd=ROOT, env=env, check=True)

    manifest = {
        "schema": 1, "ladybird": args.revision, "recipe": args.recipe, "target": target,
        "build": config, "kind": "native-static-dependencies",
        "link_order": [*ARCHIVES, *ICU],
        "files": {p.relative_to(stage).as_posix(): digest(p)
                  for p in sorted(stage.rglob("*")) if p.is_file()},
    }
    (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    if args.local_only:
        return
    args.output.mkdir(parents=True, exist_ok=True)
    output = args.output / (target + (".zip" if windows else ".tar.gz"))
    pack(stage, output, windows)
    print(f"{output}: {digest(output)}")

if __name__ == "__main__":
    main()
