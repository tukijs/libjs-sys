use flate2::read::GzDecoder;
use fs2::FileExt;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    env,
    error::Error,
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    path::{Component, Path, PathBuf},
    process::Command,
    time::Duration,
};

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const ARCHIVES: &[&str] = &[
    "libjs_host_loop",
    "lagom-gc",
    "lagom-threading",
    "lagom-core",
    "lagom-textcodec",
    "lagom-unicode",
    "lagom-ak",
    "mimalloc",
    "zmij",
    "simdutf",
    "icui18n",
    "icuuc",
    "icudata",
];
const TARGETS: &[&str] = &[
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
    "x86_64-unknown-linux-gnu",
    "aarch64-unknown-linux-gnu",
    "x86_64-pc-windows-msvc",
];

#[derive(Deserialize)]
struct Pin {
    schema: u32,
    ladybird: String,
    release: Option<String>,
    recipe: Option<String>,
    targets: BTreeMap<String, Asset>,
}

#[derive(Deserialize)]
struct Asset {
    filename: String,
    sha256: String,
}

#[derive(Deserialize)]
struct Manifest {
    schema: u32,
    ladybird: String,
    recipe: String,
    target: String,
    kind: String,
    engine: String,
    link_order: Vec<String>,
    files: BTreeMap<String, String>,
}

fn error<T>(message: impl Into<String>) -> Result<T> {
    Err(message.into().into())
}

fn hex(s: &str, n: usize) -> bool {
    s.len() == n
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn hash(path: &Path) -> Result<String> {
    let mut f = File::open(path)?;
    let mut h = Sha256::new();
    let mut buf = [0; 65536];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(format!("{:x}", h.finalize()))
}

fn flag(name: &str) -> Result<bool> {
    match env::var(name) {
        Err(env::VarError::NotPresent) => Ok(false),
        Ok(v) if v == "0" => Ok(false),
        Ok(v) if v == "1" => Ok(true),
        _ => error(format!("{name} must be 0 or 1")),
    }
}

fn safe_path(name: &str) -> Result<&Path> {
    let path = Path::new(name);
    if name.is_empty()
        || name.contains('\\')
        || name.contains(':')
        || name
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == "..")
        || !path.components().all(|c| matches!(c, Component::Normal(_)))
    {
        return error(format!("unsafe archive path: {name}"));
    }
    Ok(path)
}

fn write_entry(stage: &Path, name: &str, entry: &mut impl Read) -> Result<()> {
    let path = stage.join(safe_path(name)?);
    fs::create_dir_all(path.parent().ok_or("missing parent")?)?;
    let mut file = OpenOptions::new().write(true).create_new(true).open(path)?;
    io::copy(entry, &mut file)?;
    Ok(())
}

fn extract(archive: &Path, stage: &Path, windows: bool) -> Result<()> {
    if windows {
        let mut zip = zip::ZipArchive::new(File::open(archive)?)?;
        for i in 0..zip.len() {
            let mut entry = zip.by_index(i)?;
            let name = entry.name().trim_end_matches('/').to_owned();
            if entry.unix_mode().is_some_and(|m| m & 0o170000 == 0o120000) {
                return error("archive symlinks are forbidden");
            }
            if entry.is_dir() {
                fs::create_dir_all(stage.join(safe_path(&name)?))?;
            } else {
                write_entry(stage, &name, &mut entry)?;
            }
        }
    } else {
        let mut tar = tar::Archive::new(GzDecoder::new(File::open(archive)?));
        for entry in tar.entries()? {
            let mut entry = entry?;
            let name = entry
                .path()?
                .to_str()
                .ok_or("non-UTF-8 path")?
                .trim_end_matches('/')
                .to_owned();
            if entry.header().entry_type().is_dir() {
                fs::create_dir_all(stage.join(safe_path(&name)?))?;
            } else if entry.header().entry_type().is_file() {
                write_entry(stage, &name, &mut entry)?;
            } else {
                return error("non-regular tar entry");
            }
        }
    }
    Ok(())
}

fn verify_tree(root: &Path, dir: &Path, m: &Manifest) -> Result<usize> {
    let mut count = 0;
    for entry in fs::read_dir(dir)? {
        let entry = entry?;
        let path = entry.path();
        let kind = entry.file_type()?;
        if kind.is_dir() {
            count += verify_tree(root, &path, m)?;
        } else if kind.is_file() {
            let name = path
                .strip_prefix(root)?
                .to_str()
                .ok_or("non-UTF-8 path")?
                .replace('\\', "/");
            if name == "manifest.json" {
                continue;
            }
            let expected = m
                .files
                .get(&name)
                .ok_or_else(|| format!("unexpected file {name}"))?;
            if !hex(expected, 64) || hash(&path)? != *expected {
                return error(format!("checksum mismatch: {name}"));
            }
            count += 1;
        } else {
            return error("unexpected file type");
        }
    }
    Ok(count)
}

