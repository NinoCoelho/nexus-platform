fn main() {
    // O tauri-build (context/conf do frontend) só é necessário no build com GUI (feature `gui`);
    // o binário CLI (--no-default-features) não embute frontend. A feature chega ao build
    // script via env (build-deps não veem as features do pacote diretamente).
    if std::env::var_os("CARGO_FEATURE_GUI").is_some() {
        tauri_build::build()
    }
}
