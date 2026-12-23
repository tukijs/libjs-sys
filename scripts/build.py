#!/usr/bin/env python3
"""Fetch a pinned Ladybird revision and compile its native embedding dependencies."""

import argparse
import fnmatch
import re
import hashlib
import inspect
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
import tomllib
from pathlib import Path

LADYBIRD_REMOTE = "https://github.com/LadybirdBrowser/ladybird.git"
LADYBIRD_REVISION = json.loads((Path(__file__).resolve().parents[1] / "artifacts.lock.json").read_text())["ladybird"]
LLVM_REMOTE = "https://github.com/llvm/llvm-project.git"
LLVM_REVISION = "e54169423e7ee5d8b41c2f1b6f7a59000c901ee0"
ICU_VERSION = "78.3"
ICU_URL = (
    "https://github.com/unicode-org/icu/releases/download/release-78.3/icu4c-78.3-sources.tgz"
)
ICU_SHA256 = "3a2e7a47604ba702f345878308e6fefeca612ee895cf4a5f222e7955fabfe0c0"
DIRENT_SHA256 = "de26601714921e855f45c3318ef01ae19a892db3d77d0c9b769a4f5c5f8478a7"
MACOS_DEPLOYMENT_TARGET = "14.4"

# Cargo loads Ladybird's whole workspace manifest, so every member directory must exist,
# even though Tuki builds only LibJS and the crates it depends on.
LADYBIRD_PATHS = [
    "AK",
    "Libraries",
    "Meta",
    "Services",
    "UI",
    "Utilities/wasm",
    "Tests/LibJS/Rust",
    "Tests/LibGC",
    "Tests/LibWasm",
    "Tests/LibIPC",
    "Documentation",
]

# Bump when the native build's inputs change in a way the recorded configuration misses.
NATIVE_BUILD_VERSION = 4

REPOSITORY = Path(__file__).resolve().parents[1]
THIRD_PARTY = REPOSITORY / "third_party"
NATIVE_SOURCE = REPOSITORY / "native"


def run(command, **options):
    print("+", " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], check=True, **options)


def output(command, **options):
    return subprocess.run(
        [str(part) for part in command], check=True, capture_output=True, text=True, **options
    ).stdout.strip()


def git_network(directory, *args):
    """Retry interrupted fetches, including lazy blob downloads during checkout."""
    for attempt in range(3):
        command = ["git", "-C", directory]
        if attempt:
            # A fresh connection using HTTP/1.1 can recover from HTTP/2
            # transport failures. Keep TLS certificate verification enabled.
            command += ["-c", "http.version=HTTP/1.1"]
        command += args
        try:
            run(command, timeout=900)
            return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            if attempt == 2:
                raise
            delay = 5 * (2 ** attempt)
            print(f"Git {args[0]} failed: {error}; retrying in {delay}s "
                  f"({attempt + 2}/3)", flush=True)
            time.sleep(delay)


def checkout(directory, remote, revision, paths):
    """Sparse, shallow checkout of one commit. An existing checkout is verified, not replaced."""

    if directory.is_symlink():
        raise SystemExit(f"Refusing to modify symlink {directory}")

    if (directory / ".git").exists():
        try:
            head = output(["git", "-C", directory, "rev-parse", "HEAD"])
        except subprocess.CalledProcessError:
            # A failed first fetch leaves an initialized repository without HEAD.
            head = None

        if head == revision:
            prepare_workspace(directory, revision, paths)
            return
        if head and output(["git", "-C", directory, "status", "--porcelain"]):
            raise SystemExit(f"Refusing to replace edited sources in {directory}")
    else:
        directory.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "--quiet", directory])
        run(["git", "-C", directory, "remote", "add", "origin", remote])

    # An init + filtered fetch must be configured as a partial clone so Git
    # can fetch the required blobs on demand instead of retrieving the whole tree.
    run(["git", "-C", directory, "config", "--local", "remote.origin.promisor", "true"])
    run(["git", "-C", directory, "config", "--local", "remote.origin.partialclonefilter", "blob:none"])
    if os.name == "nt":
        run(["git", "-C", directory, "config", "--local", "core.longpaths", "true"])

    git_network(directory, "sparse-checkout", "set", *paths)
    git_network(directory, "fetch", "--depth=1", "--filter=blob:none", "origin", revision)
    git_network(directory, "checkout", "--detach", "FETCH_HEAD")

    head = output(["git", "-C", directory, "rev-parse", "HEAD"])

    if head != revision:
        raise SystemExit(f"{directory} is at {head}, expected {revision}")
    prepare_workspace(directory, revision, paths)