fn verify(root: &Path, target: &str, revision: &str, recipe: Option<&str>) -> Result<()> {
    let m: Manifest = serde_json::from_reader(File::open(root.join("manifest.json"))?)?;
    if m.schema != 1
        || m.target != target
        || m.ladybird != revision
        || m.kind != "native-static-dependencies"
        || m.engine != format!("{:x}", Sha256::digest(include_bytes!("engine.lock.json")))
        || !hex(&m.recipe, 64)
        || recipe.is_some_and(|r| r != m.recipe)
        || m.link_order
            .iter()
            .map(String::as_str)
            .ne(ARCHIVES.iter().copied())
    {
        return error("package manifest does not match revision, target or link order");
    }
    for name in ARCHIVES {
        let filename = if target.ends_with("windows-msvc") {
            format!("{name}.lib")
        } else {
            format!("lib{name}.a")
        };
        if !m.files.contains_key(&format!("lib/{filename}")) {
            return error(format!("missing {filename}"));
        }
    }
    if verify_tree(root, root, &m)? != m.files.len() {
        return error("package is missing files");
    }
    Ok(())
}

fn cache() -> Result<PathBuf> {
    if let Some(p) = env::var_os("LIBJS_CACHE_DIR") {
        return Ok(PathBuf::from(p));
    }
    if let Some(p) = env::var_os("CARGO_HOME") {
        return Ok(PathBuf::from(p).join("libjs-cache"));
    }
    let home = env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" })
        .ok_or("set LIBJS_CACHE_DIR")?;
    Ok(PathBuf::from(home).join(".cargo/libjs-cache"))
}

fn acquire(pin: &Pin, target: &str, out: &Path, offline: bool) -> Result<PathBuf> {
    let pinned = pin.targets.get(target);
    let (archive, expected, recipe) = if let Some(p) = env::var_os("LIBJS_ARCHIVE") {
        let path = PathBuf::from(p).canonicalize()?;
        println!("cargo:rerun-if-changed={}", path.display());
        let (checksum, recipe) = match env::var("LIBJS_ARCHIVE_SHA256") {
            Ok(value) => (value, None),
            Err(env::VarError::NotPresent) => (
                pinned
                    .ok_or("provide LIBJS_ARCHIVE_SHA256 for an unpinned archive")?
                    .sha256
                    .clone(),
                pin.recipe.as_deref(),
            ),
            Err(e) => return Err(e.into()),
        };
        (path, checksum, recipe)
    } else {
        let asset = pinned.ok_or("no published artifact is pinned; use LIBJS_FROM_SOURCE=1 or LIBJS_ARCHIVE with LIBJS_ARCHIVE_SHA256")?;
        let tag = pin.release.as_deref().ok_or("missing release pin")?;
        let recipe = pin.recipe.as_deref().ok_or("missing recipe pin")?;
        let suffix = if target.ends_with("windows-msvc") {
            ".zip"
        } else {
            ".tar.gz"
        };
        if !hex(recipe, 64)
            || tag != format!("libjs-{}-{}", pin.ladybird, &recipe[..12])
            || asset.filename != format!("{target}{suffix}")
            || !hex(&asset.sha256, 64)
        {
            return error("invalid artifact lock");
        }
        let dir = cache()?.join(&asset.sha256);
        fs::create_dir_all(&dir)?;
        let lock = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(dir.join("download.lock"))?;
        lock.lock_exclusive()?;
        let path = dir.join(&asset.filename);
        if path.is_file() && hash(&path)? != asset.sha256 {
            fs::remove_file(&path)?;
        }
        if !path.is_file() {
            if offline {
                return error("archive not cached and offline mode is enabled");
            }
            let mirror = env::var("LIBJS_MIRROR")
                .unwrap_or_else(|_| "https://github.com/tukijs/libjs-sys/releases/download".into());
            if !mirror.starts_with("https://") {
                return error("LIBJS_MIRROR must use HTTPS");
            }
            let url = format!("{}/{tag}/{}", mirror.trim_end_matches('/'), asset.filename);
            let agent = ureq::AgentBuilder::new()
                .timeout_connect(Duration::from_secs(30))
                .timeout_read(Duration::from_secs(120))
                .build();
            let mut temp = tempfile::NamedTempFile::new_in(&dir)?;
            io::copy(&mut agent.get(&url).call()?.into_reader(), &mut temp)?;
            temp.flush()?;
            if hash(temp.path())? != asset.sha256 {
                return error("download checksum mismatch");
            }
            temp.persist(&path)?;
        }
        (path, asset.sha256.clone(), Some(recipe))
    };
    if !hex(&expected, 64) || hash(&archive)? != expected {
        return error("archive checksum mismatch");
    }
    let root = out.join(format!("native-{expected}"));
    // Extract from a verified archive into a fresh directory so a stale or partially
    // extracted tree cannot supply native objects on a subsequent build.
    if root.exists() {
        fs::remove_dir_all(&root)?;
    }
    let staging = tempfile::tempdir_in(out)?;
    extract(&archive, staging.path(), target.ends_with("windows-msvc"))?;
    verify(staging.path(), target, &pin.ladybird, recipe)?;
    fs::rename(staging.path(), &root)?;
    Ok(root)
}

