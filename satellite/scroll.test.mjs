import test from "node:test";
import assert from "node:assert/strict";
import { keepScroll } from "./src/scroll.ts";

const page = (els) => ({ els, querySelector(sel) { return this.els[sel] ?? null; } });

test("a redraw keeps the scroll position", () => {
  const root = page({ main: { scrollTop: 420 }, ".wiz-body": { scrollTop: 35 } });
  const restore = keepScroll(root);
  root.els = { main: { scrollTop: 0 }, ".wiz-body": { scrollTop: 0 } };
  restore();
  assert.equal(root.els.main.scrollTop, 420);
  assert.equal(root.els[".wiz-body"].scrollTop, 35);
});

test("parts that come or go with the redraw are ignored", () => {
  const root = page({ main: { scrollTop: 10 } });
  const restore = keepScroll(root);
  root.els = { ".wiz-body": { scrollTop: 0 } };
  restore();
  assert.equal(root.els[".wiz-body"].scrollTop, 0);
});
