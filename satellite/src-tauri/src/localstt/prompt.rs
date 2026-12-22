// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! The text given to Whisper before each utterance (`initial_prompt`): the names and acronyms of this meeting
//! ("SAP, ERP, Acme, Marta") and the end of the previous sentence. It steers spelling ("SAP", not "USAP") and keeps
//! the style continuous across cuts. It carries no label or sentence of its own: a prompt in one language pulls the
//! transcription toward that language.

use std::sync::{Arc, Mutex};

/// The meeting's vocabulary, filled when the server answers `ready` (after the transcriber was built).
pub type Vocab = Arc<Mutex<String>>;

const MAX_VOCAB: usize = 400;
const PREV_CHARS: usize = 160;

pub fn new_vocab() -> Vocab {
    Arc::new(Mutex::new(String::new()))
}

pub fn set_vocab(v: &Vocab, text: &str) {
    *v.lock().unwrap_or_else(|e| e.into_inner()) = text.trim().chars().take(MAX_VOCAB).collect();
}

/// `vocab` first, the previous sentence's tail last (nearest to what is being decoded). Empty = no prompt.
pub fn build(vocab: &str, prev: &str) -> String {
    let tail = tail(prev, PREV_CHARS);
    match (vocab.trim().is_empty(), tail.is_empty()) {
        (true, true) => String::new(),
        (false, true) => format!("{}.", vocab.trim().trim_end_matches('.')),
        (true, false) => tail,
        (false, false) => format!("{}. {}", vocab.trim().trim_end_matches('.'), tail),
    }
}

/// The last `max` characters, starting at a word boundary.
pub fn tail(text: &str, max: usize) -> String {
    let t = text.trim();
    let n = t.chars().count();
    if n <= max {
        return t.to_string();
    }
    let cut: String = t.chars().skip(n - max).collect();
    match cut.find(char::is_whitespace) {
        Some(i) => cut[i..].trim_start().to_string(),
        None => cut,
    }
}

fn words(s: &str) -> Vec<String> {
    s.split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).map(str::to_lowercase).collect()
}

/// Whisper sometimes answers with its own prompt on silence or noise: two or more words, all of them from the vocabulary.
pub fn is_echo(text: &str, vocab: &str) -> bool {
    let (w, v) = (words(text), words(vocab));
    w.len() >= 2 && !v.is_empty() && w.iter().all(|x| v.contains(x))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_prompt_is_vocabulary_then_the_tail_of_the_last_sentence() {
        assert_eq!(build("", ""), "");
        assert_eq!(build("SAP, ERP", ""), "SAP, ERP.");
        assert_eq!(build("", "olá pessoal"), "olá pessoal");
        assert_eq!(build("SAP, ERP.", "olá pessoal"), "SAP, ERP. olá pessoal");
    }

    #[test]
    fn the_tail_starts_at_a_word_and_never_exceeds_the_limit() {
        let t = "uma frase bem comprida que não cabe inteira no prompt inicial do whisper";
        let tl = tail(t, 30);
        assert!(tl.chars().count() <= 30 && t.ends_with(&tl));
        assert!(!tl.starts_with(char::is_whitespace) && t.contains(&format!(" {tl}")), "no word is cut in half");
        assert_eq!(tail("curta", 30), "curta");
    }

    #[test]
    fn an_answer_made_only_of_the_vocabulary_is_an_echo_not_speech() {
        assert!(is_echo("SAP, ERP e Acme", "SAP, ERP, Acme, e") || is_echo("SAP ERP Acme", "SAP, ERP, Acme"));
        assert!(!is_echo("SAP", "SAP, ERP"), "one word may be real");
        assert!(!is_echo("integração com o SAP", "SAP, ERP"));
        assert!(!is_echo("SAP ERP", ""));
    }

    #[test]
    fn the_vocabulary_handle_is_trimmed_and_capped() {
        let v = new_vocab();
        set_vocab(&v, &format!("  {}  ", "x".repeat(900)));
        assert_eq!(v.lock().unwrap().chars().count(), MAX_VOCAB);
    }
}
