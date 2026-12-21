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
  label(r) {
    return r ? `${r.bot.kind === "coordinator" ? "★ " : ""}@${r.bot.handle}` : "";
  },
};
