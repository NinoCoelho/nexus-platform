// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! The language of a local transcription: pinned by the user, or detected from the first utterances and then pinned.
//!
//! Whisper detects the language on every call when none is given, but on a short or noisy utterance it guesses wrong
//! (and a wrong guess yields gibberish). So with `auto` the first utterances are transcribed with detection and VOTE;
//! when the vote is clear the language is locked for the rest of the meeting. A language the user chose is never
//! second-guessed.

use std::sync::{Arc, Mutex};

/// Utterances with fewer words than this say little about the language ("ok", "obrigado").
const MIN_WORDS: usize = 3;
/// Agreeing votes needed to lock early.
const LOCK_VOTES: usize = 2;
/// Votes after which the plurality wins even without a clear lead.
const MAX_VOTES: usize = 4;

struct State {
    fixed: Option<String>,
    votes: Vec<String>,
}

pub struct LangCtl(Mutex<State>);

/// A Whisper language code ("pt", "en", "yue"): 2–3 lowercase letters. Anything else is not a language.
pub fn normalize(code: &str) -> Option<String> {
    let c = code.trim().to_lowercase();
    (matches!(c.len(), 2 | 3) && c.chars().all(|ch| ch.is_ascii_lowercase())).then_some(c)
}

impl LangCtl {
    /// `preset`: the language the user set, or `auto` / empty to detect.
    pub fn new(preset: &str) -> Arc<LangCtl> {
        Arc::new(LangCtl(Mutex::new(State { fixed: normalize(preset), votes: Vec::new() })))
    }

    /// The language to give Whisper now: `None` = detect.
    pub fn current(&self) -> Option<String> {
        self.0.lock().unwrap().fixed.clone()
    }

    /// The user picked a language (or `auto` to detect again).
    pub fn set(&self, lang: &str) {
        let mut s = self.0.lock().unwrap();
        s.fixed = normalize(lang);
        s.votes.clear();
    }

    /// One more detection (`code` from Whisper, over `text`). Returns the language the moment it gets locked.
    pub fn observe(&self, code: &str, text: &str) -> Option<String> {
        let code = normalize(code)?;
        if text.split_whitespace().filter(|w| w.chars().any(char::is_alphabetic)).count() < MIN_WORDS {
            return None;
        }
        let mut s = self.0.lock().unwrap();
        if s.fixed.is_some() {
            return None; // locked meanwhile (the user chose, or an earlier call won)
        }
        s.votes.push(code);
        let count = |l: &str| s.votes.iter().filter(|v| *v == l).count();
        let best = s.votes.iter().map(|l| (count(l), l.clone())).max_by_key(|(n, _)| *n)?;
        let runner_up = s.votes.iter().filter(|l| **l != best.1).map(|l| count(l)).max().unwrap_or(0);
        let clear = best.0 >= LOCK_VOTES && best.0 > runner_up;
        if !clear && s.votes.len() < MAX_VOTES {
            return None;
        }
        // no clear lead after MAX_VOTES: the most recent of the leaders
        let top = s.votes.iter().map(|l| count(l)).max().unwrap_or(0);
        let winner = s.votes.iter().rev().find(|l| count(l) == top).cloned()?;
        s.fixed = Some(winner.clone());
        Some(winner)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    const TXT: &str = "bom dia pessoal vamos começar";

    #[test]
    fn a_preset_language_is_never_detected_or_changed_by_votes() {
        let c = LangCtl::new("pt");
        assert_eq!(c.current().as_deref(), Some("pt"));
        assert_eq!(c.observe("en", "this is clearly english text"), None);
        assert_eq!(c.current().as_deref(), Some("pt"));
    }

    #[test]
    fn auto_locks_after_two_agreeing_utterances_and_ignores_tiny_ones() {
        let c = LangCtl::new("auto");
        assert_eq!(c.current(), None);
        assert_eq!(c.observe("en", "ok"), None, "too short to count");
        assert_eq!(c.observe("pt", TXT), None, "one vote is not enough");
        assert_eq!(c.observe("pt", TXT).as_deref(), Some("pt"));
        assert_eq!(c.current().as_deref(), Some("pt"));
        assert_eq!(c.observe("en", "now this is english speech"), None, "locked");
    }

    #[test]
    fn one_wrong_guess_does_not_win_and_a_scattered_vote_resolves_after_four() {
        let c = LangCtl::new("");
        assert_eq!(c.observe("es", TXT), None);
        assert_eq!(c.observe("pt", TXT), None);
        assert_eq!(c.observe("pt", TXT).as_deref(), Some("pt"), "2 against 1");
        let d = LangCtl::new("auto");
        for l in ["pt", "en", "es"] {
            assert_eq!(d.observe(l, TXT), None, "no lead yet");
        }
        assert_eq!(d.observe("fr", TXT).as_deref(), Some("fr"), "four votes, no lead: the most recent");
    }

    #[test]
    fn picking_again_resets_and_bad_codes_are_refused() {
        let c = LangCtl::new("pt");
        c.set("auto");
        assert_eq!(c.current(), None);
        c.set("EN");
        assert_eq!(c.current().as_deref(), Some("en"));
        assert_eq!(normalize("portuguese"), None);
        assert_eq!(normalize("p1"), None);
        assert_eq!(normalize(" yue "), Some("yue".into()));
        assert_eq!(c.observe("zz9", TXT), None);
    }
}
