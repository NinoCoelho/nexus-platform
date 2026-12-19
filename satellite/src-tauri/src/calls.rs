// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Idempotência por `call_id` (bridge §6.2): nunca executar duas vezes.

use std::collections::{HashMap, VecDeque};
use std::time::Instant;

const MAX_DONE: usize = 256;

#[derive(Debug, PartialEq)]
pub enum Begin {
    Fresh,
    AlreadyRunning,
    /// Já executou: reenviar o resultado cacheado (frame JSON pronto).
    Cached(String),
}

struct Done {
    frame: String,
    delivered: bool,
    _at: Instant,
}

#[derive(Default)]
pub struct CallTable {
    running: HashMap<String, Instant>,
    done: HashMap<String, Done>,
    order: VecDeque<String>,
}

impl CallTable {
    pub fn begin(&mut self, call_id: &str) -> Begin {
        if let Some(d) = self.done.get(call_id) {
            return Begin::Cached(d.frame.clone());
        }
        if self.running.contains_key(call_id) {
            return Begin::AlreadyRunning;
        }
        self.running.insert(call_id.to_string(), Instant::now());
        Begin::Fresh
    }

    pub fn finish(&mut self, call_id: &str, frame: String, delivered: bool) {
        self.running.remove(call_id);
        if !self.done.contains_key(call_id) {
            self.order.push_back(call_id.to_string());
        }
        self.done.insert(call_id.to_string(), Done { frame, delivered, _at: Instant::now() });
        while self.order.len() > MAX_DONE {
            if let Some(old) = self.order.pop_front() {
                self.done.remove(&old);
            }
        }
    }

    pub fn mark_delivered(&mut self, call_id: &str) {
        if let Some(d) = self.done.get_mut(call_id) {
            d.delivered = true;
        }
    }

    pub fn undelivered(&self) -> Vec<(String, String)> {
        self.order
            .iter()
            .filter_map(|id| self.done.get(id).filter(|d| !d.delivered).map(|d| (id.clone(), d.frame.clone())))
            .collect()
    }

    pub fn running_count(&self) -> usize {
        self.running.len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn second_begin_never_reexecutes() {
        let mut t = CallTable::default();
        assert_eq!(t.begin("c1"), Begin::Fresh);
        assert_eq!(t.begin("c1"), Begin::AlreadyRunning);
        t.finish("c1", "{\"r\":1}".into(), false);
        assert_eq!(t.begin("c1"), Begin::Cached("{\"r\":1}".into()));
        assert_eq!(t.undelivered().len(), 1);
        t.mark_delivered("c1");
        assert!(t.undelivered().is_empty());
    }

    #[test]
    fn cache_is_bounded() {
        let mut t = CallTable::default();
        for i in 0..(MAX_DONE + 10) {
            let id = format!("c{i}");
            t.begin(&id);
            t.finish(&id, "x".into(), true);
        }
        assert_eq!(t.begin("c0"), Begin::Fresh);
        assert!(matches!(t.begin(&format!("c{}", MAX_DONE + 9)), Begin::Cached(_)));
    }
}
