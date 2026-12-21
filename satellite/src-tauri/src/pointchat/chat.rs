// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

//! Point & Chat → gateway. Uploads the screenshot to the user's vault, then streams
//! `POST /api/chat/stream` with the device credential (it never reaches the web page: the page only
//! receives parsed events). Pure helpers (SSE parser, multipart body, message) are unit-tested.

use super::hit::{PointCtx, Rect};
use serde::Serialize;
use serde_json::{json, Value};

/// Incremental Server-Sent-Events parser. Works on bytes: a chunk may end inside a UTF-8 character.
#[derive(Default)]
pub struct Sse {
    buf: Vec<u8>,
}

impl Sse {
    /// Feeds a chunk, returns the complete `(event, data)` pairs.
    pub fn push(&mut self, chunk: &[u8]) -> Vec<(String, String)> {
        // CR never belongs to a multi-byte UTF-8 sequence: normalising CRLF byte-wise is safe.
        self.buf.extend(chunk.iter().copied().filter(|b| *b != b'\r'));
        let mut out = Vec::new();
        while let Some(i) = self.buf.windows(2).position(|w| w == b"\n\n") {
            let block: Vec<u8> = self.buf.drain(..i + 2).collect();
            let text = String::from_utf8_lossy(&block[..i]);
            let (mut ev, mut data) = (String::from("message"), Vec::new());
            for line in text.lines() {
                if let Some(v) = line.strip_prefix("event:") {
                    ev = v.trim().to_string();
                } else if let Some(v) = line.strip_prefix("data:") {
                    data.push(v.strip_prefix(' ').unwrap_or(v).to_string());
                }
            }
            if !data.is_empty() || ev != "message" {
                out.push((ev, data.join("\n")));
            }
        }
        out
    }
}

/// `multipart/form-data` body with a `path` field and one `file` part (hand-made: no extra feature).
pub fn multipart(boundary: &str, dir: &str, filename: &str, mime: &str, data: &[u8]) -> Vec<u8> {
    let mut b = Vec::new();
    b.extend(format!("--{boundary}\r\nContent-Disposition: form-data; name=\"path\"\r\n\r\n{dir}\r\n").as_bytes());
    b.extend(
        format!(
            "--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n"
        )
        .as_bytes(),
    );
    b.extend(data);
    b.extend(format!("\r\n--{boundary}--\r\n").as_bytes());
    b
}

/// A bot the user can talk to (`GET /api/bots`).
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Bot {
    pub id: String,
    /// `"coordinator"` is the master bot; everything else is a project bot.
    pub kind: String,
    pub name: String,
    pub handle: String,
    /// The bot's endless thread (empty until it has one).
    pub session_id: String,
}

pub fn parse_bots(v: &Value) -> Vec<Bot> {
    let s = |b: &Value, k: &str| b.get(k).and_then(Value::as_str).unwrap_or_default().to_string();
    v.as_array()
        .map(|a| {
            a.iter()
                .map(|b| Bot { id: s(b, "id"), kind: s(b, "kind"), name: s(b, "name"), handle: s(b, "handle"), session_id: s(b, "session_id") })
                .filter(|b| !b.id.is_empty())
                .collect()
        })
        .unwrap_or_default()
}

/// Who gets the message: the first `@handle` that names a known bot. `None` = nobody was named: the
/// message goes to the quick chat (cheap read-only LLM), never to a bot.
pub fn route<'a>(bots: &'a [Bot], text: &str) -> Option<&'a Bot> {
    let re = regex::Regex::new(r"(?:^|\s)@([\p{L}\p{N}_.\-]+)").ok()?;
    for cap in re.captures_iter(text) {
        let h = cap[1].trim_end_matches(['.', '-']).to_lowercase();
        if let Some(b) = bots.iter().find(|b| !b.handle.is_empty() && b.handle.to_lowercase() == h) {
            return Some(b);
        }
    }
    None
}

/// A bot the quick chat suggested (`<suggestions>` block of its reply).
#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Suggestion {
    pub bot: String,
    pub label: String,
    pub message: String,
}

pub const MAX_SUGGESTIONS: usize = 3;
const OPEN: &str = "<suggestions>";
const CLOSE: &str = "</suggestions>";

/// Streaming filter: passes text through but withholds a (possibly still partial) `<suggestions>`
/// block, so the chat never flashes raw JSON. `full()` keeps everything for `split_suggestions`.
#[derive(Default)]
pub struct Holdback {
    full: String,
    shown: usize,
    in_block: bool,
}

