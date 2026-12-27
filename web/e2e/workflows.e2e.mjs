// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Editor de workflows no Chrome real contra o router real do core (ver README.md).
import { chromium } from "playwright-core";

const PORT = process.env.E2E_VITE_PORT ?? "5199";
const API = `http://127.0.0.1:${process.env.E2E_API_PORT ?? "18999"}`;
const OUT = process.env.E2E_OUT ?? "/tmp/wf-e2e";
const CHROME = process.env.E2E_CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const j = (p, init) => fetch(`${API}${p}`, init).then((r) => r.json());
const seed = (name, yaml) => j(`/__seed/${name}`, { method: "PUT", headers: { "content-type": "application/json" }, body: JSON.stringify({ yaml }) });

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const page = await (await browser.newContext({ locale: "en-US", viewport: { width: 1440, height: 860 } })).newPage();
page.setDefaultTimeout(7000);
const errs = [], expected = []; // expected: URLs a step makes fail on purpose
page.on("pageerror", (e) => errs.push("pageerror: " + e.message));
page.on("console", (m) => { if (m.type() === "error" && !/status of (404|409|503)/.test(m.text())) errs.push("console: " + m.text()); });
page.on("response", (r) => { if (r.status() >= 400 && !/favicon/.test(r.url()) && !expected.some((x) => x.test(r.url()))) errs.push(`http ${r.status()} ${r.url()}`); });
let fails = 0;
const step = async (name, fn) => {
  try { await fn(); console.log("ok  ", name); }
  catch (e) { fails++; console.log("FAIL", name, "-", String(e.message).split("\n")[0]); await page.screenshot({ path: `${OUT}/fail-${fails}.png` }); }
};
const open = async (id) => {
  await page.goto(`http://localhost:${PORT}/e2e/harness.html`);
  await page.getByText(id, { exact: true }).first().click();
  await page.locator(".wfx-node").first().waitFor({ timeout: 8000 });
};
const head = (id) => `id: ${id}\ntriggers: [{type: manual}]\nstages:\n`;

await seed("risky", head("risky") + "  - {id: write, type: tool, tool: vault_write, args: {path: 'x.md'}}\n  - {id: read, type: tool, tool: vault_read, args: {path: 'x.md'}, run_after: [write]}\n");
await seed("safe", head("safe") + "  - {id: read, type: tool, tool: vault_read, args: {path: 'x.md'}}\n");
await seed("broken", head("broken") + "  - {id: ok, type: tool, tool: vault_read, args: {path: 'x.md'}}\n  - {id: bad, type: tool, tool: boom, run_after: [ok]}\n");
await seed("gated", head("gated") + "  - {id: ask, type: gate, prompt: 'Proceed?'}\n  - {id: after, type: tool, tool: vault_read, args: {path: 'x.md'}, run_after: [ask]}\n");

await step("test dialog warns about mutating steps (only the risky one)", async () => {
  await open("risky");
  await page.getByRole("button", { name: "Test", exact: true }).click();
  const d = page.getByRole("dialog");
  await d.getByText(/run for real and may change data/).waitFor();
  const items = await d.locator("li").allInnerTexts();
  if (items.length !== 1 || !items[0].includes("write")) throw new Error("warning items: " + JSON.stringify(items));
  await page.screenshot({ path: `${OUT}/t1-warning.png` });
  await d.getByRole("button", { name: "Cancel" }).click();
});
await step("safe workflow: no warning, run paints nodes, output tree on click", async () => {
  await open("safe");
  await page.getByRole("button", { name: "Test", exact: true }).click();
  const d = page.getByRole("dialog");
  if (await d.getByText(/run for real/).count()) throw new Error("unexpected warning");
  await d.getByRole("button", { name: "Run test" }).click();
  await page.locator(".wfx-node.st-COMPLETED").first().waitFor({ timeout: 10000 });
  await page.locator('.wfx-node[data-stage="read"]').click();
  await page.getByRole("tab", { name: "Output" }).click();
  await page.locator("aside.drawer .jt-node, aside.drawer .jt-row").first().waitFor();
  await page.screenshot({ path: `${OUT}/t2-output.png` });
});
await step("run history panel lists the run; clear returns to design", async () => {
  await page.locator(".runpanel").waitFor(); // opens by itself after a test run
  await page.locator(".runpanel .wf-run").first().waitFor();
  await page.locator(".runpanel").getByRole("button", { name: "Back to design" }).click();
  await page.locator(".wfx-node.st-COMPLETED").first().waitFor({ state: "detached", timeout: 3000 }).catch(() => { throw new Error("canvas still painted"); });
  await page.locator(".runpanel .wf-run").first().click();
  await page.locator(".wfx-node.st-COMPLETED").first().waitFor();
});
await step("failed stage shows its error on the node", async () => {
  await open("broken");
  await page.getByRole("button", { name: "Test", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: /Run/ }).click();
  await page.locator('.wfx-node[data-stage="bad"] .wfx-node-err').waitFor({ timeout: 10000 });
  const t = await page.locator('.wfx-node[data-stage="bad"] .wfx-node-err').innerText();
  if (!/boom/.test(t)) throw new Error("error text: " + t);
  await page.screenshot({ path: `${OUT}/t3-error.png` });
});
await step("paused gate: Approve on the node resumes the run", async () => {
  await open("gated");
  await page.getByRole("button", { name: "Test", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: /Run/ }).click();
  const gate = page.locator('.wfx-node[data-stage="ask"]');
  await gate.getByRole("button", { name: "Approve" }).waitFor({ timeout: 10000 });
  await page.screenshot({ path: `${OUT}/t4-gate.png` });
  await gate.getByRole("button", { name: "Approve" }).click();
  await page.locator('.wfx-node[data-stage="after"].st-COMPLETED').waitFor({ timeout: 10000 });
});