def prepare_workspace(directory, revision, paths):
    """Materialize Cargo's declared workspace, including members added upstream."""
    manifest = directory / "Cargo.toml"
    if not manifest.is_file():
        return

    workspace = tomllib.loads(manifest.read_text()).get("workspace", {})
    members = workspace.get("members", [])
    # Use Git's tree so wildcard members also work before their blobs are present.
    manifests = output(["git", "-C", directory, "ls-tree", "-r", "--name-only", revision]).splitlines()
    directories = [name.removesuffix("/Cargo.toml") for name in manifests
                   if name.endswith("/Cargo.toml")]
    selected = sorted({
        path
        for pattern in members
        for path in directories
        if fnmatch.fnmatchcase(path, pattern)
    })
    run(["git", "-C", directory, "sparse-checkout", "set", *paths, *selected])
    missing = [member for member in selected if not (directory / member / "Cargo.toml").is_file()]
    if missing:
        raise SystemExit(f"Incomplete Cargo workspace in {directory}: {missing}")


def fetch_sources():
    checkout(THIRD_PARTY / "ladybird", LADYBIRD_REMOTE, LADYBIRD_REVISION, LADYBIRD_PATHS)
    checkout(THIRD_PARTY / "llvm", LLVM_REMOTE, LLVM_REVISION, ["libc"])

    # AK includes the math headers as <llvm-libc/...>.
    include = THIRD_PARTY / "llvm-include"
    include.mkdir(exist_ok=True)
    link = include / "llvm-libc"

    if not link.exists():
        if os.name == "nt":
            # Junctions do not require Developer Mode or administrator privileges.
            run(["cmd", "/c", "mklink", "/J", link, THIRD_PARTY / "llvm/libc"])
        else:
            link.symlink_to("../llvm/libc", target_is_directory=True)

    if os.name == "nt":
        download(
            "https://raw.githubusercontent.com/tronkko/dirent/1.26/include/dirent.h",
            THIRD_PARTY / "dirent/dirent.h",
            DIRENT_SHA256,
        )


def host_target():
    machine = platform.machine().lower()
    architecture = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}

    if machine not in architecture:
        raise SystemExit(f"Unsupported architecture: {machine}")

    system = platform.system()

    if system == "Darwin":
        return f"{architecture[machine]}-apple-darwin"

    if system == "Linux":
        return f"{architecture[machine]}-unknown-linux-gnu"

    if system == "Windows" and architecture[machine] == "x86_64":
        return "x86_64-pc-windows-msvc"

    raise SystemExit(f"Unsupported host system or architecture: {system} {machine}")


