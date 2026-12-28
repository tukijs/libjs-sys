# libjs-sys

Prebuilt static native libraries for embedding [Ladybird's LibJS](https://github.com/LadybirdBrowser/ladybird) in Rust applications, maintained by the Tuki project.

[![Build and publish](https://github.com/tukijs/libjs-sys/actions/workflows/release.yml/badge.svg)](https://github.com/tukijs/libjs-sys/actions/workflows/release.yml)

`libjs-sys` owns the pinned Ladybird Rust engine, raw FFI bindings, C++ host callback
adapter, native dependencies, and build and link configuration. It can be used without
Tuki. The host supplies scheduling through `libjs_sys::ffi::Callbacks`; Tuki implements
those callbacks with Tokio.

## Installation

Depend on this repository from Git and pin a reviewed commit after its matching
native release is available:

```toml
[dependencies]
libjs-sys = { git = "https://github.com/tukijs/libjs-sys", rev = "<commit>" }
```

During development, a path dependency on this repository also works:

```toml
[dependencies]
libjs-sys = { path = "../libjs-sys" }
```

The vendored upstream Rust crates use path dependencies, so this integrated engine
is consumed from Git rather than crates.io.

Use `libjs_sys::libjs_rust::api` for engine embedding. The `ak`, `libgc_rust`,
`libtextcodec_rust`, `libunicode_rust`, and regex crates are re-exported from the same
source snapshot. Enable `wasm` for `libwasm_engine`. See [smoke](smoke/src/main.rs)
for a standalone VM and callback example.

`artifacts.lock.json` pins the native revision and immutable archive checksums.
`engine.lock.json` records the same revision and hashes the imported Rust sources.
Each archive also records the engine snapshot hash. The loader rejects mismatched
revisions, snapshots, link order, targets, or file checksums.

| Variable | Behavior |
| --- | --- |
| `LIBJS_FROM_SOURCE=1` | Build native dependencies locally, also available as feature `from-source` |
| `LIBJS_ARCHIVE` | Use a local archive for the target |
| `LIBJS_ARCHIVE_SHA256` | Expected checksum, required for an unpublished local archive |
| `LIBJS_CACHE_DIR` | Override the Cargo-home archive and source-build cache |
| `LIBJS_MIRROR` | HTTPS base URL for native archive downloads |
| `LIBJS_OFFLINE=1` | Disable archive downloads |
| `LIBJS_PYTHON` | Python interpreter for source builds |
| `LIBJS_NATIVE_DIR` | Native output directory for the Python build tools |
| `LIBJS_CLANG` | Clang executable override for Linux and Windows source builds |

Prebuilt consumers compile the Rust engine and its generated interpreter assembly
with Cargo and a C toolchain, then link the host adapter from the archive. They need no C++ bridge compiler, ICU installation, Ladybird checkout,
or `LADYBIRD_LINKS_AK` setting. The default `link` feature emits the complete native
link order. Disable it only when supplying equivalent link instructions yourself.
Source builds are host-native and require the toolchain described below.

## Downloads

[Releases](https://github.com/tukijs/libjs-sys/releases) are identified by `libjs-<full upstream SHA>-<recipe hash prefix>`. All five targets must build and pass the Rust embedding smoke test before a release is published.

| Target                    | Archive | CPU baseline                              |
| ------------------------- | ------- | ----------------------------------------- |
| aarch64-apple-darwin      | tar.gz  | Apple M1, macOS 14.4+                     |
| x86_64-apple-darwin       | tar.gz  | x86-64-v2, macOS 14.4+                    |
| x86_64-unknown-linux-gnu  | tar.gz  | x86-64-v2, Ubuntu 24.04 build environment |
| aarch64-unknown-linux-gnu | tar.gz  | Armv8.2-A, Ubuntu 24.04 build environment |
| x86_64-pc-windows-msvc    | zip     | x86-64-v2, dynamic MSVC CRT               |

The Linux minimum glibc version has not been independently measured. Windows ARM64 and musl are not covered. The migrated archive recipe must pass all five targets before publication.

Every archive includes:

- `lib/`: The host callback adapter, AK, LibGC, LibCore, LibThreading, LibTextCodec, LibUnicode, mimalloc, zmij, simdutf, and ICU static archives (`.a` or `.lib`).
- `include/`: generated headers, Ladybird headers and native dependency headers.
- `licenses/`: upstream license texts and third-party notices.
- `manifest.json`: upstream and recipe identities, target, toolchain configuration, archive link order and SHA-256 hashes of packaged files.

A release also contains `release.json` and `SHA256SUMS`. Pin the exact release and asset checksum in consumers; do not download "latest" at build time. Link against the specified platform system libraries as well. These are static dependencies, not fully statically linked executables.

## Updating upstream

Update the Ladybird revision in `artifacts.lock.json`, clear its release, recipe and
target pins, then run:

```sh
python3 scripts/build.py --fetch-only
python3 scripts/vendor.py
python3 scripts/build.py
```

`vendor.py` imports only tracked files from the exact Git tree, applies the tracked
Rust overlay, configures AK to use the supplied native archive, formats the imported
Rust workspace, and records file checksums. It does not copy checkout edits. Review
upstream changes and patch conflicts before building. Source preparation derives
sparse checkout paths from Cargo's workspace members, including newly added members.

The dispatch-only release workflow builds the recorded engine revision. It never
advances to upstream HEAD independently of the Rust sources. Archive publication
still requires all five builds and standalone embedding smoke tests. The weekly
workflow checks that recorded revision rather than selecting a new engine.

## Release order

1. Validate source builds, archive loading, standalone smoke tests, and Tuki locally.
2. Land the engine sources and build recipe in this repository.
3. Build and publish the complete native archive matrix, then pin its checksums.
4. Pin Tuki to the resulting reviewed Git commit and run its platform CI before release.

Automatic crates.io publication is disabled for the integrated engine. The vendored
upstream Rust crates use path dependencies and cannot be uploaded as a single
crates.io package. Do not run `cargo publish` on this source layout.

## CI setup

Consumers can use `tukijs/libjs-sys/.github/actions/setup` pinned to the same Git
commit as their Cargo dependency. The action prepares the compiler and native cache.
When that commit has no published archive for the host, it installs this repository's
pinned CMake and Ninja versions and selects Cargo source mode. It does not publish
archives or dispatch releases.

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

Build output goes to `target/libjs-native/<target>` (or `$LIBJS_NATIVE_DIR/<target>`). Use `scripts/package.py --help` to package and run the smoke test. The release workflow supplies the full recipe identity.

## Support

You can support the maintenance of this repository and its build infrastructure through [Patreon](https://www.patreon.com/twlite) or [Buy Me Momo](https://buymemomo.com/twilight). These contributions support the Tuki project, not upstream Ladybird.

## License

The build scripts and integration code are [MIT](LICENSE). Ladybird is BSD-2-Clause; the binary archives include libraries and data under their respective licenses. See [third-party notices](THIRD_PARTY_NOTICES.md) and each archive's license directory.

## Rust engine overlays

The archives do not contain `libjs_rust`, its interpreter, or its optimizing JIT.
The tracked `native/fast-native.patch` is applied during source import, and its result
is covered by `engine.lock.json`. Consumers use these sources through the crate's
re-exports. A revision or source snapshot mismatch is a build error.

Tuki's primitive fast native calls extend the Rust native-function registry and
`CallNative` lowering. They do not change native C++ structures, headers, archive
contents, link order, or the archive recipe. A snapshot update requires a matching archive manifest even when its native machine
code is unchanged. A change to a shared native layout or native symbol still requires
matching rebuilt archives; a Rust source overlay does not bypass that requirement.

## Debugger embedding

The Rust API reuses LibJS's debugger for breakpoints, stepping, exception pauses,
frame bindings, and direct evaluation in paused frames. Call `Vm::enable_debugging()`
on the owning thread, install a pause callback, and call `continue_execution()`
before that callback returns. Never access a VM from a socket thread.

`Debugger::set_host_poll_callback()` services commands at existing debugger dispatch
boundaries. It is inactive when debugging is disabled and suppresses recursive polls
and pauses during host evaluation. `set_source_callback()` receives the owning VM
and a reference-counted source when an executable is registered. These callbacks
must not disable debugging or retain unrooted GC values.

`add_breakpoint_at_position()` installs a position from
`breakpoint_positions_for_source()` without temporarily sliding a breakpoint into
an outer executable while an inner function is compiled lazily. `breakpoint_entry_positions_for_source()` reports the first emitted position on
each line, so a line breakpoint stops before an initializer calls another function.
`add_breakpoint_at_source_position()` restricts the position to one source, including
evals that share a filename. The existing `add_breakpoint()` API keeps its
position-sliding behavior. Steps across `await` follow the copied frame into its
continuation and skip unrelated tasks.

The native `tuki_heap_census()` and `tuki_heap_graph()` functions send borrowed UTF-8
JSON to a synchronous sink on the owning thread. The census reports real allocator
counts and sizes. Each graph node includes references, root descriptions,
`cell_size` from its allocation block descriptor, `external_size` from its type's
memory callback, and `cell_kind`. Metadata is read immediately after the stabilized
collector walk, without allocating VM cells or collecting again. Allocation stacks
and edge property names are unavailable. Snapshot serialization belongs to the
consumer. Graph addresses identify cells only within that diagnostic capture and
must never become live VM handles.
