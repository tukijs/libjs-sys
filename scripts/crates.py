#!/usr/bin/env python3
"""Stage, version, package, and publish the namespaced Ladybird crate closure."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "ladybird"
LOCK_PATH = ROOT / "crates.lock.json"
STAGE = ROOT / "target" / "crate-stage"
PACKAGE_DIR = ROOT / "target" / "crate-packages"
USER_AGENT = "tukijs/libjs-sys release workflow (https://github.com/tukijs/libjs-sys)"

# Original Ladybird package name -> published package name. Library crate names stay unchanged.
PACKAGES = {
    "ak": "libjs-sys-ak",
    "ladybird_allocator": "libjs-sys-allocator",
    "ladybird_build_support": "libjs-sys-build-support",
    "flapc": "libjs-sys-flapc",
    "libcompress_rust": "libjs-sys-libcompress",
    "libcore_rust": "libjs-sys-libcore",
    "libgc_rust": "libjs-sys-libgc",
    "libgc_api": "libjs-sys-libgc-api",
    "libgc_api_macros": "libjs-sys-libgc-api-macros",
    "libjs_abi": "libjs-sys-abi",
    "libjs_jit": "libjs-sys-jit",
    "libjs_parser": "libjs-sys-parser",
    "libjs_rust": "libjs-sys-engine",
    "libjs_runtime_macros": "libjs-sys-runtime-macros",
    "libregex_compiler": "libjs-sys-regex-compiler",
    "libregex_rust": "libjs-sys-regex",
    "libtextcodec_rust": "libjs-sys-textcodec",
    "libunicode_rust": "libjs-sys-unicode",
    "libwasm_engine": "libjs-sys-wasm",
    "libwasm_jit": "libjs-sys-wasm-jit",
    "libwasm_module": "libjs-sys-wasm-module",
}

CRATE_DIRS = {
    "ak": "AK/Rust",
    "ladybird_allocator": "Libraries/RustAllocator",
    "ladybird_build_support": "Meta/RustBuildSupport",
    "flapc": "Libraries/LibJS/Flap",
    "libcompress_rust": "Libraries/LibCompress/Rust",
    "libcore_rust": "Libraries/LibCore/Rust",
    "libgc_rust": "Libraries/LibGC/Rust",
    "libgc_api": "Libraries/LibGC/RustAPI",
    "libgc_api_macros": "Libraries/LibGC/RustAPI/macros",
    "libjs_abi": "Libraries/LibJS/ABI",
    "libjs_jit": "Libraries/LibJS/JIT/Rust",
    "libjs_parser": "Libraries/LibJS/Parser/Rust",
    "libjs_rust": "Libraries/LibJS/Rust",
    "libjs_runtime_macros": "Libraries/LibJS/Rust/macros",
    "libregex_compiler": "Libraries/LibRegex/Compiler/Rust",
    "libregex_rust": "Libraries/LibRegex/Rust",
    "libtextcodec_rust": "Libraries/LibTextCodec/Rust",
    "libunicode_rust": "Libraries/LibUnicode/Rust",
    "libwasm_engine": "Libraries/LibWasm/Engine",
    "libwasm_jit": "Libraries/LibWasm/JIT",
    "libwasm_module": "Libraries/LibWasm/Module",
}

DESCRIPTIONS = {
    "libjs-sys-ak": "Ladybird AK utilities vendored for libjs-sys",
    "libjs-sys-allocator": "Ladybird Rust allocator hooks vendored for libjs-sys",
    "libjs-sys-build-support": "Ladybird Cargo build helpers vendored for libjs-sys",
    "libjs-sys-flapc": "Ladybird Flap interpreter compiler vendored for libjs-sys",
    "libjs-sys-libcompress": "Ladybird LibCompress Rust crate vendored for libjs-sys",
    "libjs-sys-libcore": "Ladybird LibCore Rust crate vendored for libjs-sys",
    "libjs-sys-libgc": "Ladybird LibGC Rust crate vendored for libjs-sys",
    "libjs-sys-libgc-api": "Ladybird LibGC Rust API vendored for libjs-sys",
    "libjs-sys-libgc-api-macros": "Ladybird LibGC API macros vendored for libjs-sys",
    "libjs-sys-abi": "Ladybird LibJS ABI crate vendored for libjs-sys",
    "libjs-sys-jit": "Ladybird LibJS JIT vendored for libjs-sys",
    "libjs-sys-parser": "Ladybird LibJS parser vendored for libjs-sys",
    "libjs-sys-engine": "Ladybird LibJS Rust engine vendored for libjs-sys",
    "libjs-sys-runtime-macros": "Ladybird LibJS runtime macros vendored for libjs-sys",
    "libjs-sys-regex-compiler": "Ladybird LibRegex compiler vendored for libjs-sys",
    "libjs-sys-regex": "Ladybird LibRegex Rust crate vendored for libjs-sys",
    "libjs-sys-textcodec": "Ladybird LibTextCodec Rust crate vendored for libjs-sys",
    "libjs-sys-unicode": "Ladybird LibUnicode Rust crate vendored for libjs-sys",
    "libjs-sys-wasm": "Ladybird LibWasm engine vendored for libjs-sys",
    "libjs-sys-wasm-jit": "Ladybird LibWasm JIT vendored for libjs-sys",
    "libjs-sys-wasm-module": "Ladybird LibWasm module decoder vendored for libjs-sys",
}

SHARED_PANIC = [
    "libjs_rust",
    "libgc_rust",
    "libunicode_rust",
    "libtextcodec_rust",
    "libregex_rust",
    "libwasm_engine",
]

IGNORE_NAMES = {
    "CMakeLists.txt",
    "ARCHITECTURE.md",
    "embedding_headers",
    "macros",
}
VERSION_RE = re.compile(r'(?m)^version = "[^"]+"$')
PATH_ATTR = re.compile(r'#\[path\s*=\s*"([^"]+)"\]')
INCLUDE_MACRO = re.compile(r'include(?:_str|_bytes)?!\s*\(\s*"([^"]+)"')


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def load_lock():
    return json.loads(LOCK_PATH.read_text())


def dump_lock(lock):
    LOCK_PATH.write_text(json.dumps(lock, indent=2) + "\n")


def crate_version(lock, package):
    return lock["crates"][package]["version"]


def bump_patch(version):
    major, minor, patch = version.split(".")
    return f"{major}.{minor}.{int(patch) + 1}"


def original_name_for_dir(directory: Path) -> str:
    manifest = tomllib.loads((directory / "Cargo.toml").read_text())
    return manifest["package"]["name"]


def resolve_path_dep(crate_dir: Path, spec) -> str:
    if not isinstance(spec, dict) or "path" not in spec:
        raise ValueError(f"expected path dependency in {crate_dir}")
    return original_name_for_dir((crate_dir / spec["path"]).resolve())


def iter_dep_tables(manifest):
    for key in ("dependencies", "build-dependencies", "dev-dependencies"):
        if key in manifest:
            yield manifest[key]
    for target in manifest.get("target", {}).values():
        for key in ("dependencies", "build-dependencies", "dev-dependencies"):
            if key in target:
                yield target[key]


def dependency_packages(original_name):
    crate_dir = VENDOR / CRATE_DIRS[original_name]
    manifest = tomllib.loads((crate_dir / "Cargo.toml").read_text())
    found = []
    tables = [manifest.get("dependencies", {}), manifest.get("build-dependencies", {})]
    for target in manifest.get("target", {}).values():
        tables.append(target.get("dependencies", {}))
        tables.append(target.get("build-dependencies", {}))
    for table in tables:
        for spec in table.values():
            if isinstance(spec, dict) and "path" in spec:
                found.append(resolve_path_dep(crate_dir, spec))
    return found


DISTRIBUTION_CRATES = set(PACKAGES.values()) | {"libjs-sys"}


def cargo_metadata(manifest):
    output = subprocess.check_output(
        [
            "cargo", "metadata", "--manifest-path", str(manifest),
            "--format-version", "1", "--no-deps",
        ],
        cwd=Path(manifest).parent,
    )
    return json.loads(output)


def workspace_distribution_packages(manifest):
    metadata = cargo_metadata(manifest)
    members = set(metadata["workspace_members"])
    packages = []
    for package in metadata["packages"]:
        if package["id"] not in members:
            continue
        if package.get("publish") == []:
            continue
        if package["name"] not in DISTRIBUTION_CRATES:
            continue
        packages.append(package)
    return packages


def publication_order():
    if not (STAGE / "Cargo.toml").is_file():
        stage()
    packages = workspace_distribution_packages(STAGE / "Cargo.toml")
    names = {package["name"] for package in packages}
    dependents = {name: set() for name in names}
    pending = {name: 0 for name in names}
    for package in packages:
        needed = set()
        for dependency in package["dependencies"]:
            if dependency.get("kind") == "dev":
                continue
            if dependency["name"] in names:
                needed.add(dependency["name"])
        pending[package["name"]] = len(needed)
        for dependency in needed:
            dependents[dependency].add(package["name"])
    ready = sorted(name for name, count in pending.items() if count == 0)
    ordered = []
    while ready:
        name = ready.pop(0)
        ordered.append(name)
        for child in sorted(dependents[name]):
            pending[child] -= 1
            if pending[child] == 0:
                ready.append(child)
                ready.sort()
    if len(ordered) != len(names):
        cyclic = sorted(name for name, count in pending.items() if count)
        raise RuntimeError(f"cyclic crate dependency among {cyclic}")
    if "libjs-sys" in ordered:
        ordered = [name for name in ordered if name != "libjs-sys"] + ["libjs-sys"]
    return ordered


def toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return f'"{toml_escape(value)}"'
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        inner = ", ".join(f"{key} = {toml_value(item)}" for key, item in value.items())
        return "{ " + inner + " }"
    raise TypeError(f"unsupported TOML value: {value!r}")


def write_manifest(path: Path, manifest: dict):
    lines = []

    def emit_table(name, table, prefix=""):
        header = f"{prefix}{name}" if not prefix else f"{prefix}.{name}"
        lines.append(f"[{header}]")
        nested = []
        for key, value in table.items():
            if isinstance(value, dict) and not is_inline_table(value):
                nested.append((key, value))
            else:
                lines.append(f"{key} = {toml_value(value)}")
        lines.append("")
        for key, value in nested:
            emit_table(key, value, header)

    def is_inline_table(value):
        return value and all(not isinstance(item, dict) or is_inline_dep(item) for item in value.values()) and any(
            not isinstance(item, dict) for item in value.values()
        ) or all(is_inline_dep(item) for item in value.values())

    def is_inline_dep(value):
        return isinstance(value, dict) and all(not isinstance(item, dict) for item in value.values())

    package = dict(manifest["package"])
    emit_table("package", package)
    if "lib" in manifest:
        emit_table("lib", manifest["lib"])
    if "features" in manifest:
        emit_table("features", manifest["features"])
    for section in ("dependencies", "build-dependencies", "dev-dependencies"):
        if section in manifest:
            lines.append(f"[{section}]")
            for key, value in manifest[section].items():
                lines.append(f"{key} = {toml_value(value)}")
            lines.append("")
    for target, tables in manifest.get("target", {}).items():
        for section, deps in tables.items():
            lines.append(f"[target.'{target}'.{section}]")
            for key, value in deps.items():
                lines.append(f"{key} = {toml_value(value)}")
            lines.append("")
    if "lints" in manifest:
        emit_table("lints", manifest["lints"])
    path.write_text("\n".join(lines).rstrip() + "\n")


def rewrite_dependency(crate_dir: Path, key: str, spec, versions: dict):
    if not isinstance(spec, dict) or "path" not in spec:
        return spec
    original = resolve_path_dep(crate_dir, spec)
    package = PACKAGES[original]
    rewritten = {k: v for k, v in spec.items() if k != "path"}
    rewritten["path"] = f"../{package}"
    rewritten["version"] = f"={versions[package]}"
    rewritten["package"] = package
    return rewritten


def rewrite_manifest(original_name: str, versions: dict) -> dict:
    crate_dir = VENDOR / CRATE_DIRS[original_name]
    manifest = tomllib.loads((crate_dir / "Cargo.toml").read_text())
    package_name = PACKAGES[original_name]
    package = dict(manifest["package"])
    package["name"] = package_name
    package["version"] = versions[package_name]
    package["license"] = "BSD-2-Clause"
    package["repository"] = "https://github.com/tukijs/libjs-sys"
    package["homepage"] = "https://github.com/tukijs/libjs-sys"
    package["description"] = DESCRIPTIONS[package_name]
    package["publish"] = ["crates-io"]
    package["readme"] = "LICENSE"
    manifest["package"] = package

    lib = dict(manifest.get("lib", {}))
    lib["name"] = original_name
    manifest["lib"] = lib

    def rewrite_table(table):
        return {key: rewrite_dependency(crate_dir, key, spec, versions) for key, spec in table.items()}

    for section in ("dependencies", "build-dependencies"):
        if section in manifest:
            manifest[section] = rewrite_table(manifest[section])
    # Published crates are libraries. Ladybird's unit tests need the full checkout.
    manifest.pop("dev-dependencies", None)
    manifest.pop("bench", None)
    vendor_workspace = tomllib.loads((VENDOR / "Cargo.toml").read_text())
    if manifest.get("lints", {}).get("workspace") is True:
        manifest["lints"] = {
            "rust": vendor_workspace["workspace"]["lints"]["rust"],
            "clippy": vendor_workspace["workspace"]["lints"]["clippy"],
        }
    if "target" in manifest:
        rewritten_targets = {}
        for target, tables in manifest["target"].items():
            rewritten_targets[target] = {}
            for section, deps in tables.items():
                if section == "dev-dependencies":
                    continue
                rewritten_targets[target][section] = rewrite_table(deps)
            if rewritten_targets[target]:
                pass
            else:
                rewritten_targets.pop(target)
        if rewritten_targets:
            manifest["target"] = rewritten_targets
        else:
            manifest.pop("target", None)
    return manifest


def copy_crate_tree(source: Path, destination: Path, original_name: str):
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)

    def ignore(directory, names):
        ignored = []
        for name in names:
            path = Path(directory) / name
            if name in IGNORE_NAMES or (name == "target" and Path(directory) == source):
                ignored.append(name)
            elif name in {"benches", "examples"}:
                ignored.append(name)
            elif name == "tests" and original_name != "libwasm_engine":
                ignored.append(name)
            elif original_name == "libjs_rust" and name in {"macros", "embedding_headers"}:
                ignored.append(name)
            elif path.is_file() and name.endswith(".md") and name != "LICENSE":
                ignored.append(name)
        if Path(directory).name == "tests" and original_name == "libwasm_engine":
            ignored.extend(name for name in names if name != "fixtures")
        return ignored

    shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignore)
    license_src = VENDOR / "LICENSE"
    shutil.copyfile(license_src, destination / "LICENSE")


def replace_once(path: Path, old: str, new: str):
    text = path.read_text()
    if old not in text:
        raise ValueError(f"{path} is missing expected text: {old}")
    path.write_text(text.replace(old, new, 1) if text.count(old) == 1 else text.replace(old, new))


def install_shared_panic(destination: Path):
    assets = destination / "ladybird-assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(VENDOR / "Libraries" / "RustPanic.rs", assets / "RustPanic.rs")
    shutil.copyfile(VENDOR / "Libraries" / "RustDemangle.rs", assets / "RustDemangle.rs")
    lib = destination / "src" / "lib.rs"
    replace_once(lib, '#[path = "../../../RustDemangle.rs"]', '#[path = "../ladybird-assets/RustDemangle.rs"]')
    replace_once(lib, '#[path = "../../../RustPanic.rs"]', '#[path = "../ladybird-assets/RustPanic.rs"]')


def install_engine_assets(destination: Path):
    assets = destination / "ladybird-assets"
    assets.mkdir(exist_ok=True)
    js_src = VENDOR / "Libraries" / "LibJS" / "Runtime" / "JavaScriptImplementations"
    js_dst = assets / "JavaScriptImplementations"
    js_dst.mkdir(exist_ok=True)
    for name in ("AbstractOperations.js", "ArrayConstructor.js", "ArrayPrototype.js"):
        shutil.copyfile(js_src / name, js_dst / name)
    shutil.copyfile(
        VENDOR / "Libraries" / "LibJS" / "Interpreter" / "interpreter.flap",
        assets / "interpreter.flap",
    )
    shutil.copyfile(
        VENDOR / "Libraries" / "LibJS" / "Flap" / "tests" / "interpreter-layout.conf",
        assets / "interpreter-layout.conf",
    )
    intrinsics = destination / "src" / "runtime" / "intrinsics.rs"
    for name in ("AbstractOperations.js", "ArrayConstructor.js", "ArrayPrototype.js"):
        replace_once(
            intrinsics,
            f'include_str!("../../../Runtime/JavaScriptImplementations/{name}")',
            f'include_str!("../../ladybird-assets/JavaScriptImplementations/{name}")',
        )
    build = destination / "build.rs"
    replace_once(
        build,
        '''    let libjs_directory = manifest_directory.join("..");
    let interpreter_source = libjs_directory.join("Interpreter/interpreter.flap");
    let layout_fixture = libjs_directory.join("Flap/tests/interpreter-layout.conf");
''',
        '''    let interpreter_source = manifest_directory.join("ladybird-assets/interpreter.flap");
    let layout_fixture = manifest_directory.join("ladybird-assets/interpreter-layout.conf");
''',
    )


def install_flapc_assets(destination: Path):
    assets = destination / "ladybird-assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(
        VENDOR / "Libraries" / "LibJS" / "Interpreter" / "interpreter.flap",
        assets / "interpreter.flap",
    )
    replace_once(
        destination / "src" / "metadata.rs",
        'include_str!("../../Interpreter/interpreter.flap")',
        'include_str!("../ladybird-assets/interpreter.flap")',
    )


def install_jit_assets(destination: Path):
    assets = destination / "ladybird-assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(
        VENDOR / "Libraries" / "LibJS" / "Interpreter" / "interpreter.flap",
        assets / "interpreter.flap",
    )
    replace_once(
        destination / "build.rs",
        'manifest_dir.join("../../Interpreter/interpreter.flap")',
        'manifest_dir.join("ladybird-assets/interpreter.flap")',
    )


def install_wasm_engine_assets(destination: Path):
    assets = destination / "ladybird-assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(
        VENDOR / "Libraries" / "LibWasm" / "Interpreter" / "interpreter.flap",
        assets / "interpreter.flap",
    )
    shutil.copyfile(
        VENDOR / "Libraries" / "LibWasm" / "Module" / "src" / "abi.rs",
        assets / "wasm_abi.rs",
    )
    build = destination / "build.rs"
    replace_once(build, '#[path = "../Module/src/abi.rs"]', '#[path = "ladybird-assets/wasm_abi.rs"]')
    replace_once(
        build,
        'manifest_directory.join("../Interpreter/interpreter.flap")',
        'manifest_directory.join("ladybird-assets/interpreter.flap")',
    )
    replace_once(
        build,
        'println!("cargo:rerun-if-changed=../Module/src/abi.rs");',
        'println!("cargo:rerun-if-changed=ladybird-assets/wasm_abi.rs");',
    )


def install_wasm_jit_assets(destination: Path):
    assets = destination / "ladybird-assets" / "asm"
    shutil.copytree(VENDOR / "Libraries" / "LibJS" / "JIT" / "Rust" / "src" / "asm", assets)
    replace_once(
        destination / "src" / "lib.rs",
        '#[path = "../../../LibJS/JIT/Rust/src/asm/mod.rs"]',
        '#[path = "../ladybird-assets/asm/mod.rs"]',
    )


def assert_self_contained(crate_dir: Path):
    crate_dir = crate_dir.resolve()
    for path in crate_dir.rglob("*"):
        if not path.is_file() or path.suffix not in {".rs", ".js", ".flap", ".conf"}:
            continue
        text = path.read_text(errors="ignore")
        for pattern in (PATH_ATTR, INCLUDE_MACRO):
            for match in pattern.finditer(text):
                relative = match.group(1)
                if relative.startswith("OUT_DIR") or "OUT_DIR" in relative:
                    continue
                resolved = (path.parent / relative).resolve()
                try:
                    resolved.relative_to(crate_dir)
                except ValueError as error:
                    raise ValueError(f"{path} references file outside the crate: {relative}") from error
                if not resolved.exists():
                    raise ValueError(f"{path} references missing file: {relative}")


def normalize_manifest(text: str) -> str:
    text = VERSION_RE.sub('version = "0.0.0"', text)
    text = re.sub(r'version = "=[^"]+"', 'version = "=0.0.0"', text)
    text = re.sub(r'path = "[^"]+", ', "", text)
    return text


def source_hash(crate_dir: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in crate_dir.rglob("*") if p.is_file()):
        relative = path.relative_to(crate_dir).as_posix()
        digest.update(relative.encode())
        data = path.read_bytes()
        if path.name == "Cargo.toml":
            data = normalize_manifest(data.decode()).encode()
        digest.update(data)
    return digest.hexdigest()


def stage_libjs_sys(destination: Path, versions: dict):
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    include = [
        "Cargo.toml",
        "Cargo.lock",
        "LICENSE",
        "README.md",
        "THIRD_PARTY_NOTICES.md",
        "artifacts.lock.json",
        "engine.lock.json",
        "crates.lock.json",
        "build.rs",
        "rust-toolchain.toml",
        "src",
        "native",
        "scripts",
        ".cargo",
    ]
    for name in include:
        source = ROOT / name
        target = destination / name
        if source.is_dir():
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        elif source.exists():
            shutil.copyfile(source, target)
    lockfile = destination / "Cargo.lock"
    if lockfile.exists():
        lockfile.unlink()

    manifest = tomllib.loads((ROOT / "Cargo.toml").read_text())
    package = dict(manifest["package"])
    package["version"] = versions["libjs-sys"]
    package["publish"] = ["crates-io"]
    package["license"] = "MIT AND BSD-2-Clause"
    manifest["package"] = package
    manifest["exclude"] = [
        "smoke",
        "third_party",
        "vendor",
        "dist",
        "target",
        ".github",
    ]
    original_dirs = {
        "ak": VENDOR / CRATE_DIRS["ak"],
        "libjs_rust": VENDOR / CRATE_DIRS["libjs_rust"],
        "libgc_rust": VENDOR / CRATE_DIRS["libgc_rust"],
        "libtextcodec_rust": VENDOR / CRATE_DIRS["libtextcodec_rust"],
        "libunicode_rust": VENDOR / CRATE_DIRS["libunicode_rust"],
        "libregex_rust": VENDOR / CRATE_DIRS["libregex_rust"],
        "libregex_compiler": VENDOR / CRATE_DIRS["libregex_compiler"],
        "libwasm_engine": VENDOR / CRATE_DIRS["libwasm_engine"],
    }
    rewritten = {}
    for key, spec in manifest["dependencies"].items():
        original = original_name_for_dir(original_dirs[key])
        package_name = PACKAGES[original]
        item = {k: v for k, v in spec.items() if k != "path"}
        item["path"] = f"../{package_name}"
        item["version"] = f"={versions[package_name]}"
        item["package"] = package_name
        rewritten[key] = item
    manifest["dependencies"] = rewritten
    write_libjs_manifest(destination / "Cargo.toml", versions)


def write_libjs_manifest(path: Path, versions: dict):
    # Keep libjs-sys's hand-written layout readable; only packaging fields change.
    text = (ROOT / "Cargo.toml").read_text()
    text = VERSION_RE.sub(f'version = "{versions["libjs-sys"]}"', text, count=1)
    text = text.replace('license = "MIT"', 'license = "MIT AND BSD-2-Clause"', 1)
    text = text.replace("publish = false", 'publish = ["crates-io"]', 1)
    text = text.replace('[workspace]\nexclude = ["smoke", "third_party", "vendor/ladybird"]\n\n', "", 1)
    if 'exclude = ["smoke", "third_party", "vendor", "dist", "target", ".github"]' not in text:
        text = text.replace(
            'publish = ["crates-io"]\n',
            'publish = ["crates-io"]\n'
            'exclude = ["smoke", "third_party", "vendor", "dist", "target", ".github"]\n',
            1,
        )
    replacements = {
        'ak = { path = "vendor/ladybird/AK/Rust" }':
            f'ak = {{ path = "../libjs-sys-ak", version = "={versions["libjs-sys-ak"]}", package = "libjs-sys-ak" }}',
        'libjs_rust = { path = "vendor/ladybird/Libraries/LibJS/Rust", optional = true }':
            f'libjs_rust = {{ path = "../libjs-sys-engine", version = "={versions["libjs-sys-engine"]}", package = "libjs-sys-engine", optional = true }}',
        'libgc_rust = { path = "vendor/ladybird/Libraries/LibGC/Rust", optional = true }':
            f'libgc_rust = {{ path = "../libjs-sys-libgc", version = "={versions["libjs-sys-libgc"]}", package = "libjs-sys-libgc", optional = true }}',
        'libtextcodec_rust = { path = "vendor/ladybird/Libraries/LibTextCodec/Rust", optional = true }':
            f'libtextcodec_rust = {{ path = "../libjs-sys-textcodec", version = "={versions["libjs-sys-textcodec"]}", package = "libjs-sys-textcodec", optional = true }}',
        'libunicode_rust = { path = "vendor/ladybird/Libraries/LibUnicode/Rust", features = ["idna"], optional = true }':
            f'libunicode_rust = {{ path = "../libjs-sys-unicode", version = "={versions["libjs-sys-unicode"]}", package = "libjs-sys-unicode", features = ["idna"], optional = true }}',
        'libregex_rust = { path = "vendor/ladybird/Libraries/LibRegex/Rust", optional = true }':
            f'libregex_rust = {{ path = "../libjs-sys-regex", version = "={versions["libjs-sys-regex"]}", package = "libjs-sys-regex", optional = true }}',
        'libregex_compiler = { path = "vendor/ladybird/Libraries/LibRegex/Compiler/Rust", optional = true }':
            f'libregex_compiler = {{ path = "../libjs-sys-regex-compiler", version = "={versions["libjs-sys-regex-compiler"]}", package = "libjs-sys-regex-compiler", optional = true }}',
        'libwasm_engine = { path = "vendor/ladybird/Libraries/LibWasm/Engine", features = ["libgc"], optional = true }':
            f'libwasm_engine = {{ path = "../libjs-sys-wasm", version = "={versions["libjs-sys-wasm"]}", package = "libjs-sys-wasm", features = ["libgc"], optional = true }}',
    }
    for old, new in replacements.items():
        if old not in text:
            raise ValueError(f"libjs-sys Cargo.toml is missing {old}")
        text = text.replace(old, new, 1)
    path.write_text(text)


def write_workspace(stage: Path, members: list[str]):
    vendor_workspace = tomllib.loads((VENDOR / "Cargo.toml").read_text())
    lines = [
        "[workspace]",
        "members = [",
        *[f'    "{member}",' for member in members],
        "]",
        'resolver = "2"',
        "",
        "[workspace.lints.rust]",
        'unexpected_cfgs = { level = "deny", check-cfg = ["cfg(ladybird_gc_lints)"] }',
        "",
        "[workspace.lints.clippy]",
    ]
    for key, value in vendor_workspace["workspace"]["lints"]["clippy"].items():
        lines.append(f"{key} = {toml_value(value)}")
    lines.extend([
        "",
        "[profile.dev.package.libjs-sys-flapc]",
        "opt-level = 3",
        "",
        "[profile.release.package.libjs-sys-flapc]",
        "opt-level = 3",
        "",
    ])
    (stage / "Cargo.toml").write_text("\n".join(lines))


def current_versions(lock=None):
    lock = lock or load_lock()
    return {name: data["version"] for name, data in lock["crates"].items()}


def stage(versions=None):
    versions = versions or current_versions()
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    members = []
    for original, relative in CRATE_DIRS.items():
        package = PACKAGES[original]
        destination = STAGE / package
        copy_crate_tree(VENDOR / relative, destination, original)
        if original in SHARED_PANIC:
            install_shared_panic(destination)
        if original == "libjs_rust":
            install_engine_assets(destination)
        elif original == "flapc":
            install_flapc_assets(destination)
        elif original == "libjs_jit":
            install_jit_assets(destination)
        elif original == "libwasm_engine":
            install_wasm_engine_assets(destination)
        elif original == "libwasm_jit":
            install_wasm_jit_assets(destination)
        write_manifest(destination / "Cargo.toml", rewrite_manifest(original, versions))
        assert_self_contained(destination)
        members.append(package)
    stage_libjs_sys(STAGE / "libjs-sys", versions)
    members.append("libjs-sys")
    write_workspace(STAGE, members)
    return STAGE


def planned_versions(lock=None, bump=True):
    lock = json.loads(json.dumps(lock or load_lock()))
    versions = current_versions(lock)
    # Stage with placeholder versions so source hashes ignore version churn.
    placeholder = {name: "0.0.0" for name in versions}
    stage(placeholder)
    hashes = {}
    for original, package in PACKAGES.items():
        hashes[package] = source_hash(STAGE / package)
    hashes["libjs-sys"] = source_hash(STAGE / "libjs-sys")

    changed = set()
    for package, digest in hashes.items():
        recorded = lock["crates"][package]
        if bump and recorded.get("source") and recorded["source"] != digest:
            recorded["version"] = bump_patch(recorded["version"])
            changed.add(package)
        recorded["source"] = digest

    # Exact dependency pins mean a bumped dependency republishes its dependents.
    dependents = {package: set() for package in hashes}
    for original, package in PACKAGES.items():
        for dep in dependency_packages(original):
            if dep in PACKAGES:
                dependents[PACKAGES[dep]].add(package)
        dependents[package].add("libjs-sys")
    queue = list(changed)
    while bump and queue:
        package = queue.pop()
        for child in dependents[package]:
            if child not in changed and lock["crates"][child].get("source"):
                lock["crates"][child]["version"] = bump_patch(lock["crates"][child]["version"])
                changed.add(child)
                queue.append(child)
    lock["ladybird"] = json.loads((ROOT / "engine.lock.json").read_text())["ladybird"]
    return lock, hashes


def prepare(write=True, bump=False):
    lock, hashes = planned_versions(bump=bump)
    versions = current_versions(lock)
    stage(versions)
    # Recompute hashes after real versions are written; version fields are stripped.
    for package in hashes:
        lock["crates"][package]["source"] = source_hash(
            STAGE / ("libjs-sys" if package == "libjs-sys" else package)
        )
    if write:
        dump_lock(lock)
        cargo_toml = ROOT / "Cargo.toml"
        text = cargo_toml.read_text()
        cargo_toml.write_text(VERSION_RE.sub(f'version = "{versions["libjs-sys"]}"', text, count=1))
    return lock


def unpublished_local_dependencies(package):
    if package == "libjs-sys":
        manifest = tomllib.loads((STAGE / "libjs-sys" / "Cargo.toml").read_text())
    else:
        manifest = tomllib.loads((STAGE / package / "Cargo.toml").read_text())
    needed = []
    for table in iter_dep_tables(manifest):
        for spec in table.values():
            if isinstance(spec, dict) and spec.get("package") in load_lock()["crates"]:
                needed.append(spec["package"])
            elif isinstance(spec, dict) and "package" in spec and spec["package"].startswith("libjs-sys-"):
                needed.append(spec["package"])
    missing = []
    lock = load_lock()
    for dependency in needed:
        version = lock["crates"][dependency]["version"]
        if published_version(dependency, version) is None:
            missing.append(dependency)
    return missing


def write_local_crate(package, env):
    lock = load_lock()
    version = lock["crates"][package]["version"]
    source = STAGE / package
    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    destination = PACKAGE_DIR / f"{package}-{version}.crate"
    with tarfile.open(destination, "w:gz") as archive:
        for path in sorted(p for p in source.rglob("*") if p.is_file()):
            archive.add(path, arcname=f"{package}-{version}/{path.relative_to(source).as_posix()}")
    return destination


def package_all():
    prepare(write=True)
    PACKAGE_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(ROOT / "target" / "crate-build")
    archive = ROOT / "dist" / "aarch64-apple-darwin.tar.gz"
    if archive.exists():
        env.setdefault("LIBJS_ARCHIVE", str(archive.resolve()))
        env.setdefault("LIBJS_ARCHIVE_SHA256", sha256_file(archive))
        env.setdefault("LIBJS_OFFLINE", "1")
    for package in publication_order():
        command = [
            "cargo", "package", "--manifest-path", str(STAGE / "Cargo.toml"),
            "-p", package, "--allow-dirty",
        ]
        missing = unpublished_local_dependencies(package)
        if missing:
            # cargo package refuses unpublished registry dependencies, even with
            # --no-verify. Pack the staged sources so they can still be compiled
            # independently before the first crates.io publication.
            print(f"{package}: creating a local crate archive; unpublished deps: {', '.join(missing)}")
            write_local_crate(package, env)
            continue
        subprocess.run(command, check=True, env=env, cwd=STAGE)
    # cargo package writes into the workspace target dir by default when using --manifest-path.
    built = Path(env["CARGO_TARGET_DIR"]) / "package"
    if not built.exists():
        built = STAGE / "target" / "package"
    for crate in built.glob("*.crate"):
        shutil.copyfile(crate, PACKAGE_DIR / crate.name)
    return sorted(PACKAGE_DIR.glob("*.crate"))


def fetch(url):
    request = Request(url, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    with urlopen(request, timeout=60) as response:
        return response.read()


def published_version(package, version):
    try:
        return json.loads(fetch(f"https://crates.io/api/v1/crates/{package}/{version}"))
    except HTTPError as error:
        if error.code == 404:
            return None
        raise


def crate_source_hash_from_archive(archive_bytes: bytes, package: str, version: str) -> str:
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        prefix = f"{package}-{version}/"
        digest = hashlib.sha256()
        members = []
        for member in archive.getmembers():
            if not member.isfile():
                continue
            name = member.name[len(prefix):] if member.name.startswith(prefix) else member.name
            if name in {"Cargo.toml.orig", "Cargo.lock", ".cargo_vcs_info.json"} or name.startswith(".cargo/"):
                continue
            members.append((name, member))
        for name, member in sorted(members):
            digest.update(name.encode())
            data = archive.extractfile(member).read()
            if name == "Cargo.toml":
                data = normalize_manifest(data.decode()).encode()
            digest.update(data)
        return digest.hexdigest()


def needs_publication(package, version, expected_hash):
    data = published_version(package, version)
    if data is None or data.get("version", {}).get("num") != version:
        return True
    archive = fetch(f"https://static.crates.io/crates/{package}/{package}-{version}.crate")
    if sha256_bytes(archive) != data["version"]["checksum"]:
        raise ValueError(f"{package} {version} registry checksum mismatch")
    published_hash = crate_source_hash_from_archive(archive, package, version)
    if published_hash != expected_hash:
        raise ValueError(
            f"{package} {version} is already published with different sources; refusing to skip"
        )
    print(f"{package} {version} is already published with matching sources")
    return False


def crate_index_path(name):
    name = name.lower()
    if len(name) == 1:
        return f"1/{name}"
    if len(name) == 2:
        return f"2/{name}"
    if len(name) == 3:
        return f"3/{name[0]}/{name}"
    return f"{name[:2]}/{name[2:4]}/{name}"


def index_has_version(package, version):
    try:
        body = fetch(f"https://index.crates.io/{crate_index_path(package)}").decode()
    except HTTPError as error:
        if error.code == 404:
            return False
        raise
    for line in body.splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("vers") == version and not entry.get("yanked"):
            return True
    return False


def crate_available(package, version):
    return published_version(package, version) is not None and index_has_version(package, version)


def wait_for_crate(package, version, timeout=600, interval=5):
    deadline = time.time() + timeout
    while True:
        if crate_available(package, version):
            print(f"{package} {version} is available on crates.io")
            return
        if time.time() >= deadline:
            raise TimeoutError(f"{package} {version} did not become available on crates.io")
        print(f"waiting for {package} {version} to appear on crates.io")
        time.sleep(interval)


def workspace_dependency_versions(package, lock):
    packages = {item["name"]: item for item in workspace_distribution_packages(STAGE / "Cargo.toml")}
    needed = []
    for dependency in packages[package]["dependencies"]:
        if dependency.get("kind") == "dev":
            continue
        if dependency["name"] in lock["crates"] and dependency["name"] != package:
            needed.append(dependency["name"])
    return needed


def publish(dry_run=False, wait_timeout=600):
    if not dry_run and not os.environ.get("CARGO_REGISTRY_TOKEN"):
        raise SystemExit(
            "set CARGO_REGISTRY_TOKEN or authenticate with crates.io Trusted Publishing"
        )
    lock = prepare(write=True)
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(ROOT / "target" / "crate-build")
    results = []
    for package in publication_order():
        version = lock["crates"][package]["version"]
        expected = lock["crates"][package]["source"]
        publish_needed = True
        try:
            publish_needed = needs_publication(package, version, expected)
        except HTTPError:
            if not dry_run:
                raise
        if not publish_needed:
            results.append((package, version, "skipped"))
            continue
        missing = unpublished_local_dependencies(package)
        if dry_run and missing:
            print(f"{package} {version}: dry-run skipped until dependencies exist: {', '.join(missing)}")
            results.append((package, version, "packaged"))
            continue
        if not dry_run:
            for dependency in workspace_dependency_versions(package, lock):
                wait_for_crate(
                    dependency,
                    lock["crates"][dependency]["version"],
                    timeout=wait_timeout,
                )
        command = [
            "cargo", "publish", "--manifest-path", str(STAGE / "Cargo.toml"),
            "-p", package, "--allow-dirty",
        ]
        if dry_run:
            command.append("--dry-run")
        try:
            subprocess.run(command, check=True, env=env, cwd=STAGE)
            results.append((package, version, "dry-run" if dry_run else "published"))
        except subprocess.CalledProcessError:
            if dry_run:
                print(f"{package} {version}: dry-run could not resolve unpublished dependencies")
                results.append((package, version, "packaged"))
            else:
                raise
        if not dry_run:
            wait_for_crate(package, version, timeout=wait_timeout)
    return results


def extract_crate(archive: Path, destination: Path):
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(destination, filter="data")


def find_crate_archive(package, version):
    exact = PACKAGE_DIR / f"{package}-{version}.crate"
    if exact.exists():
        return exact
    matches = sorted(
        path for path in PACKAGE_DIR.glob("*.crate")
        if re.fullmatch(re.escape(package) + r"-\d+\.\d+\.\d+\.crate", path.name)
    )
    if not matches:
        raise FileNotFoundError(exact)
    return matches[-1]


def rewrite_extracted_paths(crate_dir: Path, extracted_root: Path):
    manifest = crate_dir / "Cargo.toml"
    text = manifest.read_text()
    def replace(match):
        sibling = extracted_root / match.group(1)
        # Extracted cargo packages are named package-version.
        package = match.group(1)
        candidates = sorted(
            path for path in extracted_root.iterdir()
            if re.fullmatch(re.escape(package) + r"-\d+\.\d+\.\d+", path.name)
        )
        target = candidates[-1] if candidates else sibling
        return f'path = "{target}", '
    text = re.sub(r'path = "\.\./([^"]+)", ', replace, text)
    manifest.write_text(text)


def materialize_packages():
    lock = load_lock()
    work = Path(tempfile.mkdtemp(prefix="libjs-packaged-"))
    extracted = work / "crates"
    extracted.mkdir()
    mapping = {}
    for package, meta in lock["crates"].items():
        archive = find_crate_archive(package, meta["version"])
        extract_crate(archive, extracted)
        matches = sorted(
            path for path in extracted.iterdir()
            if re.fullmatch(re.escape(package) + r"-\d+\.\d+\.\d+", path.name)
        )
        mapping[package] = matches[-1]
    for path in mapping.values():
        rewrite_extracted_paths(path, extracted)
    return work, mapping


def verify_packaged():
    package_all()
    work, mapping = materialize_packages()
    members = list(mapping.values())
    patches = [
        f'{package} = {{ path = "{path}" }}'
        for package, path in mapping.items() if package != "libjs-sys"
    ]
    (work / "Cargo.toml").write_text(
        "[workspace]\nmembers = [\n"
        + "".join(f'    "crates/{path.name}",\n' for path in members)
        + ']\nresolver = "2"\n\n[patch.crates-io]\n'
        + "\n".join(
            f'{package} = {{ path = "crates/{path.name}" }}'
            for package, path in mapping.items() if package != "libjs-sys"
        )
        + "\n\n[profile.dev.package.libjs-sys-flapc]\nopt-level = 3\n"
    )
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(work / "target")
    archive = ROOT / "dist" / "aarch64-apple-darwin.tar.gz"
    if archive.exists():
        env["LIBJS_ARCHIVE"] = str(archive.resolve())
        env["LIBJS_ARCHIVE_SHA256"] = sha256_file(archive)
        env["LIBJS_OFFLINE"] = "1"
    subprocess.run(
        ["cargo", "check", "--manifest-path", str(work / "Cargo.toml"), "--workspace"],
        check=True,
        env=env,
    )
    print(f"Packaged sources compiled independently in {work}")
    return work


def smoke(archive: Path | None):
    prepare(write=True)
    package_all()
    work, mapping = materialize_packages()
    consumer = work / "consumer"
    consumer.mkdir()
    (consumer / "src").mkdir()
    shutil.copyfile(ROOT / "smoke" / "src" / "main.rs", consumer / "src" / "main.rs")
    patches = "\n".join(
        f'{name} = {{ path = "{path}" }}' for name, path in mapping.items() if name != "libjs-sys"
    )
    (consumer / "Cargo.toml").write_text(
        f'''[package]
name = "libjs-packaged-smoke"
version = "0.0.0"
edition = "2024"
publish = false

[workspace]

[dependencies]
libjs-sys = {{ path = "{mapping["libjs-sys"]}" }}

[patch.crates-io]
{patches}

[profile.release.package.libjs-sys-flapc]
opt-level = 3

[profile.dev.package.libjs-sys-flapc]
opt-level = 3
'''
    )
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(work / "target")
    if archive is None:
        archive = ROOT / "dist" / "aarch64-apple-darwin.tar.gz"
    env["LIBJS_ARCHIVE"] = str(archive.resolve())
    env["LIBJS_ARCHIVE_SHA256"] = sha256_file(archive)
    env["LIBJS_OFFLINE"] = "1"
    subprocess.run(["cargo", "run", "--release", "--manifest-path", str(consumer / "Cargo.toml")], check=True, env=env)
    print(f"Packaged smoke test succeeded in {consumer}")
    return consumer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prepare_parser = sub.add_parser("prepare")
    prepare_parser.add_argument("--bump", action="store_true")
    sub.add_parser("package")
    sub.add_parser("verify-packaged")
    publish_parser = sub.add_parser("publish")
    publish_parser.add_argument("--dry-run", action="store_true")
    publish_parser.add_argument("--wait-timeout", type=int, default=600)
    smoke_parser = sub.add_parser("smoke")
    smoke_parser.add_argument("--archive", type=Path)
    sub.add_parser("order")
    args = parser.parse_args()
    if args.command == "prepare":
        lock = prepare(bump=args.bump)
        print(json.dumps({name: data["version"] for name, data in lock["crates"].items()}, indent=2))
    elif args.command == "package":
        for crate in package_all():
            print(crate)
    elif args.command == "verify-packaged":
        verify_packaged()
    elif args.command == "publish":
        for package, version, status in publish(dry_run=args.dry_run, wait_timeout=args.wait_timeout):
            print(f"{package} {version} {status}")
    elif args.command == "smoke":
        smoke(args.archive)
    elif args.command == "order":
        print("\n".join(publication_order()))


if __name__ == "__main__":
    main()
