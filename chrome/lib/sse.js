// Incremental SSE parser + fetch/ReadableStream reader + an EventSource
// replacement that sends `Authorization` (native EventSource does not).
//
// Rules: lines starting with ":" are comments/pings and are ignored;
// invalid frames (no `data`, event without a usable name) never bring down the
// turn — the consumer decides what to do with the JSON; here we only deliver.

/** Converte um frame ("event: x\ndata: y") em {event, data, id} ou null. */
export function parseFrame(frame) {
  let event = "message";
  let id = null;
  const data = [];
  for (const raw of frame.split("\n")) {
    const line = raw.endsWith("\r") ? raw.slice(0, -1) : raw;
    if (line === "" || line.startsWith(":")) continue; // comment / ping
    const i = line.indexOf(":");
    const field = i === -1 ? line : line.slice(0, i);
    let value = i === -1 ? "" : line.slice(i + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") data.push(value);
    else if (field === "id") id = value;
  }
  if (!data.length) {
    // Frame without SSE fields but with a typed JSON object ({"type": ...}).
    const loose = frame
      .split("\n")
      .filter((l) => !l.startsWith(":"))
      .join("\n")
      .trim();
    if (loose.startsWith("{")) {
      try {
        const obj = JSON.parse(loose);
        if (obj && typeof obj.type === "string") return { event: obj.type, data: loose, id };
      } catch (_) {}
    }
    return null; // only comments, or frame without data
  }
  return { event, data: data.join("\n"), id };
}

/** Event data as an object; non-JSON text becomes {text}. */
export function eventData(ev) {
  try {
    return JSON.parse(ev.data);
  } catch (_) {
    return { text: ev.data };
  }
}

/** Incremental parser: push(text) returns the complete events so far. */
export function createSseParser() {
  let buf = "";
  return {
    push(chunk) {
      buf += chunk;
      const out = [];
      for (;;) {
        const m = /\r?\n\r?\n/.exec(buf);
        if (!m) break;
        const frame = buf.slice(0, m.index);
        buf = buf.slice(m.index + m[0].length);
        const ev = parseFrame(frame);
        if (ev) out.push(ev);
      }
      return out;
    },
    /** What is left over without a trailing blank line (end of stream). */
    flush() {
      const rest = buf;
      buf = "";
      const ev = rest.trim() ? parseFrame(rest) : null;
      return ev ? [ev] : [];
    },
  };
}

/** Reads a Response body as SSE; calls onEvent({event,data,id}). */
export async function readSse(res, onEvent) {
  if (!res.body) return;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = createSseParser();
  const deliver = (list) => {
    for (const ev of list) {
      try {
        onEvent(ev);
      } catch (_) {
        // a faulty handler does not bring down the stream
      }
    }
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    deliver(parser.push(decoder.decode(value, { stream: true })));
  }
  deliver(parser.push(decoder.decode()));
  deliver(parser.flush());
}

/**
 * EventSource with Bearer: reconnects with growing delay. `open(signal)` must
 * return a Response (the HTTP client already injects the token). 401/403/404
 * end without reconnecting (and call onclose(status)).
 */
export class AuthEventSource {
  constructor(open, { onclose, retryMs = 1500, maxRetryMs = 15000 } = {}) {
    this._open = open;
    this._listeners = new Map();
    this._ctrl = new AbortController();
    this._onclose = onclose;
    this._retry = retryMs;
    this._max = maxRetryMs;
    this._base = retryMs;
    this.closed = false;
    this._run();
  }

  addEventListener(kind, fn) {
    if (!this._listeners.has(kind)) this._listeners.set(kind, []);
    this._listeners.get(kind).push(fn);
  }

  close() {
    this.closed = true;
    this._ctrl.abort();
  }

  _dispatch(ev) {
    for (const fn of this._listeners.get(ev.event) || []) {
      try {
        fn({ data: ev.data, lastEventId: ev.id });
      } catch (_) {}
    }
  }

  async _run() {
    while (!this.closed) {
      try {
        const res = await this._open(this._ctrl.signal);
        if ([401, 403, 404].includes(res.status)) {
          this.closed = true;
          if (this._onclose) this._onclose(res.status);
          return;
        }
        if (res.ok) {
          this._retry = this._base;
          await readSse(res, (ev) => this._dispatch(ev));
        }
      } catch (_) {
        if (this.closed) return;
      }
      if (this.closed) return;
      await new Promise((r) => setTimeout(r, this._retry));
      this._retry = Math.min(this._max, this._retry * 2);
    }
  }
}
