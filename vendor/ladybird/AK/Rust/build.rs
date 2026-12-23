// libjs-sys supplies AK for every consumer, so compiling standalone math symbols
// here would duplicate definitions from the native archives.
fn main() {
    println!("cargo::rustc-check-cfg=cfg(ladybird_links_ak)");
    println!("cargo::rustc-cfg=ladybird_links_ak");
}
