// Who gets a Point & Chat message: the first @handle naming a known bot; nobody named = the quick chat (null).
// Mirrors `route()` in src-tauri/src/pointchat/chat.rs — keep both in step.
window.NexusRoute = {
  /** @returns {{bot: object, explicit: boolean} | null} */
  route(bots, text) {
    const re = /(?:^|\s)@([\p{L}\p{N}_.\-]+)/gu;
    let m;
    while ((m = re.exec(text || ""))) {
      const h = m[1].replace(/[.\-]+$/, "").toLowerCase();
      const bot = (bots || []).find((b) => b.handle && b.handle.toLowerCase() === h);
      if (bot) return { bot, explicit: true };
    }
    return null;
  },
  /** `@name` / `#file` / `/cmd` right before the caret — same grammar as src/route.ts. */
  trigger(before) {
    const c = /^\/([\p{L}-]*)$/u.exec(before);
    if (c) return { kind: "cmd", query: c[1].toLowerCase(), start: 0 };
    const h = /(^|\s)#("[^"\n]*|[^\s#"]*)$/.exec(before);
    if (h) return { kind: "file", query: h[2].replace(/^"/, "").toLowerCase(), start: before.length - h[2].length - 1 };
    const m = /(^|\s)@([\p{L}\p{N}_.\-]*)$/u.exec(before);
    if (m) return { kind: "bot", query: m[2].toLowerCase(), start: before.length - m[2].length - 1 };
    return null;
  },
  botMatches(bots, query, max = 6) {
    const q = query.toLowerCase();
    const hit = (b) => !!b.handle && (b.handle.toLowerCase().includes(q) || b.name.toLowerCase().includes(q));
    const rank = (b) => (b.handle.toLowerCase().startsWith(q) ? 0 : 1);
    return (bots || []).filter(hit).sort((a, b) => rank(a) - rank(b)).slice(0, max);
  },
  fileInsert(path) { return /\s/.test(path) ? `#"${path}"` : `#${path}`; },
  CLEAR: ["clear", "new", "zerar", "limpar", "reset"],
  isClear(text) {
    const m = /^\/([\p{L}-]+)$/u.exec((text || "").trim());
    return !!m && this.CLEAR.includes(m[1].toLowerCase());
  },
  label(r) {
    return r ? `${r.bot.kind === "coordinator" ? "★ " : ""}@${r.bot.handle}` : "";
  },
};