def toolchain(target):
    """Compilers and flags. The CPU baselines match upstream's portable configuration."""

    if target == "x86_64-pc-windows-msvc":
        compiler = os.environ.get("LIBJS_CLANG", "clang-cl")
        # Git for Windows ships a Unix link.exe that cannot link MSVC objects.
        # Put the actual MSVC tools first for both host build scripts and target crates.
        tools_dir = os.environ.get("VCToolsInstallDir")
        linker = Path(tools_dir) / "bin" / "Hostx64" / "x64" / "link.exe" if tools_dir else None
        if linker is None or not linker.is_file():
            raise SystemExit("MSVC linker not found; initialize the x64 Visual Studio developer environment")
        return {
            "CC": compiler, "CXX": compiler,
            "CFLAGS": "-march=x86-64-v2", "CXXFLAGS": "-march=x86-64-v2",
            "PATH": str(linker.parent) + os.pathsep + os.environ.get("PATH", ""),
            "CARGO_TARGET_X86_64_PC_WINDOWS_MSVC_LINKER": str(linker),
        }

    if target.endswith("apple-darwin"):
        cpu = "-mcpu=apple-m1" if target.startswith("aarch64") else "-march=x86-64-v2"
        flags = f"-mmacosx-version-min={MACOS_DEPLOYMENT_TARGET} {cpu}"

        return {"CC": "clang", "CXX": "clang++", "CFLAGS": flags, "CXXFLAGS": flags}

    cpu = "-march=armv8.2-a" if target.startswith("aarch64") else "-march=x86-64-v2"
    compiler = os.environ.get("LIBJS_CLANG", "clang")

    return {
        "CC": compiler,
        "CXX": compiler.replace("clang", "clang++", 1),
        "CFLAGS": cpu,
        "CXXFLAGS": cpu,
    }


def download(url, destination, sha256):
    if not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_suffix(".partial")
        print(f"Downloading {url}", flush=True)

        with urllib.request.urlopen(url) as response, partial.open("wb") as file:
            shutil.copyfileobj(response, file)

        partial.rename(destination)

    digest = hashlib.sha256(destination.read_bytes()).hexdigest()

    if digest != sha256:
        destination.unlink()
        raise SystemExit(f"Checksum mismatch for {url}: {digest}")


def build_icu(root, target, tools, jobs):
    prefix = root / "icu"

    stamp = prefix / "configuration.json"
    key = icu_configuration(configuration(target, tools))
    # Packaging always needs the verified source archive for ICU's license,
    # even when its installed libraries were restored from a separate cache.
    archive = REPOSITORY / "target/libjs-downloads" / f"icu4c-{ICU_VERSION}-sources.tgz"
    download(ICU_URL, archive, ICU_SHA256)
    components = ["icuuc.lib", "icui18n.lib", "icudata.lib"] if target.endswith("windows-msvc") else ["libicuuc.a", "libicui18n.a", "libicudata.a"]
    if stamp.exists() and json.loads(stamp.read_text()) == key and all((prefix / "lib" / name).exists() for name in components):
        return prefix

    windows = target.endswith("windows-msvc")
    source = root / (f"icu-source-{ICU_VERSION}" if windows else "icu-source")
    build = root / (f"icu-build-{ICU_VERSION}" if windows else "icu-build")
    if not windows:
        shutil.rmtree(source, ignore_errors=True)
        shutil.rmtree(build, ignore_errors=True)
    source.mkdir(parents=True, exist_ok=True)
    build.mkdir(parents=True, exist_ok=True)

    extracted = source / ".archive-sha256"
    if not windows or not extracted.exists() or extracted.read_text() != ICU_SHA256:
        with tarfile.open(archive) as file:
            for member in file.getmembers():
                parts = Path(member.name).parts[1:]

                if not parts:
                    continue

                member.name = str(Path(*parts))
                file.extract(member, source, filter="data")
        extracted.write_text(ICU_SHA256)

    if target.endswith("windows-msvc"):
        run([
            "cmake", "-G", "Ninja", "-S", REPOSITORY / "native/icu",
            "-B", build, "-DCMAKE_BUILD_TYPE=Release",
            f"-DICU_SOURCE_DIR={source / 'source'}", f"-DCMAKE_INSTALL_PREFIX={prefix}",
            f"-DCMAKE_C_COMPILER={tools['CC']}", f"-DCMAKE_CXX_COMPILER={tools['CXX']}",
        ], env=os.environ | tools)
        run(["cmake", "--build", build, f"-j{jobs}"], env=os.environ | tools)
        run(["cmake", "--install", build])
        stamp.write_text(json.dumps(key, indent=2) + "\n")
        # Retain sources and Ninja objects so interrupted builds resume incrementally.
        return prefix

    environment = os.environ | tools
    configure = "MacOSX" if target.endswith("apple-darwin") else "Linux"
    run(
        [
            source / "source/runConfigureICU",
            configure,
            f"--prefix={prefix}",
            "--enable-static",
            "--disable-shared",
            "--disable-tests",
            "--disable-samples",
            "--with-data-packaging=static",
        ],
        cwd=build,
        env=environment,
    )
    run(["make", f"-j{jobs}"], cwd=build, env=environment)
    run(["make", "install"], cwd=build, env=environment)

    # Some ICU configurations name static archives libsicu*.a.
    for component in ["i18n", "uc", "data"]:
        alternative = prefix / f"lib/libsicu{component}.a"
        expected = prefix / f"lib/libicu{component}.a"

        if alternative.exists() and not expected.exists():
            expected.symlink_to(alternative.name)

    stamp.write_text(json.dumps(key, indent=2) + "\n")
    shutil.rmtree(source)
    shutil.rmtree(build)

    return prefix


