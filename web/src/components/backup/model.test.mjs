// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import test from "node:test";
import assert from "node:assert/strict";
import {
  GB, destForm, destPayload, destReady, policyFromForm, policyToForm, restartDone, targetChanged,
} from "./model.ts";

test("retention: GB becomes bytes, empty and zero rules are omitted", () => {
  const form = policyToForm({ keep_last: 3, max_bytes: 2.5 * GB });
  assert.equal(form.max_gb, "2.5");
  assert.equal(form.keep_daily, "");
  assert.deepEqual(policyFromForm({ ...form, keep_daily: "0" }), { keep_last: 3, max_bytes: 2.5 * GB });
});

const s3 = {
  id: "a", type: "s3", bucket: "b", access_key: "k", has_secret_key: true, has_private_key: false,
  retention: { keep_last: 2 },
};

test("saving keeps the stored secret: blank is omitted, retention is sent back", () => {
  const out = destPayload(destForm(s3), s3.retention);
  assert.deepEqual(out, { type: "s3", retention: { keep_last: 2 }, bucket: "b", access_key: "k" });
  assert.equal(targetChanged(destForm(s3), s3), false);
  assert.equal(targetChanged({ ...destForm(s3), bucket: "other" }, s3), true);
});

test("sftp: host key only goes once confirmed; setup needs a private key", () => {
  const form = { ...destForm(), type: "sftp", host: "h", user: "u", host_key: "h ssh-ed25519 x" };
  assert.equal("host_key" in destPayload(form), false);
  assert.equal(destReady(form), false);
  const ok = { ...form, confirmed: true };
  assert.equal(destPayload(ok).host_key, "h ssh-ed25519 x");
  assert.equal(destPayload(ok).port, 22);
  assert.equal(destReady(ok), true);
  assert.equal(destReady(ok, true), false);
  assert.equal(destReady({ ...ok, private_key: "pem" }, true), true);
});

test("restart: done only when another process answers", () => {
  assert.equal(restartDone("a", undefined), false);
  assert.equal(restartDone("a", "a"), false);
  assert.equal(restartDone("a", "b"), true);
});
