// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Whisper models for local transcription: catalogue, download (resumable, SHA-256 verified) and removal.
//! Files live in `<data-dir>/models/`. A half-downloaded `.part` never counts as installed.

use sha2::{Digest, Sha256};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};

pub struct Model {
    pub id: &'static str,
    pub file: &'static str,
    pub sha256: &'static str,
    pub size: u64,
}

const BASE_URL: &str = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/";

/// Quantised ggml models published by whisper.cpp (hashes are the LFS ones of the repository).
pub const MODELS: &[Model] = &[
    Model { id: "turbo", file: "ggml-large-v3-turbo-q5_0.bin", sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2", size: 574_041_195 },
    Model { id: "small", file: "ggml-small-q5_1.bin", sha256: "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb", size: 190_085_487 },
];

/// Apple Silicon runs the turbo model on the GPU (Metal); everything else gets the small one on the CPU.
pub fn default_id() -> &'static str {
    if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        "turbo"
    } else {
        "small"
    }
}

pub fn find(id: &str) -> Option<&'static Model> {
    MODELS.iter().find(|m| m.id == id)
}

pub fn dir(data_dir: &Path) -> PathBuf {
    data_dir.join("models")
}

pub fn path(data_dir: &Path, m: &Model) -> PathBuf {
    dir(data_dir).join(m.file)
}

pub fn installed(data_dir: &Path, m: &Model) -> bool {
    std::fs::metadata(path(data_dir, m)).map(|f| f.len() == m.size).unwrap_or(false)
}

pub fn remove(data_dir: &Path, m: &Model) {
    let p = path(data_dir, m);
    let _ = std::fs::remove_file(&p);
    let _ = std::fs::remove_file(p.with_extension("part"));
}

fn sha256_file(p: &Path) -> std::io::Result<String> {
    let mut f = std::fs::File::open(p)?;
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
    }
    Ok(h.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

static BUSY: AtomicBool = AtomicBool::new(false);

/// Downloads `m` (resuming a `.part`), verifies the hash and renames it into place. `progress(done, total)`.
pub async fn download(data_dir: &Path, m: &Model, progress: impl Fn(u64, u64)) -> Result<(), String> {
    if BUSY.swap(true, Ordering::SeqCst) {
        return Err("busy".into());
    }
    let r = download_inner(data_dir, m, &progress).await;
    BUSY.store(false, Ordering::SeqCst);
    r
}

async fn download_inner(data_dir: &Path, m: &Model, progress: &impl Fn(u64, u64)) -> Result<(), String> {
    std::fs::create_dir_all(dir(data_dir)).map_err(|e| e.to_string())?;
    let dest = path(data_dir, m);
    let part = dest.with_extension("part");
    let mut have = std::fs::metadata(&part).map(|f| f.len()).unwrap_or(0);
    if have > m.size {
        let _ = std::fs::remove_file(&part);
        have = 0;
    }
    let client = reqwest::Client::new();
    let mut req = client.get(format!("{BASE_URL}{}", m.file));
    if have > 0 {
        req = req.header("Range", format!("bytes={have}-"));
    }
    let mut resp = req.send().await.map_err(|e| format!("download: {e}"))?;
    let status = resp.status().as_u16();
    if status == 200 && have > 0 {
        have = 0; // the server ignored the range: start over
    } else if status != 200 && status != 206 {
        return Err(format!("download: http {status}"));
    }
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(have == 0)
        .append(have > 0)
        .open(&part)
        .map_err(|e| e.to_string())?;
    let mut done = have;
    let mut last = 0u64;
    while let Some(chunk) = resp.chunk().await.map_err(|e| format!("download: {e}"))? {
        f.write_all(&chunk).map_err(|e| e.to_string())?;
        done += chunk.len() as u64;
        if done - last >= 1 << 20 {
            last = done;
            progress(done, m.size);
        }
    }
    f.flush().map_err(|e| e.to_string())?;
    drop(f);
    let part2 = part.clone();
    let hash = tokio::task::spawn_blocking(move || sha256_file(&part2)).await.map_err(|e| e.to_string())?.map_err(|e| e.to_string())?;
    if hash != m.sha256 {
        let _ = std::fs::remove_file(&part);
        return Err("checksum".into());
    }
    std::fs::rename(&part, &dest).map_err(|e| e.to_string())?;
    progress(m.size, m.size);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn catalogue_is_consistent() {
        assert!(find(default_id()).is_some());
        for m in MODELS {
            assert_eq!(m.sha256.len(), 64);
            assert!(m.file.ends_with(".bin") && m.size > 1_000_000);
        }
    }

    #[test]
    fn installed_needs_the_exact_size_and_part_files_do_not_count() {
        let d = tempfile::tempdir().unwrap();
        let m = &Model { id: "t", file: "t.bin", sha256: "", size: 4 };
        std::fs::create_dir_all(dir(d.path())).unwrap();
        assert!(!installed(d.path(), m));
        std::fs::write(path(d.path(), m).with_extension("part"), b"abcd").unwrap();
        assert!(!installed(d.path(), m));
        std::fs::write(path(d.path(), m), b"abc").unwrap();
        assert!(!installed(d.path(), m));
        std::fs::write(path(d.path(), m), b"abcd").unwrap();
        assert!(installed(d.path(), m));
        remove(d.path(), m);
        assert!(!installed(d.path(), m) && !path(d.path(), m).with_extension("part").exists());
    }

    #[test]
    fn sha256_of_a_known_blob() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("a");
        std::fs::write(&p, b"abc").unwrap();
        assert_eq!(sha256_file(&p).unwrap(), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    }
}
