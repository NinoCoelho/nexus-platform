// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! System audio (what the other participants of a meeting say, as played by Meet/Teams/Zoom) for meeting mode.
//!
//! macOS: ScreenCaptureKit audio-only stream of the main display, 16 kHz mono, this app's own sound excluded (the
//! voice call playback must not echo into the meeting). Needs macOS 13+ and the Screen Recording permission that
//! Point & Chat already asks for. Other systems: not available yet (the meeting then listens to the microphone only).

/// PCM16 little-endian mono at 16 kHz, delivered in chunks of whatever size the system produces.
pub type OnPcm = Box<dyn Fn(Vec<u8>) + Send + Sync + 'static>;

pub const RATE: u32 = 16000;

/// f32 samples (one slice per channel) -> mono PCM16 LE. Channels are averaged; values are clamped.
pub fn to_pcm16(channels: &[&[f32]]) -> Vec<u8> {
    let n = channels.iter().map(|c| c.len()).min().unwrap_or(0);
    let mut out = Vec::with_capacity(n * 2);
    for i in 0..n {
        let mut acc = 0.0f32;
        for c in channels {
            acc += c[i];
        }
        let v = (acc / channels.len() as f32).clamp(-1.0, 1.0);
        let s = if v < 0.0 { (v * 32768.0).round() as i16 } else { (v * 32767.0).round() as i16 };
        out.extend_from_slice(&s.to_le_bytes());
    }
    out
}

#[cfg(target_os = "macos")]
mod imp {
    use super::{to_pcm16, OnPcm, RATE};
    use screencapturekit::prelude::*;

    pub struct SysAudio {
        stream: SCStream,
    }

    struct Handler(OnPcm);

    impl SCStreamOutputTrait for Handler {
        fn did_output_sample_buffer(&self, sample: CMSampleBuffer, output_type: SCStreamOutputType) {
            if !matches!(output_type, SCStreamOutputType::Audio) {
                return;
            }
            let Ok(list) = sample.audio_buffer_list() else { return };
            // planar float32: one buffer per channel
            let chans: Vec<Vec<f32>> = list
                .iter()
                .map(|b| b.data().chunks_exact(4).map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect())
                .collect();
            let refs: Vec<&[f32]> = chans.iter().map(|c| c.as_slice()).collect();
            if refs.is_empty() {
                return;
            }
            let pcm = to_pcm16(&refs);
            if !pcm.is_empty() {
                (self.0)(pcm);
            }
        }
    }

    pub fn start(on_pcm: OnPcm) -> Result<SysAudio, String> {
        let content = SCShareableContent::get().map_err(|e| format!("screen_capture: {e}"))?;
        let display = content.displays().into_iter().next().ok_or("no_display")?;
        let filter = SCContentFilter::create().with_display(&display).with_excluding_windows(&[]).build().map_err(|e| e.to_string())?;
        // Audio only matters: the smallest possible picture keeps the video side of the stream free.
        let config = SCStreamConfiguration::new()
            .with_width(2)
            .with_height(2)
            .with_captures_audio(true)
            .with_excludes_current_process_audio(true)
            .with_sample_rate(RATE as i32)
            .with_channel_count(1);
        let mut stream = SCStream::new(&filter, &config).map_err(|e| e.to_string())?;
        stream.add_output_handler(Handler(on_pcm), SCStreamOutputType::Audio).map_err(|e| e.to_string())?;
        stream.start_capture().map_err(|e| format!("screen_capture: {e}"))?;
        Ok(SysAudio { stream })
    }

    impl SysAudio {
        pub fn stop(self) {
            let _ = self.stream.stop_capture();
        }
    }
}

#[cfg(not(target_os = "macos"))]
mod imp {
    use super::OnPcm;
    pub struct SysAudio;
    pub fn start(_on_pcm: OnPcm) -> Result<SysAudio, String> {
        Err("system_audio_unsupported".into())
    }
    impl SysAudio {
        pub fn stop(self) {}
    }
}

pub use imp::{start, SysAudio};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mono_and_stereo_become_pcm16() {
        let mono = to_pcm16(&[&[0.0, 1.0, -1.0, 0.5]]);
        let v: Vec<i16> = mono.chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]])).collect();
        assert_eq!(v, vec![0, 32767, -32768, 16384]);
        // two channels are averaged; out-of-range input is clamped, not wrapped
        let st = to_pcm16(&[&[1.0, 4.0], &[0.0, 4.0]]);
        let v: Vec<i16> = st.chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]])).collect();
        assert_eq!(v, vec![16384, 32767]);
        assert!(to_pcm16(&[]).is_empty());
    }
}