fn copy_tree(from: &Path, to: &Path) -> Result<()> {
    fs::create_dir_all(to)?;
    for entry in fs::read_dir(to)? {
        let entry = entry?;
        if !from.join(entry.file_name()).exists() {
            if entry.file_type()?.is_dir() {
                fs::remove_dir_all(entry.path())?;
            } else {
                fs::remove_file(entry.path())?;
            }
        }
    }
    for entry in fs::read_dir(from)? {
        let entry = entry?;
        let path = to.join(entry.file_name());
        if entry.file_type()?.is_dir() {
            if entry.file_name() != "__pycache__" {
                copy_tree(&entry.path(), &path)?;
            }
        } else if entry.file_type()?.is_file()
            && (!path.is_file() || fs::read(entry.path())? != fs::read(&path)?)
        {
            fs::copy(entry.path(), path)?;
        }
    }
    Ok(())
}

fn source(root: &Path, out: &Path, target: &str, revision: &str) -> Result<PathBuf> {
    if env::var("HOST")? != target {
        return error("native source builds require HOST == TARGET");
    }
    let work = cache()?.join("source").join(target).join(revision);
    fs::create_dir_all(&work)?;
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(work.join("build.lock"))?;
    lock.lock_exclusive()?;
    fs::create_dir_all(&work)?;
    for name in ["native", "scripts"] {
        copy_tree(&root.join(name), &work.join(name))?;
    }
    for name in [
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "rust-toolchain.toml",
        "artifacts.lock.json",
        "engine.lock.json",
    ] {
        fs::copy(root.join(name), work.join(name))?;
    }
    let python = env::var_os("LIBJS_PYTHON").unwrap_or_else(|| {
        if cfg!(windows) {
            "python".into()
        } else {
            "python3".into()
        }
    });
    let native = work.join("target/libjs-native");
    let jobs = env::var("NUM_JOBS")
        .ok()
        .and_then(|n| n.parse::<u32>().ok())
        .unwrap_or(1)
        .clamp(1, 4)
        .to_string();
    for args in [
        vec!["scripts/build.py", "--revision", revision, "--jobs", &jobs],
        vec![
            "scripts/package.py",
            "--revision",
            revision,
            "--target",
            target,
            "--recipe",
            "0000000000000000000000000000000000000000000000000000000000000000",
            "--local-only",
        ],
    ] {
        let result = Command::new(&python)
            .current_dir(&work)
            .env("LIBJS_NATIVE_DIR", &native)
            .env_remove("CARGO_TARGET_DIR")
            .env_remove("CARGO_ENCODED_RUSTFLAGS")
            .args(args)
            .output()?;
        eprintln!("{}", String::from_utf8_lossy(&result.stdout));
        eprintln!("{}", String::from_utf8_lossy(&result.stderr));
        if !result.status.success() {
            return error("native source build or packaging failed");
        }
    }
    let package = work.join("target/package").join(target);
    verify(&package, target, revision, None)?;
    // Keep the shared incremental build locked until this Cargo invocation owns
    // its libraries. Another crate version may rebuild the same upstream revision.
    let private = out.join("source-native");
    copy_tree(&package, &private)?;
    verify(&private, target, revision, None)?;
    Ok(private)
}

