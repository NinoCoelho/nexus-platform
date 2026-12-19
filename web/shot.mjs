// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { chromium } from "playwright-core";

const browser = await chromium.launch({ headless: true, channel: "chrome" });
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
await page.goto("http://127.0.0.1:18900/", { waitUntil: "networkidle", timeout: 20000 });
await page.waitForTimeout(800);
await page.screenshot({ path: "/tmp/shot-login.png" });

// login
await page.fill('input[placeholder="email"]', "teste@nexus.local");
await page.fill('input[placeholder="senha"]', "teste-local-2026");
await page.click("text=Entrar");
await page.waitForTimeout(2500);
await page.screenshot({ path: "/tmp/shot-app.png" });
const rootHtml = await page.evaluate(() => document.getElementById("root")?.innerHTML?.length);
console.log("root innerHTML len:", rootHtml);
console.log("body text:", await page.evaluate(() => document.body.innerText.slice(0, 300)));
await browser.close();
