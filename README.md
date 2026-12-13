# libjs-sys

Prebuilt static native libraries for embedding [Ladybird's LibJS](https://github.com/LadybirdBrowser/ladybird) in Rust applications, maintained by the Tuki project.

[![Build and publish](https://github.com/tukijs/libjs-sys/actions/workflows/release.yml/badge.svg)](https://github.com/tukijs/libjs-sys/actions/workflows/release.yml)

This is a build and distribution repository, not a fork of Ladybird. Upstream source is checked out at an exact commit and is not modified. The archives contain the native C++ dependencies of LibJS's Rust API. The Rust engine itself is compiled by the consumer with Cargo from the same upstream revision. There is no Tuki event-loop adapter or precompiled Rust ABI in these releases.

## Installation

You can install `libjs-sys` from crates.io or directly from this repository.

### Install from crates.io

```toml
[dependencies]
libjs-sys = "0.1"
```

### Install from git

```toml
[dependencies]
libjs-sys = { git = "https://github.com/tukijs/libjs-sys", rev = "<reviewed commit>" }
```

The build script defaults to a checksum-pinned release, downloads it once into the Cargo cache, verifies the archive and its manifest, and emits native link instructions. The engine's Rust crates must still be resolved separately from the exact Ladybird revision exposed by `libjs_sys::LADYBIRD_REVISION`. This crate does not supply a VM or install an event loop. Embedders must handle upstream Rust crate build requirements (including `LADYBIRD_LINKS_AK=1` where required) and their own C++ adapter, if any. Cargo build-script metadata exposes `DEP_LIBJS_INCLUDE`, `DEP_LIBJS_LIB`, and `DEP_LIBJS_REVISION` to direct dependents.

The checked-in [`artifacts.lock.json`](artifacts.lock.json) pins an immutable release and the SHA-256 checksum of every supported target. After successful publication, CI verifies the immutable release and commits an updated lockfile to `main` with `[skip ci]`. Unchanged pins are skipped, and retries of older releases cannot replace a newer pin. To pin a particular release manually (including a deliberate rollback), run `python3 scripts/pin.py <exact-tag>` and review the resulting lock file before committing. Normal builds never fetch an unpinned latest release. Public download access requires a public repository or an HTTPS mirror.

| Variable               | Behavior                                                                       |
| ---------------------- | ------------------------------------------------------------------------------ |
| `LIBJS_FROM_SOURCE=1`  | Build native libraries locally (also available as Cargo feature `from-source`) |
| `LIBJS_ARCHIVE`        | Use a local archive for the target                                             |
| `LIBJS_ARCHIVE_SHA256` | Explicit checksum for a local archive; required if unpinned                    |
| `LIBJS_CACHE_DIR`      | Override the default Cargo-home archive cache                                  |
| `LIBJS_MIRROR`         | HTTPS base URL replacing the GitHub releases/download path                     |
| `LIBJS_OFFLINE=1`      | Disable downloads by this build script                                         |
| `LIBJS_PYTHON`         | Python interpreter used for opt-in source builds                               |

The default `link` feature emits the native link directives. Embedders that need to manage final archive order themselves can disable default features and use the `DEP_LIBJS_*` metadata instead.

Source builds are currently host-native only. They need the full native toolchain described below. Prebuilt archives do not require the Python build scripts.

## Downloads

[Releases](https://github.com/tukijs/libjs-sys/releases) are identified by `libjs-<full upstream SHA>-<recipe hash prefix>`. All five targets must build and pass the Rust embedding smoke test before a release is published.

| Target                    | Archive | CPU baseline                              |
| ------------------------- | ------- | ----------------------------------------- |
| aarch64-apple-darwin      | tar.gz  | Apple M1, macOS 14.4+                     |
| x86_64-apple-darwin       | tar.gz  | x86-64-v2, macOS 14.4+                    |
| x86_64-unknown-linux-gnu  | tar.gz  | x86-64-v2, Ubuntu 24.04 build environment |
| aarch64-unknown-linux-gnu | tar.gz  | Armv8.2-A, Ubuntu 24.04 build environment |
| x86_64-pc-windows-msvc    | zip     | x86-64-v2, dynamic MSVC CRT               |

The Linux minimum glibc version has not been independently measured. Windows ARM64 and musl are not covered. All five targets passed native compilation, embedding smoke tests, and archive-loader validation for the initial pinned release.

Every archive includes:

- `lib/`: AK, LibGC, LibCore, LibThreading, LibTextCodec, LibUnicode, mimalloc, zmij, simdutf, and ICU static archives (`.a` or `.lib`).
- `include/`: generated headers, Ladybird headers and native dependency headers. Fetch matching upstream Rust sources separately.
- `licenses/`: upstream license texts and third-party notices.
- `manifest.json`: upstream and recipe identities, target, toolchain configuration, archive link order and SHA-256 hashes of packaged files.

A release also contains `release.json` and `SHA256SUMS`. Pin the exact release and asset checksum in consumers; do not download "latest" at build time. Link against the specified platform system libraries as well. These are static dependencies, not fully statically linked executables.

## Updating upstream

The release workflow (`release.yml`) runs only via `workflow_dispatch` on `main`. Pushes never trigger a native release build or publication. The separate weekly scheduler (`schedule-release.yml`) dispatches the release workflow against Ladybird HEAD every Monday at 02:23 UTC. You can also dispatch it manually from GitHub Actions or with `gh workflow run release.yml --ref main`. Pass `-f revision=<full-sha>` to build an exact upstream commit; an empty revision tracks upstream HEAD. A previously published revision/recipe pair skips native builds and publication, but still checks the lockfile, so a failed pinning job can be retried without rewriting the release. Breaking upstream changes stop the build rather than silently falling back or publishing a partial matrix.

## Push validation

Pushes run `validate.yml` only. This workflow runs Python regression tests, verifies the Cargo package using the existing checksum-pinned Linux archive, and checks the crate without automatic native linking. It does not build new native archives, change the pin or version, create releases, or publish to crates.io. The five-platform native build and smoke-test matrix remains in the dispatch-only release workflow.

## crates.io publishing

The same release workflow publishes `libjs-sys` to crates.io after the complete native release has been verified and pinned. A new pin increments the crate patch version, synchronizes `Cargo.lock` using Cargo, and commits `Cargo.toml`, `Cargo.lock`, and `artifacts.lock.json` together using `[skip ci]`. Both validation and crate publication use `--locked` to reject stale dependency locks. The version number is excluded from the native recipe identity so publication does not cause another native rebuild.

Retries reuse the pinned commit and version. If the version is already published, the workflow verifies that the published crate has the same native pin and skips the upload. Older runs cannot replace a newer pin or publish a changed native recipe.

Configure the [crate's trusted publisher](https://crates.io/crates/libjs-sys/settings) for GitHub Actions with owner `tukijs`, repository `libjs-sys`, workflow filename `release.yml`, and environment `crates-io`. Restrict the GitHub environment to the `main` branch. No long-lived crates.io API token is required.

## Build caching

CI caches checksum-verified downloads, sparse Ladybird and LLVM source checkouts, Cargo downloads, and pip packages. The installed ICU libraries are cached separately from the native build so weekly upstream revision changes can reuse ICU when its configuration is unchanged.

Compiled native and smoke-test outputs use exact, target-specific keys derived from the toolchain, workspace path and build inputs. They never fall back to an older Ladybird revision. Restored ICU installations still require the checksum-verified ICU source archive for license packaging. The smoke executable is relinked on cache hits, and packaging, smoke tests and Cargo archive-loader validation still run before publication. GitHub may evict caches; every build also works without a cache.

## Immutable releases

Publication creates a draft, uploads all five archives and both metadata files, then verifies the exact remote asset names, upload states, sizes and SHA-256 digests. Only after verification does the workflow publish the draft. No assets are uploaded or edited after publication; published tags are skipped on reruns.

A retry can reuse identical draft assets and upload missing files. A mismatched, incomplete or unexpected draft asset stops publication. Inspect the unpublished draft and remove it manually before rebuilding if necessary. Never delete or rewrite a published release to retry a build; a changed recipe generates a new tag.

## Building locally

Install Rust (pinned by rust-toolchain.toml), Python 3.12+, CMake 3.30+, Ninja, Git, and Clang (22 on Linux and Windows). Linux also needs LLD and make. Windows requires the Visual Studio 2022 C++ workload and SDK; use an x64 developer shell. macOS needs Xcode command line tools and make.

```sh
python3 scripts/build.py --revision "$(python3 -c 'import json; print(json.load(open("artifacts.lock.json"))["ladybird"])')"
```

Build output goes to `target/libjs-native/<target>` (or `$TUKI_LIBJS_NATIVE_DIR/<target>`). Use `scripts/package.py --help` to package and run the smoke test. The release workflow supplies the full recipe identity. The default pins originate in [Tuki's native build recipe](https://github.com/tukijs/tuki/tree/main/tools/libjs).

## Support

You can support the maintenance of this repository and its build infrastructure through [Patreon](https://www.patreon.com/twlite) or [Buy Me Momo](https://buymemomo.com/twilight). These contributions support the Tuki project, not upstream Ladybird.

## License

The build scripts and integration code are [MIT](LICENSE). Ladybird is BSD-2-Clause; the binary archives include libraries and data under their respective licenses. See [third-party notices](THIRD_PARTY_NOTICES.md) and each archive's license directory.