fn emit(root: &Path, target: &str, revision: &str) -> Result<()> {
    println!("cargo:rustc-env=LIBJS_LADYBIRD_REVISION={revision}");
    println!(
        "cargo:rustc-env=LIBJS_ENGINE_SNAPSHOT={:x}",
        Sha256::digest(include_bytes!("engine.lock.json"))
    );
    println!("cargo::metadata=revision={revision}");
    println!("cargo::metadata=include={}", root.join("include").display());
    println!("cargo::metadata=lib={}", root.join("lib").display());
    // Some embedding runtimes must emit the bridge and native libraries in one link order.
    if env::var_os("CARGO_FEATURE_LINK").is_none() {
        return Ok(());
    }
    println!(
        "cargo:rustc-link-search=native={}",
        root.join("lib").display()
    );
    for name in ARCHIVES {
        println!("cargo:rustc-link-lib=static:-bundle={name}");
    }
    if target.ends_with("apple-darwin") {
        for name in ["c++", "iconv"] {
            println!("cargo:rustc-link-lib=dylib={name}");
        }
        for name in [
            "CoreFoundation",
            "CoreGraphics",
            "CoreLocation",
            "CoreServices",
            "Foundation",
            "IOSurface",
        ] {
            println!("cargo:rustc-link-lib=framework={name}");
        }
    } else if target.ends_with("windows-msvc") {
        for name in [
            "ntdll", "bcrypt", "dbghelp", "user32", "ws2_32", "iphlpapi", "psapi", "advapi32",
            "shell32", "ole32",
        ] {
            println!("cargo:rustc-link-lib=dylib={name}");
        }
        // The compiler-rt archive is shipped with the packaged native libraries.
        if !root.join("lib/clang_rt.builtins-x86_64.lib").is_file() {
            return error("missing Windows compiler-rt archive");
        }
        println!("cargo:rustc-link-lib=static:-bundle=clang_rt.builtins-x86_64");
    } else {
        for name in ["stdc++", "m", "dl", "pthread"] {
            println!("cargo:rustc-link-lib=dylib={name}");
        }
    }
    Ok(())
}

fn run() -> Result<()> {
    for name in [
        "LIBJS_FROM_SOURCE",
        "LIBJS_ARCHIVE",
        "LIBJS_ARCHIVE_SHA256",
        "LIBJS_CACHE_DIR",
        "LIBJS_MIRROR",
        "LIBJS_OFFLINE",
        "LIBJS_PYTHON",
        "CARGO_HOME",
    ] {
        println!("cargo:rerun-if-env-changed={name}");
    }
    for path in [
        "artifacts.lock.json",
        "scripts",
        "native",
        "rust-toolchain.toml",
    ] {
        println!("cargo:rerun-if-changed={path}");
    }
    let pin: Pin = serde_json::from_str(include_str!("artifacts.lock.json"))?;
    if pin.schema != 1 || !hex(&pin.ladybird, 40) {
        return error("invalid artifacts.lock.json");
    }
    let engine: serde_json::Value = serde_json::from_str(include_str!("engine.lock.json"))?;
    if engine["ladybird"].as_str() != Some(&pin.ladybird) {
        return error("engine sources and native archive pin use different Ladybird revisions");
    }
    let root = PathBuf::from(env::var("CARGO_MANIFEST_DIR")?);
    let vendor = root.join("vendor/ladybird");
    if vendor.is_dir() {
        for (name, expected) in engine["files"]
            .as_object()
            .ok_or("missing engine file hashes")?
        {
            let path = vendor.join(safe_path(name)?);
            println!("cargo:rerun-if-changed={}", path.display());
            if hash(&path)? != expected.as_str().ok_or("invalid engine file hash")? {
                return error(format!(
                    "engine source checksum mismatch: {name}; run scripts/vendor.py"
                ));
            }
        }
    } else {
        // Published crates.io packages compile the namespaced engine crates instead of
        // the vendored checkout. crates.lock.json records that matching snapshot.
        let crates: serde_json::Value = serde_json::from_str(include_str!("crates.lock.json"))?;
        if crates["ladybird"].as_str() != Some(&pin.ladybird) {
            return error(
                "published engine crates and native archive pin use different Ladybird revisions",
            );
        }
        println!("cargo:rerun-if-changed=crates.lock.json");
    }
    println!("cargo:rerun-if-changed=engine.lock.json");
    let target = env::var("TARGET")?;
    if !TARGETS.contains(&target.as_str()) {
        return error(format!("unsupported target {target}"));
    }
    let out = PathBuf::from(env::var_os("OUT_DIR").ok_or("missing OUT_DIR")?);
    let build_source =
        flag("LIBJS_FROM_SOURCE")? || env::var_os("CARGO_FEATURE_FROM_SOURCE").is_some();
    let offline = flag("LIBJS_OFFLINE")?;
    let root = if build_source {
        if offline || env::var_os("LIBJS_ARCHIVE").is_some() {
            return error("source mode conflicts with offline or archive override");
        }
        source(
            &PathBuf::from(env::var("CARGO_MANIFEST_DIR")?),
            &out,
            &target,
            &pin.ladybird,
        )?
    } else {
        acquire(&pin, &target, &out, offline)?
    };
    emit(&root, &target, &pin.ladybird)
}

fn main() {
    if let Err(e) = run() {
        panic!("libjs-sys: {e}");
    }
}
