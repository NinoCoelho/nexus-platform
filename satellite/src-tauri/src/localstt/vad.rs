// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Energy-based voice-activity detector: a port of `core/src/platform_core/voice/vad.py::EnergyVad` (same
//! thresholds) plus an optional SOFT CUT: once an utterance is longer than `soft`, the first short pause (`gap`)
//! ends it instead of waiting for the full hangover or the hard cap. Whisper is fast, so what makes text arrive late
//! in a monologue is the wait for the cut, not the recognition. Input is PCM16 little-endian mono; output is whole
//! utterances.

pub struct EnergyVad {
    rate: u32,
    threshold: f64,
    max: usize,
    /// soft cut: past this many bytes the first pause of `gap` bytes ends the utterance (0 = off)
    soft: usize,
    gap: f64,
    hangover: f64,
    min_speech: f64,
    preroll_max: usize,
    preroll: Vec<u8>,
    buf: Vec<u8>,
    speaking: bool,
    voiced: f64,
    quiet: f64,
}

fn rms(pcm: &[u8]) -> f64 {
    let n = pcm.len() / 2;
    if n == 0 {
        return 0.0;
    }
    let sum: f64 = pcm.chunks_exact(2).map(|b| f64::from(i16::from_le_bytes([b[0], b[1]])).powi(2)).sum();
    (sum / n as f64).sqrt()
}

impl EnergyVad {
    /// `max_utterance_ms == 0` means no cap.
    pub fn new(sample_rate: u32, hangover_ms: u32, max_utterance_ms: u32) -> Self {
        let bpm = f64::from(sample_rate) * 2.0 / 1000.0;
        EnergyVad {
            rate: sample_rate,
            threshold: 500.0,
            max: (f64::from(max_utterance_ms) * bpm) as usize,
            soft: 0,
            gap: 0.0,
            hangover: f64::from(hangover_ms) * bpm,
            min_speech: 150.0 * bpm,
            preroll_max: (200.0 * bpm) as usize,
            preroll: vec![],
            buf: vec![],
            speaking: false,
            voiced: 0.0,
            quiet: 0.0,
        }
    }

    /// Past `soft_ms` of speech, a pause of `gap_ms` already ends the utterance.
    pub fn with_soft_cut(mut self, soft_ms: u32, gap_ms: u32) -> Self {
        let bpm = f64::from(self.rate) * 2.0 / 1000.0;
        self.soft = (f64::from(soft_ms) * bpm) as usize;
        self.gap = f64::from(gap_ms) * bpm;
        self
    }

    /// Feeds one chunk; returns the utterances that ended with it (zero or one).
    pub fn feed(&mut self, chunk: &[u8]) -> Option<Vec<u8>> {
        let loud = rms(chunk) >= self.threshold;
        if !self.speaking {
            if loud {
                self.speaking = true;
                self.buf = std::mem::take(&mut self.preroll);
                self.buf.extend_from_slice(chunk);
                self.voiced = chunk.len() as f64;
                self.quiet = 0.0;
            } else {
                self.preroll.extend_from_slice(chunk);
                let over = self.preroll.len().saturating_sub(self.preroll_max);
                self.preroll.drain(..over);
            }
            return None;
        }
        self.buf.extend_from_slice(chunk);
        if self.max > 0 && self.buf.len() >= self.max {
            self.voiced = 0.0;
            self.quiet = 0.0;
            return Some(std::mem::take(&mut self.buf));
        }
        if loud {
            self.voiced += chunk.len() as f64;
            self.quiet = 0.0;
            return None;
        }
        self.quiet += chunk.len() as f64;
        if self.soft > 0 && self.buf.len() >= self.soft && self.quiet >= self.gap && self.quiet < self.hangover && self.voiced >= self.min_speech {
            // a natural pause in a long stretch of speech: send what was said and keep listening for the rest
            self.voiced = 0.0;
            self.quiet = 0.0;
            return Some(std::mem::take(&mut self.buf));
        }
        if self.quiet >= self.hangover {
            self.speaking = false;
            self.preroll.clear();
            let buf = std::mem::take(&mut self.buf);
            if self.voiced >= self.min_speech {
                return Some(buf);
            }
        }
        None
    }

    /// End of stream: whatever was being said still counts.
    pub fn flush(&mut self) -> Option<Vec<u8>> {
        let out = (self.speaking && self.voiced >= self.min_speech).then(|| std::mem::take(&mut self.buf));
        self.speaking = false;
        self.buf.clear();
        self.preroll.clear();
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATE: u32 = 16000;
    fn tone(ms: usize) -> Vec<u8> {
        (0..RATE as usize * ms / 1000).flat_map(|i| (if i % 2 == 1 { 3000i16 } else { -3000 }).to_le_bytes()).collect()
    }
    fn silence(ms: usize) -> Vec<u8> {
        vec![0; RATE as usize * ms / 1000 * 2]
    }
    fn run(vad: &mut EnergyVad, pcm: &[u8]) -> Vec<Vec<u8>> {
        pcm.chunks(RATE as usize * 2 / 50).filter_map(|c| vad.feed(c)).collect()
    }

    #[test]
    fn a_sentence_ends_after_the_hangover() {
        let mut v = EnergyVad::new(RATE, 700, 25000);
        let mut pcm = tone(500);
        pcm.extend(silence(900));
        let got = run(&mut v, &pcm);
        assert_eq!(got.len(), 1);
        assert!(got[0].len() >= tone(500).len());
    }

    #[test]
    fn a_blip_shorter_than_min_speech_is_dropped() {
        let mut v = EnergyVad::new(RATE, 700, 25000);
        let mut pcm = tone(40);
        pcm.extend(silence(1000));
        assert!(run(&mut v, &pcm).is_empty());
    }

    #[test]
    fn a_long_utterance_is_cut_at_its_first_short_pause_and_the_rest_is_kept() {
        let mut v = EnergyVad::new(RATE, 450, 10000).with_soft_cut(2000, 200);
        let mut pcm = tone(2500);
        pcm.extend(silence(250)); // a breath: shorter than the hangover, longer than the gap
        pcm.extend(tone(1500));
        pcm.extend(silence(800));
        let got = run(&mut v, &pcm);
        assert_eq!(got.len(), 2, "cut at the breath, then the tail at the end");
        assert!(got[0].len() >= tone(2500).len() && got[0].len() < tone(3000).len());
        assert!(got[1].len() >= tone(1500).len());
    }

    #[test]
    fn a_short_utterance_never_soft_cuts() {
        let mut v = EnergyVad::new(RATE, 450, 10000).with_soft_cut(2000, 200);
        let mut pcm = tone(800);
        pcm.extend(silence(250));
        pcm.extend(tone(800));
        pcm.extend(silence(800));
        assert_eq!(run(&mut v, &pcm).len(), 1, "one sentence with a breath stays whole");
    }

    #[test]
    fn a_monologue_is_cut_into_bounded_utterances() {
        let mut v = EnergyVad::new(RATE, 700, 2000);
        let got = run(&mut v, &tone(7000));
        assert!(got.len() >= 3);
        assert!(got.iter().all(|u| u.len() <= RATE as usize * 2 * 2 + RATE as usize * 2 / 50));
    }

    #[test]
    fn flush_files_a_sentence_still_being_said() {
        let mut v = EnergyVad::new(RATE, 700, 25000);
        assert!(run(&mut v, &tone(600)).is_empty());
        assert!(v.flush().is_some());
        assert!(v.flush().is_none());
    }
}
