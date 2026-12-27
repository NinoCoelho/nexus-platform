// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! On-screen notices: what the gateway says is unread, and which cards are up.
//!
//! The server's inbox is the source of truth. A card is only a view of an unread item: hiding it
//! (timer, dismiss, category turned off) neither reads nor answers anything. Titles and bodies are
//! text written by bots and other people: they are only ever rendered as text.

use crate::config::Notices;
use crate::i18n::{tr, trv, Lang};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::time::{Duration, Instant};

/// Messages leave the screen on their own (they stay unread).
pub const CARD_TTL: Duration = Duration::from_secs(12);
pub const MAX_CARDS: usize = 3;
const MAX_ITEMS: usize = 100;
/// Same cut the server applies to choices: a cut choice can no longer be sent back as an answer.
const CHOICE_CAP: usize = 80;
/// Id of the "N unread" card shown after reconnecting.
pub const SUMMARY_ID: i64 = 0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Category {
    Messages,
    Hitl,
    Failures,
    Alarms,
    Team,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Item {
    pub id: i64,
    pub kind: String,
    pub title: String,
    pub body: String,
    #[serde(rename = "ref")]
    pub target: Value,
    pub created_at: Value,
}

impl Item {
    fn text(&self, key: &str) -> Option<&str> {
        self.target.get(key).and_then(Value::as_str).filter(|s| !s.is_empty())
    }

    pub fn category(&self) -> Category {
        match self.kind.as_str() {
            "bot_message" => Category::Messages,
            "bot_failure" => Category::Failures,
            "hitl" => Category::Hitl,
            "alarm" => Category::Alarms,
            _ => Category::Team,
        }
    }

    fn expired(&self, epoch: f64) -> bool {
        self.target.get("expires_at").and_then(Value::as_f64).is_some_and(|t| t < epoch)
    }

    /// Whether opening it lands on a chat (which marks it read by itself).
    pub fn has_chat(&self) -> bool {
        self.text("session_id").is_some_and(is_id)
    }

    /// The answers a card may offer: (value sent back, button label).
    pub fn answers(&self, lang: Lang) -> Vec<(String, String)> {
        if self.kind != "hitl" {
            return vec![];
        }
        let pair = |v: &str, key: &str| (v.to_string(), tr(lang, key));
        match self.text("form") {
            Some("gate") if self.text("run_id").is_some_and(is_id) => {
                vec![pair("approve", "notices.approve"), pair("reject", "notices.reject")]
            }
            Some("confirm") if self.has_chat() && self.text("request_id").is_some() => {
                vec![pair("yes", "notices.yes"), pair("no", "notices.no")]
            }
            Some("choice") if self.has_chat() && self.text("request_id").is_some() => {
                let list: Vec<&str> = self
                    .target
                    .get("choices")
                    .and_then(Value::as_array)
                    .map(|a| a.iter().filter_map(Value::as_str).collect())
                    .unwrap_or_default();
                if list.iter().any(|c| c.chars().count() >= CHOICE_CAP) {
                    return vec![];
                }
                list.iter().map(|c| (c.to_string(), c.to_string())).collect()
            }
            _ => vec![],
        }
    }

    /// Request that sends `answer` (path, body); None when this item does not offer it.
    pub fn answer_request(&self, answer: &str) -> Option<(String, Value)> {
        if !self.answers(Lang::En).iter().any(|(v, _)| v == answer) {
            return None;
        }
        if self.text("form") == Some("gate") {
            let run = self.text("run_id")?;
            return Some((
                format!("/api/workflows/runs/{run}/resume"),
                json!({"answer": {"ok": answer == "approve"}}),
            ));
        }
        let sid = self.text("session_id")?;
        Some((
            format!("/api/chat/{sid}/respond"),
            json!({"request_id": self.text("request_id")?, "answer": answer}),
        ))
    }

    /// Web address of this item: its chat, or the app when it has none.
    pub fn link(&self, server: &str) -> String {
        let server = server.trim_end_matches('/');
        let Some(sid) = self.text("session_id").filter(|s| is_id(s)) else {
            return format!("{server}/");
        };
        match self.text("request_id").filter(|r| is_id(r)) {
            Some(rid) if self.kind == "hitl" => format!("{server}/#/chat/{sid}?request={rid}"),
            _ => format!("{server}/#/chat/{sid}"),
        }
    }
}

/// Ids go into URL paths: nothing that could change the address.
fn is_id(s: &str) -> bool {
    !s.is_empty() && s.len() <= 128 && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_:".contains(c))
}

pub fn enabled(prefs: &Notices, cat: Category) -> bool {
    prefs.enabled
        && match cat {
            Category::Messages => prefs.messages,
            Category::Hitl => prefs.hitl,
            Category::Failures => prefs.failures,
            Category::Alarms => prefs.alarms,
            Category::Team => prefs.team,
        }
}

struct Card {
    id: i64,
    until: Option<Instant>,
}

#[derive(Debug, Serialize)]
pub struct Answer {
    pub value: String,
    pub label: String,
}

#[derive(Debug, Serialize)]
pub struct CardView {
    pub id: i64,
    pub kind: String,
    pub title: String,
    pub body: String,
    pub answers: Vec<Answer>,
}

#[derive(Debug, Serialize)]
pub struct Screen {
    pub cards: Vec<CardView>,
    pub more: usize,
    pub open_label: String,
    pub dismiss_label: String,
    pub failed_label: String,
}

#[derive(Default)]
pub struct Board {
    items: BTreeMap<i64, Item>,
    unread: u64,
    cards: Vec<Card>,
}

impl Board {
    pub fn unread(&self) -> u64 {
        self.unread
    }

    pub fn get(&self, id: i64) -> Option<Item> {
        self.items.get(&id).cloned()
    }

    /// Newest first.
    pub fn list(&self) -> Vec<Item> {
        self.items.values().rev().cloned().collect()
    }

    /// New connection: the server resends whatever is still unread.
    pub fn reset(&mut self) {
        *self = Board::default();
    }

    pub fn add(&mut self, item: Item, unread: u64, prefs: &Notices, now: Instant) {
        self.unread = unread;
        let (id, cat) = (item.id, item.category());
        if id <= 0 {
            return;
        }
        self.items.insert(id, item);
        while self.items.len() > MAX_ITEMS {
            self.items.pop_first();
        }
        self.cards.retain(|c| c.id != id);
        if enabled(prefs, cat) {
            let stays = matches!(cat, Category::Hitl | Category::Failures | Category::Alarms);
            self.cards.push(Card { id, until: (!stays).then(|| now + CARD_TTL) });
        }
    }

    /// Unread list after connecting: one summary card instead of a wall of them.
    pub fn sync(&mut self, items: Vec<Item>, unread: u64, prefs: &Notices, now: Instant) {
        self.reset();
        self.unread = unread;
        self.items = items.into_iter().filter(|i| i.id > 0).map(|i| (i.id, i)).collect();
        if self.items.values().any(|i| enabled(prefs, i.category())) {
            self.cards.push(Card { id: SUMMARY_ID, until: Some(now + CARD_TTL) });
        }
    }

    /// Read or answered somewhere.
    pub fn remove(&mut self, ids: &[i64], unread: u64) {
        self.unread = unread;
        for id in ids {
            self.items.remove(id);
        }
        self.cards.retain(|c| !ids.contains(&c.id));
        if unread == 0 {
            self.cards.clear();
        }
    }

    /// Takes a card off the screen; the item stays unread.
    pub fn dismiss(&mut self, id: i64) {
        self.cards.retain(|c| c.id != id);
    }

    /// Drops cards whose time is up and approvals that already timed out. True if something left.
    pub fn expire(&mut self, now: Instant, epoch: f64) -> bool {
        let before = self.cards.len() + self.items.len();
        let gone: Vec<i64> = self.items.values().filter(|i| i.expired(epoch)).map(|i| i.id).collect();
        self.unread = self.unread.saturating_sub(gone.len() as u64);
        for id in &gone {
            self.items.remove(id);
        }
        self.cards.retain(|c| !gone.contains(&c.id) && c.until.is_none_or(|t| t > now));
        before != self.cards.len() + self.items.len()
    }

    /// What goes on screen. `can_answer` is false while an agent controls this computer:
    /// it must not be able to click its own approval.
    pub fn screen(&self, prefs: &Notices, lang: Lang, can_answer: bool) -> Screen {
        let mut cards: Vec<CardView> = self
            .cards
            .iter()
            .rev()
            .filter_map(|c| {
                if c.id == SUMMARY_ID {
                    return prefs.enabled.then(|| CardView {
                        id: SUMMARY_ID,
                        kind: "summary".into(),
                        title: trv(lang, "notices.summary", &[("n", &self.unread.to_string())]),
                        body: String::new(),
                        answers: vec![],
                    });
                }
                let item = self.items.get(&c.id).filter(|i| enabled(prefs, i.category()))?;
                Some(CardView {
                    id: item.id,
                    kind: item.kind.clone(),
                    title: item.title.clone(),
                    body: item.body.clone(),
                    answers: if can_answer {
                        item.answers(lang).into_iter().map(|(value, label)| Answer { value, label }).collect()
                    } else {
                        vec![]
                    },
                })
            })
            .collect();
        let more = cards.len().saturating_sub(MAX_CARDS);
        cards.truncate(MAX_CARDS);
        Screen {
            cards,
            more,
            open_label: tr(lang, "notices.open"),
            dismiss_label: tr(lang, "notices.dismiss"),
            failed_label: tr(lang, "notices.failed"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn item(id: i64, kind: &str, target: Value) -> Item {
        Item { id, kind: kind.into(), title: "t".into(), body: "b".into(), target, created_at: Value::Null }
    }

    fn all_on() -> Notices {
        Notices { enabled: true, messages: true, hitl: true, failures: true, alarms: true, team: true, confirms: true }
    }

    #[test]
    fn a_disabled_category_hides_the_card_but_keeps_the_item() {
        let (mut b, now) = (Board::default(), Instant::now());
        let prefs = Notices { failures: false, ..all_on() };
        b.add(item(1, "bot_failure", json!({})), 1, &prefs, now);
        b.add(item(2, "bot_message", json!({})), 2, &prefs, now);
        assert_eq!(b.screen(&prefs, Lang::En, true).cards.len(), 1);
        assert_eq!((b.list().len(), b.unread()), (2, 2));
        let off = Notices { enabled: false, ..all_on() };
        assert!(b.screen(&off, Lang::En, true).cards.is_empty());
    }

    #[test]
    fn messages_leave_the_screen_and_questions_stay() {
        let (mut b, now) = (Board::default(), Instant::now());
        b.add(item(1, "bot_message", json!({})), 1, &all_on(), now);
        b.add(item(2, "hitl", json!({"expires_at": 100.0})), 2, &all_on(), now);
        assert!(b.expire(now + CARD_TTL, 50.0));
        let s = b.screen(&all_on(), Lang::En, true);
        assert_eq!(s.cards.iter().map(|c| c.id).collect::<Vec<_>>(), vec![2]);
        assert_eq!(b.unread(), 2);
        assert!(b.expire(now, 101.0), "a timed out approval is gone");
        assert_eq!((b.list().len(), b.unread()), (1, 1));
    }

    #[test]
    fn only_three_cards_and_reading_elsewhere_removes_them() {
        let (mut b, now) = (Board::default(), Instant::now());
        for i in 1..=5 {
            b.add(item(i, "bot_failure", json!({})), i as u64, &all_on(), now);
        }
        let s = b.screen(&all_on(), Lang::En, true);
        assert_eq!((s.cards.len(), s.more, s.cards[0].id), (3, 2, 5));
        b.remove(&[5, 4, 3], 2);
        assert_eq!(b.screen(&all_on(), Lang::En, true).cards.len(), 2);
        b.sync(vec![item(9, "bot_message", json!({}))], 7, &all_on(), now);
        let s = b.screen(&all_on(), Lang::En, true);
        assert_eq!((s.cards.len(), s.cards[0].id), (1, SUMMARY_ID));
        assert!(s.cards[0].title.contains('7'));
    }

    #[test]
    fn answers_go_to_the_right_endpoint_and_only_offered_ones() {
        let c = item(1, "hitl", json!({"form": "confirm", "session_id": "s1", "request_id": "r1"}));
        let (path, body) = c.answer_request("yes").unwrap();
        assert_eq!((path.as_str(), body["request_id"].as_str()), ("/api/chat/s1/respond", Some("r1")));
        assert!(c.answer_request("maybe").is_none());
        let g = item(2, "hitl", json!({"form": "gate", "run_id": "w-1"}));
        let (path, body) = g.answer_request("reject").unwrap();
        assert_eq!((path.as_str(), &body["answer"]["ok"]), ("/api/workflows/runs/w-1/resume", &json!(false)));
        let form = item(3, "hitl", json!({"form": "form", "session_id": "s1", "request_id": "r1"}));
        assert!(form.answers(Lang::En).is_empty());
        let cut = item(4, "hitl", json!({"form": "choice", "session_id": "s1", "request_id": "r1",
                                         "choices": ["x".repeat(80)]}));
        assert!(cut.answers(Lang::En).is_empty());
        let evil = item(5, "hitl", json!({"form": "gate", "run_id": "../../admin"}));
        assert!(evil.answer_request("approve").is_none());
    }

    #[test]
    fn no_answer_buttons_while_the_computer_is_controlled() {
        let (mut b, now) = (Board::default(), Instant::now());
        b.add(item(1, "hitl", json!({"form": "gate", "run_id": "w1"})), 1, &all_on(), now);
        assert_eq!(b.screen(&all_on(), Lang::En, true).cards[0].answers.len(), 2);
        assert!(b.screen(&all_on(), Lang::En, false).cards[0].answers.is_empty());
    }

    #[test]
    fn links_point_at_the_chat() {
        let m = item(1, "bot_message", json!({"session_id": "abc"}));
        assert_eq!(m.link("https://x.test/"), "https://x.test/#/chat/abc");
        let h = item(2, "hitl", json!({"session_id": "abc", "request_id": "r9"}));
        assert_eq!(h.link("https://x.test"), "https://x.test/#/chat/abc?request=r9");
        assert_eq!(item(3, "alarm", json!({})).link("https://x.test"), "https://x.test/");
        assert_eq!(item(4, "bot_message", json!({"session_id": "a/../b"})).link("https://x.test"), "https://x.test/");
    }
}
