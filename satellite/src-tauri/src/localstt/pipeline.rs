// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Utterance pipeline of a local meeting: per-channel VAD -> bounded queue -> ONE worker running the speech-to-text.
//! Mirrors `core/src/platform_core/meeting/session.py`: the model is the bottleneck, so utterances are transcribed in
//! order, and past `MAX_BACKLOG` the oldest are dropped (live beats complete).

use super::vad::EnergyVad;
use std::collections::VecDeque;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

pub const RATE: u32 = 16000;
pub const MAX_BACKLOG: usize = 24;
/// Pause that ends a sentence, longest utterance, and where a pause already counts as a cut (see `vad.rs`).
const HANGOVER_MS: u32 = 450;
const MAX_UTTERANCE_MS: u32 = 10_000;
const SOFT_AFTER_MS: u32 = 4_000;
const SOFT_GAP_MS: u32 = 200;

fn new_vad() -> EnergyVad {
    EnergyVad::new(RATE, HANGOVER_MS, MAX_UTTERANCE_MS).with_soft_cut(SOFT_AFTER_MS, SOFT_GAP_MS)
}
pub const CH_MIC: u8 = 0;
pub const CH_SYSTEM: u8 = 1;

/// PCM16 mono 16 kHz in, text out.
pub type Transcribe = Box<dyn FnMut(&[u8]) -> Result<String, String> + Send>;
/// `(channel, seconds since the meeting started, text)`.
pub type Emit = Arc<dyn Fn(u8, f64, String) + Send + Sync>;

#[derive(Default)]
struct Queue {
    items: VecDeque<(u8, Vec<u8>, f64)>,
    closed: bool,
    dropped: usize,
}

