// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! whisper.cpp through `whisper-rs`: PCM16 16 kHz mono in, text out. One context per meeting, one state per worker.

use super::pipeline::Transcribe;
use std::path::Path;
use whisper_rs::{FullParams, SamplingStrategy, WhisperContext, WhisperContextParameters};

pub struct Engine {
    ctx: WhisperContext,
}

impl Engine {
    pub fn load(path: &Path) -> Result<Engine, String> {
        let p = path.to_str().ok_or("model_path")?;
        let ctx = WhisperContext::new_with_params(p, WhisperContextParameters::default()).map_err(|e| format!("model: {e}"))?;
        Ok(Engine { ctx })
    }

    /// `language`: `None` lets Whisper detect it (meetings are long utterances, detection is reliable).
    pub fn transcriber(self, language: Option<String>) -> Result<Transcribe, String> {
        let mut state = self.ctx.create_state().map_err(|e| format!("state: {e}"))?;
        let threads = std::thread::available_parallelism().map(|n| n.get() / 2).unwrap_or(2).clamp(2, 6) as i32;
        // the context must outlive the state; moving it into the closure keeps both alive for the whole meeting
        let ctx = self.ctx;
        Ok(Box::new(move |pcm: &[u8]| {
            let _keep = &ctx;
            let samples: Vec<f32> = pcm.chunks_exact(2).map(|b| f32::from(i16::from_le_bytes([b[0], b[1]])) / 32768.0).collect();
            let mut p = FullParams::new(SamplingStrategy::Greedy { best_of: 1 });
            p.set_language(language.as_deref());
            p.set_n_threads(threads);
            p.set_translate(false);
            p.set_no_context(true);
            p.set_suppress_blank(true);
            p.set_print_progress(false);
            p.set_print_realtime(false);
            p.set_print_special(false);
            p.set_print_timestamps(false);
            state.full(p, &samples).map_err(|e| format!("whisper: {e}"))?;
            let mut out = String::new();
            for i in 0..state.full_n_segments() {
                if let Some(seg) = state.get_segment(i) {
                    out.push_str(seg.to_str().map_err(|e| format!("segment: {e}"))?);
                }
            }
            Ok(out.trim().to_string())
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Needs a real model: `NEXUS_TEST_WHISPER_MODEL=/path/ggml-*.bin NEXUS_TEST_WAV=/path/16k-mono.wav cargo test -- --ignored`.
    #[test]
    #[ignore]
    fn transcribes_a_real_wav() {
        let (Ok(model), Ok(wav)) = (std::env::var("NEXUS_TEST_WHISPER_MODEL"), std::env::var("NEXUS_TEST_WAV")) else { return };
        let pcm = std::fs::read(wav).unwrap();
        let mut t = Engine::load(std::path::Path::new(&model)).unwrap().transcriber(None).unwrap();
        let started = std::time::Instant::now();
        let text = t(&pcm[44..]).unwrap();
        eprintln!("[{:?}] {text}", started.elapsed());
        assert!(!text.trim().is_empty());
    }
}
