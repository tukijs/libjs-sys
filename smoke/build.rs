use std::{env, path::PathBuf};

fn main() {
    let lib = PathBuf::from(env::var_os("LIBJS_PACKAGE_LIB").expect("LIBJS_PACKAGE_LIB"));
    let support = PathBuf::from(env::var_os("LIBJS_SMOKE_SUPPORT").expect("LIBJS_SMOKE_SUPPORT"));
    println!("cargo:rerun-if-env-changed=LIBJS_PACKAGE_LIB");
    println!("cargo:rerun-if-env-changed=LIBJS_SMOKE_SUPPORT");
    println!("cargo:rustc-link-search=native={}", support.display());
    println!("cargo:rustc-link-search=native={}", lib.display());
    for name in ["libjs_smoke_support", "lagom-gc", "lagom-threading", "lagom-core",
        "lagom-textcodec", "lagom-unicode", "lagom-ak", "mimalloc", "zmij", "simdutf",
        "icui18n", "icuuc", "icudata"] {
        println!("cargo:rustc-link-lib=static:-bundle={name}");
    }
    match env::var("CARGO_CFG_TARGET_OS").unwrap().as_str() {
        "macos" => {
            for name in ["c++", "iconv"] {
                println!("cargo:rustc-link-lib=dylib={name}");
            }
            for framework in ["CoreFoundation", "CoreGraphics", "CoreLocation", "CoreServices", "Foundation", "IOSurface"] {
                println!("cargo:rustc-link-lib=framework={framework}");
            }
        }
        "windows" => {
            for name in ["ntdll", "bcrypt", "dbghelp", "user32", "ws2_32", "iphlpapi", "psapi", "advapi32", "shell32", "ole32"] {
                println!("cargo:rustc-link-lib=dylib={name}");
            }
            // Test the compiler-rt archive that consumers actually receive.
            assert!(lib.join("clang_rt.builtins-x86_64.lib").is_file());
            println!("cargo:rustc-link-lib=static=clang_rt.builtins-x86_64");
        }
        _ => {
            for name in ["stdc++", "m", "dl", "pthread"] {
                println!("cargo:rustc-link-lib=dylib={name}");
            }
        }
    }
}