def build_native(root, target, tools, icu, jobs):
    build = root / "build"
    environment = os.environ | tools | {
        "RUSTUP_TOOLCHAIN": rust_toolchain(),
        "CARGO_BUILD_JOBS": str(jobs),
        "CMAKE_BUILD_PARALLEL_LEVEL": str(jobs),
    }
    configure = [
        "cmake",
        "-G",
        "Ninja",
        "-S",
        NATIVE_SOURCE,
        "-B",
        build,
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_PREFIX_PATH={icu}",
        f"-DCMAKE_C_COMPILER={tools['CC']}",
        f"-DCMAKE_CXX_COMPILER={tools['CXX']}",
        f"-DLADYBIRD_SOURCE_DIR={THIRD_PARTY / 'ladybird'}",
        f"-DLLVM_LIBC_INCLUDE_DIR={THIRD_PARTY / 'llvm-include'}",
        f"-DLIBJS_LADYBIRD_REVISION={LADYBIRD_REVISION}",
        f"-DLIBJS_ENGINE_SNAPSHOT={hashlib.sha256((REPOSITORY / 'engine.lock.json').read_bytes()).hexdigest()}",
    ]

    if target.endswith("windows-msvc"):
        configure.append(f"-DDIRENT_INCLUDE_DIR={THIRD_PARTY / 'dirent'}")

    if target.endswith("apple-darwin"):
        configure.append(f"-DCMAKE_OSX_DEPLOYMENT_TARGET={MACOS_DEPLOYMENT_TARGET}")

    run(configure, env=environment)
    # Cargo has its own worker pool. Finish Rust archives before C++ compilation,
    # rather than multiplying Cargo's jobs by concurrent Ninja compiler jobs.
    run(
        ["cmake", "--build", build, "--target", "libgc_rust-build",
         "libunicode_rust-build", "libtextcodec_rust-build", f"-j{jobs}"],
        env=environment,
    )
    run(
        ["cmake", "--build", build, "--target", "libjs_host_loop", "LibGC", "LibUnicode", f"-j{jobs}"],
        env=environment,
    )

    return build


def rust_toolchain():
    text = (REPOSITORY / "rust-toolchain.toml").read_text()

    for line in text.splitlines():
        if line.strip().startswith("channel"):
            return line.split("=", 1)[1].strip().strip('"')

    raise SystemExit("rust-toolchain.toml has no channel")


def icu_configuration(config):
    # The installed ICU libraries do not depend on Ladybird or the Rust toolchain.
    return {name: value for name, value in config.items()
            if name not in {"sources", "ladybird", "rust", "native_recipe", "engine"}}