impl Holdback {
    pub fn push(&mut self, chunk: &str) -> String {
        self.full.push_str(chunk);
        if self.in_block {
            return String::new();
        }
        let pending = &self.full[self.shown..];
        if let Some(i) = pending.find(OPEN) {
            self.in_block = true;
            let out = pending[..i].trim_end().to_string();
            self.shown = self.full.len();
            return out;
        }
        // keep back the longest suffix that could still turn into the opening tag
        let keep = (1..OPEN.len().min(pending.len() + 1)).rev().find(|n| pending.ends_with(&OPEN[..*n])).unwrap_or(0);
        let cut = pending.len() - keep;
        let out = pending[..cut].to_string();
        self.shown += cut;
        out
    }

    /// Text still withheld when the stream ended without a block (a lone `<` tail).
    pub fn flush(&mut self) -> String {
        if self.in_block {
            return String::new();
        }
        let out = self.full[self.shown..].to_string();
        self.shown = self.full.len();
        out
    }

    pub fn full(&self) -> &str {
        &self.full
    }
}

/// Splits a quick reply into its visible text and validated suggestions. Handles must exist in
/// `bots` (case-insensitive, optional `@`); anything malformed is dropped, never shown.
pub fn split_suggestions(reply: &str, bots: &[Bot]) -> (String, Vec<Suggestion>) {
    let Some(a) = reply.find(OPEN) else { return (reply.trim_end().to_string(), Vec::new()) };
    let visible = reply[..a].trim_end().to_string();
    let rest = &reply[a + OPEN.len()..];
    let raw = rest.find(CLOSE).map(|e| &rest[..e]).unwrap_or(rest);
    let items: Vec<Value> = serde_json::from_str(raw.trim()).unwrap_or_default();
    let mut out: Vec<Suggestion> = Vec::new();
    for it in items {
        let g = |k: &str| it.get(k).and_then(Value::as_str).unwrap_or_default().trim().to_string();
        let handle = g("bot").trim_start_matches('@').to_lowercase();
        let Some(b) = bots.iter().find(|b| !b.handle.is_empty() && b.handle.to_lowercase() == handle) else { continue };
        let (label, message) = (g("label"), g("message"));
        if label.is_empty() || message.is_empty() || out.iter().any(|x| x.bot == b.handle) {
            continue;
        }
        out.push(Suggestion { bot: b.handle.clone(), label: label.chars().take(80).collect(), message: message.chars().take(1000).collect() });
        if out.len() == MAX_SUGGESTIONS {
            break;
        }
    }
    (visible, out)
}

fn rect_json(r: &Rect) -> Value {
    json!({ "x": r.x, "y": r.y, "width": r.w, "height": r.h })
}

/// Structured description of what the user pointed at (sent along with the screenshot).
pub fn context_json(c: &PointCtx) -> Value {
    let t = &c.target;
    let w = &c.window;
    let mut v = json!({
        "app": w.app,
        "window": { "title": w.title, "bounds": rect_json(&w.rect) },
        "selected": t.kind,
        "pointer": { "x": c.pointer.0, "y": c.pointer.1 },
        "coordinates": "screen points, origin at the top-left of the main display",
    });
    if t.kind == "element" {
        v["element"] = json!({
            "role": t.role,
            "label": t.title,
            "own_text": t.text,
            "bounds": rect_json(&t.rect),
            "bounds_in_window": { "x": t.rect.x - w.rect.x, "y": t.rect.y - w.rect.y, "width": t.rect.w, "height": t.rect.h },
            "path": c.path,
        });
    }
    if !c.text.is_empty() {
        v["text_in_selection"] = json!(c.text);
    }
    v
}

/// First message of a pointed conversation: what was pointed at (structured), then what the user asked.
pub fn compose(c: &PointCtx, user_text: &str) -> String {
    let ctx = serde_json::to_string_pretty(&context_json(c)).unwrap_or_default();
    format!(
        "[Point & Chat] The user pointed at a part of their screen. A screenshot of it is attached; the JSON below is what the operating system reports about it (text and coordinates). Answer about what is shown; you cannot act on their screen.\n```json\n{ctx}\n```\n\n{user_text}"
    )
}