await step("SharePoint trigger: the picker fills library and folder", async () => {
  await seed("spfiles", `id: spfiles\ntriggers: [{type: m365, event: file.changed, drive_id: me, folder: Old}]\nstages:\n  - {id: a, type: tool, tool: http_call, args: {url: "http://x"}}\n`);
  await open("spfiles");
  await page.locator(".wfx-node", { hasText: "file.changed" }).first().click();
  const drawer = page.locator("aside.drawer");
  await drawer.getByRole("button", { name: "Choose…" }).click();
  const dlg = page.getByRole("dialog", { name: "Choose a library or folder" });
  await dlg.getByRole("button", { name: /Legal/ }).waitFor(); // sites are listed before any search
  const search = async (q) => { await dlg.getByRole("textbox").fill(q); await dlg.getByRole("button", { name: "Search", exact: true }).click(); };
  expected.push(/browse\/sites\?q=(down|off)/);
  await search("down");
  await dlg.getByText("Microsoft 365 did not answer").waitFor();
  await dlg.getByText("Microsoft reference: req-1").waitFor();
  await page.screenshot({ path: `${OUT}/t5-error.png` });
  await dlg.getByRole("button", { name: "Try again" }).click();
  await dlg.getByRole("button", { name: /Legal/ }).waitFor();
  await search("off");
  await page.evaluate(() => window.addEventListener("nxp-open-settings", () => { window.__settings = true; }));
  await dlg.getByRole("button", { name: "Open Settings" }).click();
  if (!(await page.evaluate(() => window.__settings))) throw new Error("Open Settings did not ask the shell");
  await drawer.getByRole("button", { name: "Choose…" }).click();
  await dlg.getByRole("textbox").fill("legal");
  await dlg.getByRole("button", { name: "Search", exact: true }).click();
  await dlg.getByRole("button", { name: /Legal/ }).click();
  await dlg.getByRole("button", { name: "Documents" }).click();
  await dlg.getByRole("button", { name: "Contracts" }).click();
  await dlg.getByRole("button", { name: "2026" }).click();
  await dlg.getByText("No folders in here.").waitFor();
  await page.screenshot({ path: `${OUT}/t5-picker.png` });
  await dlg.getByRole("button", { name: "Watch this folder" }).click();
  await drawer.getByText("Documents", { exact: true }).waitFor();
  const vals = await drawer.locator("input").evaluateAll((els) => els.map((e) => e.value));
  if (!vals.includes("b!D1") || !vals.includes("Contracts/2026")) throw new Error("fields: " + vals.join("|"));
  await page.screenshot({ path: `${OUT}/t5-drawer.png` });
});

await step("google file trigger: account, shared drive and folder picker", async () => {
  await seed("gfiles", `id: gfiles\ntriggers: [{type: google, event: file.changed, account: ana@gmail.com, drive_id: me, folder: Old}]\nstages:\n  - {id: a, type: tool, tool: http_call, args: {url: "http://x"}}\n`);
  await open("gfiles");
  await page.locator(".wfx-node", { hasText: "file.changed" }).first().click();
  const drawer = page.locator("aside.drawer");
  await drawer.getByRole("button", { name: "Choose…" }).click();
  const dlg = page.getByRole("dialog", { name: "Choose a drive or folder" });
  await dlg.getByRole("button", { name: "Team of ana@gmail.com" }).click();
  await dlg.getByRole("button", { name: "Contracts" }).click();
  await dlg.getByText("No folders in here.").waitFor();
  await page.screenshot({ path: `${OUT}/t6-google-picker.png` });
  await dlg.getByRole("button", { name: "Watch this folder" }).click();
  await dlg.waitFor({ state: "detached" });
  const vals = await drawer.locator("input").evaluateAll((els) => els.map((e) => e.value));
  if (!vals.includes("SD1") || !vals.includes("Contracts")) throw new Error("fields: " + vals.join("|"));
  await page.screenshot({ path: `${OUT}/t6-google-drawer.png` });
});

console.log("page errors:", errs.length ? "\n" + errs.slice(0, 8).join("\n") : "none");
console.log(fails ? `${fails} step(s) FAILED` : "ALL STEPS OK");
await browser.close();
process.exit(fails || errs.length ? 1 : 0);
