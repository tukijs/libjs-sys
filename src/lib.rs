//! Ladybird engine crates and their matching native dependencies.
pub const LADYBIRD_REVISION: &str = env!("LIBJS_LADYBIRD_REVISION");
/// Identifies the imported engine sources, including the Rust overlay.
pub const ENGINE_SNAPSHOT: &str = env!("LIBJS_ENGINE_SNAPSHOT");

pub use ak;
#[cfg(feature = "engine")]
pub use libgc_rust;
#[cfg(feature = "engine")]
pub use libjs_rust;
#[cfg(feature = "regex")]
pub use libregex_compiler;
#[cfg(feature = "regex")]
pub use libregex_rust;
#[cfg(feature = "engine")]
pub use libtextcodec_rust;
#[cfg(feature = "unicode")]
pub use libunicode_rust;
#[cfg(feature = "wasm")]
pub use libwasm_engine;

pub mod ffi;