pub struct Pipeline {
    vad: [Mutex<EnergyVad>; 2],
    q: Arc<(Mutex<Queue>, Condvar)>,
    t0: Instant,
    worker: Mutex<Option<std::thread::JoinHandle<()>>>,
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl Pipeline {
    pub fn start(mut transcribe: Transcribe, emit: Emit) -> Arc<Pipeline> {
        let q: Arc<(Mutex<Queue>, Condvar)> = Arc::default();
        let q2 = q.clone();
        let worker = std::thread::Builder::new()
            .name("local-stt".into())
            .spawn(move || loop {
                let item = {
                    let (m, cv) = &*q2;
                    let mut g = lock(m);
                    loop {
                        if let Some(it) = g.items.pop_front() {
                            break Some(it);
                        }
                        if g.closed {
                            break None;
                        }
                        g = cv.wait(g).unwrap_or_else(|e| e.into_inner());
                    }
                };
                let Some((ch, pcm, at)) = item else { return };
                let started = Instant::now();
                let result = transcribe(&pcm);
                // where a "late" transcript comes from: how long the speech was, how long Whisper took, what waited behind it
                crate::info!(
                    "local stt: {:.1}s of audio in {} ms, {} waiting",
                    pcm.len() as f64 / (2.0 * f64::from(RATE)),
                    started.elapsed().as_millis(),
                    lock(&q2.0).items.len()
                );
                match result {
                    Ok(text) if !text.trim().is_empty() => emit(ch, at, text),
                    Ok(_) => {}
                    // one bad utterance must not end the meeting
                    Err(e) => crate::warn!("local stt failed: {e}"),
                }
            })
            .expect("spawn local-stt");
        Arc::new(Pipeline {
            vad: [Mutex::new(new_vad()), Mutex::new(new_vad())],
            q,
            t0: Instant::now(),
            worker: Mutex::new(Some(worker)),
        })
    }

    fn push(&self, ch: u8, pcm: Vec<u8>) {
        // when the utterance STARTED, not when STT finishes: that is what the transcript shows
        let at = (self.t0.elapsed().as_secs_f64() - pcm.len() as f64 / (2.0 * f64::from(RATE))).max(0.0);
        let (m, cv) = &*self.q;
        let mut g = lock(m);
        if g.items.len() >= MAX_BACKLOG {
            g.items.pop_front();
            g.dropped += 1;
        }
        g.items.push_back((ch, pcm, at));
        cv.notify_one();
    }

    /// One audio frame of a channel (`CH_MIC` | `CH_SYSTEM`).
    pub fn feed(&self, ch: u8, pcm: &[u8]) {
        let Some(vad) = self.vad.get(ch as usize) else { return };
        let done = lock(vad).feed(pcm);
        if let Some(u) = done {
            self.push(ch, u);
        }
    }

    /// Flushes the sentence still being said, lets the worker drain what is queued (up to `wait`) and stops it.
    /// Blocking: call from `spawn_blocking`.
    pub fn finish(&self, wait: Duration) {
        for ch in [CH_MIC, CH_SYSTEM] {
            let tail = lock(&self.vad[ch as usize]).flush();
            if let Some(u) = tail {
                self.push(ch, u);
            }
        }
        {
            let (m, cv) = &*self.q;
            lock(m).closed = true;
            cv.notify_all();
        }
        let Some(h) = lock(&self.worker).take() else { return };
        let end = Instant::now() + wait;
        while !h.is_finished() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(50));
        }
        if h.is_finished() {
            let _ = h.join();
        } else {
            // the model is still busy: drop what is left, the running utterance finishes in the background
            lock(&self.q.0).items.clear();
        }
    }

    pub fn dropped(&self) -> usize {
        lock(&self.q.0).dropped
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(ms: usize) -> Vec<u8> {
        (0..RATE as usize * ms / 1000).flat_map(|i| (if i % 2 == 1 { 3000i16 } else { -3000 }).to_le_bytes()).collect()
    }
    fn silence(ms: usize) -> Vec<u8> {
        vec![0; RATE as usize * ms / 1000 * 2]
    }
    fn feed_all(p: &Pipeline, ch: u8, pcm: &[u8]) {
        for c in pcm.chunks(RATE as usize * 2 / 50) {
            p.feed(ch, c);
        }
    }
    fn collector() -> (Emit, Arc<Mutex<Vec<(u8, f64, String)>>>) {
        let out: Arc<Mutex<Vec<(u8, f64, String)>>> = Arc::default();
        let o2 = out.clone();
        (Arc::new(move |c, at, t| lock(&o2).push((c, at, t))), out)
    }

    #[test]
    fn utterances_come_out_in_order_with_their_channel() {
        let mut n = 0;
        let t: Transcribe = Box::new(move |_| {
            n += 1;
            Ok(format!("fala {n}"))
        });
        let (emit, out) = collector();
        let p = Pipeline::start(t, emit);
        let mut s = tone(500);
        s.extend(silence(900));
        feed_all(&p, CH_MIC, &s);
        feed_all(&p, CH_SYSTEM, &s);
        p.finish(Duration::from_secs(5));
        let got = lock(&out).clone();
        assert_eq!(got.iter().map(|g| (g.0, g.2.as_str())).collect::<Vec<_>>(), vec![(CH_MIC, "fala 1"), (CH_SYSTEM, "fala 2")]);
    }

    #[test]
    fn a_failure_or_an_empty_text_skips_only_that_utterance() {
        let mut n = 0;
        let t: Transcribe = Box::new(move |_| {
            n += 1;
            match n {
                1 => Err("boom".into()),
                2 => Ok("  ".into()),
                _ => Ok("ok".into()),
            }
        });
        let (emit, out) = collector();
        let p = Pipeline::start(t, emit);
        let mut s = tone(500);
        s.extend(silence(900));
        for _ in 0..3 {
            feed_all(&p, CH_MIC, &s);
        }
        p.finish(Duration::from_secs(5));
        assert_eq!(lock(&out).iter().map(|g| g.2.clone()).collect::<Vec<_>>(), vec!["ok"]);
    }

    #[test]
    fn finish_files_the_sentence_still_being_said() {
        let t: Transcribe = Box::new(|_| Ok("final".into()));
        let (emit, out) = collector();
        let p = Pipeline::start(t, emit);
        feed_all(&p, CH_SYSTEM, &tone(600));
        assert!(lock(&out).is_empty());
        p.finish(Duration::from_secs(5));
        assert_eq!(lock(&out).len(), 1);
    }

    #[test]
    fn a_slow_model_drops_the_oldest_past_the_backlog() {
        let gate = Arc::new((Mutex::new(false), Condvar::new()));
        let g2 = gate.clone();
        let t: Transcribe = Box::new(move |_| {
            let (m, cv) = &*g2;
            let mut open = lock(m);
            while !*open {
                open = cv.wait(open).unwrap_or_else(|e| e.into_inner());
            }
            Ok("x".into())
        });
        let (emit, out) = collector();
        let p = Pipeline::start(t, emit);
        let mut s = tone(300);
        s.extend(silence(800));
        for _ in 0..(MAX_BACKLOG + 6) {
            feed_all(&p, CH_MIC, &s);
        }
        assert!(p.dropped() >= 4);
        *lock(&gate.0) = true;
        gate.1.notify_all();
        p.finish(Duration::from_secs(10));
        assert!(lock(&out).len() <= MAX_BACKLOG + 1);
    }
}