def configuration(target, tools):
    sources = sorted(
        [path.relative_to(REPOSITORY).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()]
        for path in NATIVE_SOURCE.iterdir()
        if path.is_file()
    )

    return {
        "version": NATIVE_BUILD_VERSION,
        "target": target,
        "ladybird": LADYBIRD_REVISION,
        "engine": hashlib.sha256((REPOSITORY / "engine.lock.json").read_bytes()).hexdigest(),
        "llvm": LLVM_REVISION,
        "icu": ICU_VERSION,
        "icu_sha256": ICU_SHA256,
        "icu_recipe": hashlib.sha256(
            (inspect.getsource(build_icu) + inspect.getsource(download)).encode()
        ).hexdigest(),
        "native_recipe": hashlib.sha256(Path(__file__).with_name("run_build.py").read_bytes()).hexdigest(),
        "rust": rust_toolchain(),
        "compiler": output([tools["CXX"], "--version"]).splitlines()[0],
        "compiler_path": str(Path(shutil.which(tools["CXX"]) or tools["CXX"]).resolve()),
        "macos_sdk": (
            [output(["xcrun", "--sdk", "macosx", "--show-sdk-version"]),
             output(["xcrun", "--sdk", "macosx", "--show-sdk-path"])]
            if target.endswith("apple-darwin") else None
        ),
        "cmake": output(["cmake", "--version"]).splitlines()[0],
        "flags": tools["CXXFLAGS"],
        "windows_sdk": os.environ.get("WindowsSDKVersion") if target.endswith("windows-msvc") else None,
        "msvc_tools": os.environ.get("VCToolsVersion") if target.endswith("windows-msvc") else None,
        "icu_build": hashlib.sha256((REPOSITORY / "native/icu/CMakeLists.txt").read_bytes()).hexdigest(),
        "macos_deployment_target": (
            MACOS_DEPLOYMENT_TARGET if target.endswith("apple-darwin") else None
        ),
        "sources": sources,
    }


def main():
    global LADYBIRD_REVISION
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fetch-only", action="store_true", help="only fetch the pinned sources")
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=4,
                        help="maximum build jobs (1-4, including nested Cargo builds)")
    parser.add_argument("--print-configuration", action="store_true")
    parser.add_argument("--revision", default=LADYBIRD_REVISION, help="full upstream commit SHA")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.revision):
        parser.error("--revision must be a lowercase 40-character commit SHA")
    LADYBIRD_REVISION = args.revision

    if args.fetch_only:
        fetch_sources()
        return

    target = host_target()
    tools = toolchain(target)
    expected = configuration(target, tools)

    if args.print_configuration:
        print(json.dumps(expected, indent=2))
        return

    if target.endswith("windows-msvc") and not os.environ.get("TUKI_BUILD_SUPERVISED"):
        # The dedicated supervisor owns a Windows Job Object before this child
        # starts. The environment marker prevents recursive wrapper execution.
        run([sys.executable, Path(__file__).with_name("run_build.py"),
             sys.executable, Path(__file__).resolve(), *sys.argv[1:]])
        return

    fetch_sources()

    root = Path(os.environ.get("LIBJS_NATIVE_DIR", REPOSITORY / "target/libjs-native")) / target
    stamp = root / "configuration.json"

    inputs = root / "inputs.json"
    source_contents = {
        path.name: path.read_text()
        for path in sorted(NATIVE_SOURCE.iterdir())
        if path.is_file()
    }

    # Restore/check ICU independently before accepting a native cache hit.
    # Cache entries can be evicted separately.
    root.mkdir(parents=True, exist_ok=True)
    icu = build_icu(root, target, tools, args.jobs)

    if (
        (root / "build").is_dir()
        and stamp.exists()
        and json.loads(stamp.read_text()) == expected
        and inputs.exists()
        and json.loads(inputs.read_text()) == source_contents
    ):
        print(f"Native LibJS dependencies are up to date in {root}")
        return

    stamp.unlink(missing_ok=True)
    build_native(root, target, tools, icu, args.jobs)
    inputs.write_text(json.dumps(source_contents, indent=2) + "\n")
    stamp.write_text(json.dumps(expected, indent=2) + "\n")
    print(f"Native LibJS dependencies are ready in {root}")


if __name__ == "__main__":
    sys.exit(main())