/// Upload result path: `{"uploaded":[{"path":"uploads/…","size":N}]}`.
/// Paths of the files in a `/api/vault/mention` answer (folders are skipped).
pub fn file_hits(v: &Value) -> Vec<String> {
    v.get("results")
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter(|h| h.get("type").and_then(Value::as_str) == Some("file"))
                .filter_map(|h| h.get("path").and_then(Value::as_str).map(str::to_string))
                .take(8)
                .collect()
        })
        .unwrap_or_default()
}

pub fn uploaded_path(v: &Value) -> Option<String> {
    v.get("uploaded")?.get(0)?.get("path")?.as_str().map(str::to_string)
}

/// `quick_session`: the quick chat's own thread (None = create it; the server stamps the new session).
pub fn chat_body(message: &str, bot: Option<&Bot>, attachment: Option<&str>, quick_session: Option<&str>) -> Value {
    let mut b = json!({ "message": message, "surface": if bot.is_some() { "satellite" } else { "satellite-quick" } });
    if bot.is_none() {
        if let Some(sid) = quick_session {
            b["session_id"] = json!(sid);
        }
    }
    if let Some(bot) = bot {
        if !bot.session_id.is_empty() {
            b["session_id"] = json!(bot.session_id);
        } else if bot.kind != "coordinator" {
            // a project bot without a thread yet: the new session is bound to it
            b["project_id"] = json!(bot.id);
        }
    }
    if let Some(p) = attachment {
        b["attachments"] = json!([{ "vault_path": p, "mime_type": "image/jpeg" }]);
    }
    b
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sse_parses_split_chunks_crlf_and_multibyte() {
        let mut p = Sse::default();
        let full = "event: delta\r\ndata: {\"text\":\"olá é\"}\r\n\r\nevent: done\ndata: {}\n\n".as_bytes();
        // cut in the middle of the 2-byte "á"
        let cut = full.iter().position(|b| *b == 0xC3).unwrap() + 1;
        assert!(p.push(&full[..cut]).is_empty());
        let ev = p.push(&full[cut..]);
        assert_eq!(ev.len(), 2);
        assert_eq!(ev[0], ("delta".into(), "{\"text\":\"olá é\"}".into()));
        assert_eq!(ev[1].0, "done");
    }

    #[test]
    fn sse_ignores_comments_and_joins_multiline_data() {
        let mut p = Sse::default();
        let ev = p.push(b": keepalive\n\nevent: x\ndata: a\ndata: b\n\n");
        assert_eq!(ev, vec![("x".to_string(), "a\nb".to_string())]);
    }

    #[test]
    fn multipart_has_path_and_file_parts() {
        let b = multipart("BND", "uploads/satellite", "a.jpg", "image/jpeg", &[1, 2, 3]);
        let s = String::from_utf8_lossy(&b);
        assert!(s.contains("name=\"path\"\r\n\r\nuploads/satellite\r\n"));
        assert!(s.contains("filename=\"a.jpg\""));
        assert!(s.ends_with("\r\n--BND--\r\n"));
    }

    fn bots() -> Vec<Bot> {
        let b = |id: &str, kind: &str, handle: &str, sid: &str| Bot {
            id: id.into(), kind: kind.into(), name: handle.to_uppercase(), handle: handle.into(), session_id: sid.into(),
        };
        vec![b("main", "coordinator", "nico", "s-main"), b("p1", "bot", "grono", ""), b("p2", "bot", "Ana-Maria", "s-ana")]
    }

    #[test]
    fn routes_to_the_named_bot_else_nobody_quick_chat() {
        let bs = bots();
        assert_eq!(route(&bs, "@grono what is this?").unwrap().id, "p1");
        assert_eq!(route(&bs, "what is this @ana-maria, please").unwrap(), &bs[2]);
        assert!(route(&bs, "hello").is_none());
        // an unknown handle or an e-mail does not hijack the message
        assert!(route(&bs, "ask @nobody or me@grono.com").is_none());
        assert!(route(&[], "x").is_none());
    }

    #[test]
    fn body_uses_the_bots_thread_or_binds_the_project() {
        let bs = bots();
        assert_eq!(chat_body("hi", Some(&bs[0]), None, None)["session_id"], "s-main");
        let b = chat_body("hi", Some(&bs[1]), None, None);
        assert_eq!(b["project_id"], "p1");
        assert!(b.get("session_id").is_none());
        let b = chat_body("hi", Some(&bs[0]), Some("uploads/x.jpg"), None);
        assert_eq!(b["attachments"][0]["vault_path"], "uploads/x.jpg");
        assert_eq!(b["surface"], "satellite");
        assert!(chat_body("hi", None, None, None).get("attachments").is_none());
        assert_eq!(uploaded_path(&json!({"uploaded":[{"path":"p"}]})).as_deref(), Some("p"));
    }

    #[test]
    fn quick_body_has_its_own_surface_and_thread() {
        let b = chat_body("hi", None, None, Some("q1"));
        assert_eq!(b["surface"], "satellite-quick");
        assert_eq!(b["session_id"], "q1");
        assert!(chat_body("hi", None, None, None).get("session_id").is_none());
        assert!(chat_body("hi", None, None, None).get("project_id").is_none());
    }

    #[test]
    fn suggestions_are_validated_against_the_roster_and_stripped() {
        let bs = bots();
        let reply = "It is a P&L.\n<suggestions>[{\"bot\":\"@Grono\",\"label\":\"Check impact\",\"message\":\"evaluate\"},\
            {\"bot\":\"ghost\",\"label\":\"x\",\"message\":\"y\"},{\"bot\":\"grono\",\"label\":\"dup\",\"message\":\"z\"},\
            {\"bot\":\"nico\",\"label\":\"\",\"message\":\"empty label\"}]</suggestions>";
        let (text, sg) = split_suggestions(reply, &bs);
        assert_eq!(text, "It is a P&L.");
        assert_eq!(sg, vec![Suggestion { bot: "grono".into(), label: "Check impact".into(), message: "evaluate".into() }]);
        // garbage / unterminated blocks never leak into the text
        assert_eq!(split_suggestions("ok <suggestions>not json", &bs), ("ok".to_string(), vec![]));
        assert_eq!(split_suggestions("plain", &bs), ("plain".to_string(), vec![]));
        let many = format!("a<suggestions>[{}]</suggestions>", (0..5).map(|_| "{\"bot\":\"nico\",\"label\":\"l\",\"message\":\"m\"}").collect::<Vec<_>>().join(","));
        assert_eq!(split_suggestions(&many, &bs).1.len(), 1); // dedup by bot
    }

    #[test]
    fn holdback_never_leaks_the_block_even_when_split_mid_tag() {
        let mut h = Holdback::default();
        let mut shown = String::new();
        for c in ["Hello <sug", "gestions>[{\"bot\"", ":\"x\"}]</sugg", "estions>"] {
            shown.push_str(&h.push(c));
        }
        shown.push_str(&h.flush());
        assert_eq!(shown.trim_end(), "Hello");
        assert!(h.full().contains("<suggestions>"));
        // a `<` that never becomes the tag is shown at the end
        let mut h = Holdback::default();
        let mut shown = h.push("a < b and <");
        shown.push_str(&h.push("b"));
        shown.push_str(&h.flush());
        assert_eq!(shown, "a < b and <b");
    }

    #[test]
    fn file_hits_keeps_files_only() {
        let v = json!({"results":[{"path":"a.md","type":"file"},{"path":"dir","type":"folder"},{"path":"b/c.pdf","type":"file"}]});
        assert_eq!(file_hits(&v), vec!["a.md", "b/c.pdf"]);
        assert!(file_hits(&json!({})).is_empty());
    }

    #[test]
    fn parses_the_bots_payload() {
        let v = json!([{"id":"main","kind":"coordinator","handle":"nico","name":"Nico","session_id":"s"},{"kind":"x"}]);
        let b = parse_bots(&v);
        assert_eq!(b.len(), 1);
        assert_eq!(b[0].handle, "nico");
    }

    #[test]
    fn context_json_carries_coordinates_text_and_path() {
        use super::super::hit::Target;
        let win = Target { kind: "window", app: "Mail".into(), title: "Inbox".into(), rect: Rect { x: 100, y: 50, w: 800, h: 600 }, ..Default::default() };
        let el = Target { kind: "element", role: "AXButton".into(), title: "button “Send”".into(), rect: Rect { x: 150, y: 80, w: 60, h: 20 }, ..Default::default() };
        let c = PointCtx { target: el, window: win, path: vec!["toolbar".into()], pointer: (160, 90), text: "Send".into() };
        let v = context_json(&c);
        assert_eq!(v["app"], "Mail");
        assert_eq!(v["element"]["role"], "AXButton");
        assert_eq!(v["element"]["bounds_in_window"]["x"], 50);
        assert_eq!(v["element"]["path"][0], "toolbar");
        assert_eq!(v["text_in_selection"], "Send");
        assert!(compose(&c, "what does this do?").ends_with("what does this do?"));
    }
}
